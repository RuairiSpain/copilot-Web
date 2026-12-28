"""Conditional Azure Blob manifest updates for already-approved analytics data."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.utils import formatdate
from http.client import IncompleteRead
from typing import TYPE_CHECKING, Annotated
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from pydantic import Field, ValidationError, model_validator

from .fabric_delta import _storage_path
from .models import StrictModel
from .sources.errors import SourceError
from .sources.http import read_bounded

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession
    from pyspark.sql.types import StructType

MAX_MANIFEST_BYTES = 16 * 1024
ACCOUNT = re.compile(r"[a-z0-9]{3,24}\Z")
CONTAINER = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])\Z")
ETAG = re.compile(r'"[A-Za-z0-9._:-]{1,128}"\Z')
TABLE_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")


class TableVersion(StrictModel):
    name: str
    path: Annotated[str, Field(min_length=1, max_length=2048)]
    delta_version: Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
    schema_version: Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]

    @model_validator(mode="after")
    def validate_table(self) -> "TableVersion":
        if not TABLE_NAME.fullmatch(self.name):
            raise ValueError("invalid table name")
        namespace, _ = _storage_path(self.path)
        if not namespace.startswith("abfss://"):
            raise ValueError("table paths must use abfss")
        return self


class BatchManifest(StrictModel):
    batch_id: UUID
    input_snapshot_id: UUID
    input_delta_version: Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
    tables: Annotated[tuple[TableVersion, ...], Field(min_length=1, max_length=16)]

    @model_validator(mode="after")
    def validate_tables(self) -> "BatchManifest":
        if self.batch_id.int == 0 or self.input_snapshot_id.int == 0:
            raise ValueError("batch and snapshot IDs must not be nil")
        names: set[str] = set()
        paths: list[tuple[str, str]] = []
        for table in self.tables:
            if table.name in names:
                raise ValueError("table names must be unique")
            names.add(table.name)
            namespace, key = _storage_path(table.path)
            for other_namespace, other_key in paths:
                if namespace == other_namespace and (
                    key == other_key
                    or key.startswith(other_key.rstrip("/") + "/")
                    or other_key.startswith(key.rstrip("/") + "/")
                ):
                    raise ValueError("table paths must not overlap")
            paths.append((namespace, key))
        return self


class PublicationError(RuntimeError):
    """Manifest access failed without exposing a response or credentials."""


class PublicationConflict(PublicationError):
    """A conditional update lost a concurrency race."""


class PublicationNotFound(PublicationError):
    """A requested pointer does not exist."""


class PublicationOutcomeUnknown(PublicationError):
    """A write may have succeeded and must be reconciled by reading the pointer."""


@dataclass(frozen=True)
class ManifestResponse:
    data: bytes
    etag: str


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _etag(value: str) -> str:
    if not isinstance(value, str) or not ETAG.fullmatch(value):
        raise ValueError("a single quoted Azure Blob ETag is required")
    return value


def _url(account: str, container: str) -> str:
    if not isinstance(account, str) or not ACCOUNT.fullmatch(account):
        raise ValueError("invalid Azure Storage account name")
    if not isinstance(container, str) or not CONTAINER.fullmatch(container) or "--" in container:
        raise ValueError("invalid Azure Storage container name")
    return f"https://{account}.blob.core.windows.net/{container}/publication/manifest.json"


def _token(token: str) -> None:
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 32768
        or any(ord(char) < 33 or ord(char) > 126 for char in token)
    ):
        raise ValueError("a valid bearer token is required")


def _request(
    method: str,
    url: str,
    token: str,
    body: bytes | None,
    condition: str | None,
    *,
    response_limit: int = MAX_MANIFEST_BYTES,
    resource: str = "manifest",
) -> ManifestResponse:
    headers = {
        "Authorization": f"Bearer {token}",
        "x-ms-version": "2023-11-03",
        "x-ms-date": formatdate(usegmt=True),
    }
    if method == "PUT":
        headers["x-ms-blob-type"] = "BlockBlob"
        headers["Content-Type"] = "application/json"
        if condition is None:
            headers["If-None-Match"] = "*"
        else:
            headers["If-Match"] = condition
    elif method == "GET" and condition is not None:
        headers["If-Match"] = condition
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with build_opener(_NoRedirect).open(request, timeout=30) as response:
            data = read_bounded(response, source=resource, limit=response_limit)
            try:
                etag = _etag(response.headers.get("ETag"))
            except ValueError:
                if method == "PUT":
                    raise PublicationOutcomeUnknown(
                        f"{resource} write requires reconciliation"
                    ) from None
                raise PublicationError(f"{resource} response has no usable ETag") from None
            return ManifestResponse(data, etag)
    except HTTPError as exc:
        if (
            method == "GET"
            and exc.code == 404
            and exc.headers is not None
            and exc.headers.get("x-ms-error-code") == "BlobNotFound"
        ):
            raise PublicationNotFound(f"{resource} does not exist") from None
        if method in ("GET", "PUT") and exc.code == 412:
            raise PublicationConflict(f"{resource} update conflicted") from None
        if (
            method == "PUT"
            and condition is None
            and exc.code == 409
            and exc.headers is not None
            and exc.headers.get("x-ms-error-code") == "BlobAlreadyExists"
        ):
            raise PublicationConflict(f"{resource} already exists") from None
        if method == "PUT" and (exc.code in (408, 429) or 500 <= exc.code <= 599):
            raise PublicationOutcomeUnknown(f"{resource} write requires reconciliation") from None
        raise PublicationError(f"{resource} request failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        if method == "PUT":
            raise PublicationOutcomeUnknown(f"{resource} write requires reconciliation") from None
        raise PublicationError(f"{resource} request failed due to a transport error") from None
    except SourceError:
        if method == "PUT":
            raise PublicationOutcomeUnknown(f"{resource} write requires reconciliation") from None
        raise PublicationError(f"{resource} response was incomplete or invalid") from None


Transport = Callable[[str, str, str, bytes | None, str | None], ManifestResponse]


def _validated_manifest(data: bytes) -> BatchManifest:
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("manifest exceeds the size limit")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        parsed = json.loads(data, object_pairs_hook=unique_object)
        return BatchManifest.model_validate(parsed)
    except (ValidationError, ValueError, UnicodeDecodeError):
        raise ValueError("invalid batch manifest") from None


def _validate_instance(manifest: BatchManifest) -> BatchManifest:
    try:
        if not isinstance(manifest, BatchManifest) or not isinstance(
            manifest.tables, (list, tuple)
        ):
            raise TypeError("invalid manifest")
        if not 1 <= len(manifest.tables) <= 16:
            raise ValueError("invalid table count")
        tables = []
        for table in manifest.tables:
            if not isinstance(table, TableVersion):
                raise TypeError("invalid table")
            tables.append({name: getattr(table, name) for name in TableVersion.model_fields})
        fields = {name: getattr(manifest, name) for name in BatchManifest.model_fields}
        fields["tables"] = tables
        return BatchManifest.model_validate(fields)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("invalid batch manifest") from None


def read_manifest(
    *, account: str, container: str, token: str, request: Transport = _request
) -> tuple[BatchManifest, str]:
    """Read one pointer and its ETag; storage authorization is external."""
    url = _url(account, container)
    _token(token)
    result = request("GET", url, token, None, None)
    try:
        etag = _etag(result.etag)
    except ValueError:
        raise PublicationError("manifest response has no usable ETag") from None
    return _validated_manifest(result.data), etag


def publish_manifest(
    *,
    account: str,
    container: str,
    token: str,
    manifest: BatchManifest,
    previous_etag: str | None,
    request: Transport = _request,
) -> str:
    """Compare-and-swap a validated pointer; no data approval is enforced here."""
    url = _url(account, container)
    _token(token)
    if previous_etag is not None:
        _etag(previous_etag)
    validated = _validate_instance(manifest)
    data = json.dumps(
        validated.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("manifest exceeds the size limit")
    result = request("PUT", url, token, data, previous_etag)
    try:
        return _etag(result.etag)
    except ValueError:
        raise PublicationOutcomeUnknown("manifest write requires reconciliation") from None


def load_pinned_tables(
    *,
    spark: "SparkSession",
    manifest: BatchManifest,
    expected_schemas: Mapping[str, tuple[int, "StructType"]],
    expected_paths: Mapping[str, str],
) -> dict[str, "DataFrame"]:
    """Load every declared table at its pinned version or return no tables.

    Expected paths must come from an independently trusted configuration, not
    the manifest. They are an additional exact-match check, not authorization.
    The manifest and storage access must already be authorized independently.
    Empty tables cannot prove their input lineage through row-level metadata.
    """
    validated = _validate_instance(manifest)
    if set(expected_schemas) != {table.name for table in validated.tables}:
        raise ValueError("manifest must contain exactly the expected tables")
    if set(expected_paths) != {table.name for table in validated.tables} or any(
        expected_paths[table.name] != table.path for table in validated.tables
    ):
        raise ValueError("manifest paths must exactly match independently configured paths")

    from pyspark.sql import functions as F
    from pyspark.sql.types import IntegerType, LongType, StringType, StructType

    tables = {}
    for table in validated.tables:
        expected_version, expected_schema = expected_schemas[table.name]
        if (
            type(expected_version) is not int
            or expected_version < 1
            or not isinstance(expected_schema, StructType)
            or table.schema_version != expected_version
        ):
            raise ValueError("manifest table schema version is unsupported")
        frame = (
            spark.read.format("delta").option("versionAsOf", table.delta_version).load(table.path)
        )
        if frame.schema != expected_schema:
            raise ValueError("manifest table schema does not match the reader contract")
        types = {field.name: field.dataType for field in frame.schema.fields}
        if (
            not isinstance(types.get("batch_id"), StringType)
            or not isinstance(types.get("input_snapshot_id"), StringType)
            or not isinstance(types.get("input_delta_version"), (IntegerType, LongType))
        ):
            raise TypeError("manifest table lacks supported input lineage")
        invalid = (
            F.col("batch_id").isNull()
            | (F.col("batch_id") != str(validated.batch_id))
            | F.col("input_snapshot_id").isNull()
            | (F.col("input_snapshot_id") != str(validated.input_snapshot_id))
            | F.col("input_delta_version").isNull()
            | (F.col("input_delta_version") != validated.input_delta_version)
        )
        if frame.where(invalid).limit(1).count():
            raise ValueError("manifest table contains mismatched input lineage")
        tables[table.name] = frame
    return tables

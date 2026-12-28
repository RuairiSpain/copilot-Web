import json
from io import BytesIO
from urllib.error import HTTPError, URLError
from uuid import UUID

import pytest

from unified_ai_finops import publication
from unified_ai_finops.publication import (
    BatchManifest,
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationOutcomeUnknown,
    TableVersion,
    load_pinned_tables,
    publish_manifest,
    read_manifest,
)

BATCH = UUID("00000000-0000-0000-0000-000000000001")
SNAPSHOT = UUID("00000000-0000-0000-0000-000000000002")
TABLE = "abfss://workspace@account.dfs.core.windows.net/curated/gold"


def manifest():
    return BatchManifest(
        batch_id=BATCH,
        input_snapshot_id=SNAPSHOT,
        input_delta_version=7,
        tables=(TableVersion(name="usage", path=TABLE, delta_version=2, schema_version=1),),
    )


def test_conditional_pointer_round_trip_and_stale_writer_rejected():
    class Blob:
        body = None
        etag = None

        def request(self, method, url, token, body, condition):
            assert url == "https://abc123.blob.core.windows.net/curated/publication/manifest.json"
            assert token == "synthetic-token"
            if method == "GET":
                return ManifestResponse(self.body, self.etag)
            if condition != self.etag:
                raise PublicationConflict("conflict")
            self.body = body
            self.etag = '"0x2"' if self.etag else '"0x1"'
            return ManifestResponse(b"", self.etag)

    blob = Blob()
    options = {"account": "abc123", "container": "curated", "token": "synthetic-token"}
    etag = publish_manifest(
        **options, manifest=manifest(), previous_etag=None, request=blob.request
    )
    assert etag == '"0x1"'
    assert read_manifest(**options, request=blob.request) == (manifest(), etag)
    assert (
        publish_manifest(**options, manifest=manifest(), previous_etag=etag, request=blob.request)
        == '"0x2"'
    )
    with pytest.raises(PublicationConflict):
        publish_manifest(**options, manifest=manifest(), previous_etag=etag, request=blob.request)
    assert read_manifest(**options, request=blob.request) == (manifest(), '"0x2"')


def test_http_request_uses_conditional_put_and_never_redirects(monkeypatch):
    seen = []

    class Opener:
        def open(self, request, timeout):
            seen.append(request)
            response = BytesIO(b"")
            response.headers = {"ETag": '"0x1"', "Content-Length": "0"}
            return response

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    options = {"account": "abc123", "container": "curated", "token": "synthetic-token"}
    publish_manifest(**options, manifest=manifest(), previous_etag=None)
    publish_manifest(**options, manifest=manifest(), previous_etag='"0x1"')
    first = {key.lower(): value for key, value in seen[0].header_items()}
    second = {key.lower(): value for key, value in seen[1].header_items()}
    assert first["if-none-match"] == "*"
    assert "if-match" not in first
    assert second["if-match"] == '"0x1"'
    assert "if-none-match" not in second
    assert first["x-ms-blob-type"] == "BlockBlob"
    assert publication._NoRedirect().redirect_request(None, None, 302, "", {}, "") is None


@pytest.mark.parametrize("error", ["network", 500, "missing-etag", "truncated"])
def test_unconfirmed_write_outcome_requires_reconciliation(monkeypatch, error):
    class Opener:
        def open(self, request, timeout):
            if error == "network":
                raise URLError("private")
            if error == 500:
                raise HTTPError(request.full_url, 500, "private", {}, None)
            response = BytesIO(b"")
            response.headers = {"Content-Length": "3" if error == "truncated" else "0"}
            return response

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationOutcomeUnknown, match="reconciliation"):
        publish_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            manifest=manifest(),
            previous_etag=None,
        )


def test_precondition_failure_is_a_conflict(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 412, "private", {}, None)

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationConflict):
        publish_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            manifest=manifest(),
            previous_etag='"0x1"',
        )


def test_create_only_blob_already_exists_is_a_publication_conflict(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(
                request.full_url, 409, "private", {"x-ms-error-code": "BlobAlreadyExists"}, None
            )

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationConflict, match="already exists"):
        publish_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            manifest=manifest(),
            previous_etag=None,
        )


def test_unrelated_http_409_is_not_misclassified_as_blob_conflict(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 409, "private", {}, None)

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationError, match="HTTP 409"):
        publish_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            manifest=manifest(),
            previous_etag=None,
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"account": "evil.example"},
        {"container": "bad--container"},
        {"token": "bad\r\ntoken"},
        {"previous_etag": "*"},
    ],
)
def test_invalid_destination_credentials_and_conditions_fail_before_transport(changes):
    options = {
        "account": "abc123",
        "container": "curated",
        "token": "synthetic-token",
        "manifest": manifest(),
        "previous_etag": None,
    }
    with pytest.raises(ValueError):
        publish_manifest(**(options | changes), request=lambda *_: pytest.fail("must not send"))


def test_manifest_rejects_aliasing_nested_paths_and_unvalidated_copies():
    table = manifest().tables[0]
    with pytest.raises(ValueError, match="overlap"):
        BatchManifest(
            batch_id=BATCH,
            input_snapshot_id=SNAPSHOT,
            input_delta_version=7,
            tables=(table, table.model_copy(update={"name": "other", "path": TABLE + "/child"})),
        )
    invalid = manifest().model_copy(update={"input_delta_version": -1})
    with pytest.raises(ValueError, match="manifest"):
        publish_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            manifest=invalid,
            previous_etag=None,
            request=lambda *_: pytest.fail("must not send"),
        )


def test_duplicate_json_keys_are_rejected_on_read():
    data = manifest().model_dump(mode="json")
    body = json.dumps(data).replace(
        '"input_delta_version": 7', '"input_delta_version": 7, "input_delta_version": 8'
    )
    with pytest.raises(ValueError, match="manifest"):
        read_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            request=lambda *_: ManifestResponse(body.encode(), '"0x1"'),
        )


def test_unusable_read_etag_is_an_explicit_failure():
    with pytest.raises(PublicationError, match="ETag"):
        read_manifest(
            account="abc123",
            container="curated",
            token="synthetic-token",
            request=lambda *_: ManifestResponse(manifest().model_dump_json().encode(), "*"),
        )


@pytest.mark.parametrize(
    "paths",
    [
        {},
        {"usage": TABLE + "/other"},
        {"usage": TABLE.replace("/gold", "/Gold")},
        {"usage": TABLE, "other": TABLE},
    ],
)
def test_manifest_paths_are_checked_before_spark_access(paths):
    with pytest.raises(ValueError, match="independently configured paths"):
        load_pinned_tables(
            spark=None,
            manifest=manifest(),
            expected_schemas={"usage": (1, None)},
            expected_paths=paths,
        )


def test_all_manifest_paths_are_checked_before_any_table_is_read():
    first = manifest().tables[0]
    second = first.model_copy(update={"name": "other", "path": TABLE + "-other"})
    multiple = manifest().model_copy(update={"tables": (first, second)})
    with pytest.raises(ValueError, match="independently configured paths"):
        load_pinned_tables(
            spark=None,
            manifest=multiple,
            expected_schemas={"usage": (1, None), "other": (1, None)},
            expected_paths={"usage": TABLE, "other": TABLE + "-wrong"},
        )

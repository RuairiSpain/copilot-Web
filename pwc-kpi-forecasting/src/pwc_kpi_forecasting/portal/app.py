"""The forecast portal: dashboards, alert settings, dead letters and access rights.

App Service signs people in with Entra ID and passes their identity in a header. It removes
that header from outside requests, so the portal refuses to start without that protection.
"""

import base64
import json
import logging
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib.resources import files
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from pwc_kpi_forecasting.contracts import ADDRESS_PATTERN, KPI, NodeId, utc_now
from pwc_kpi_forecasting.notifications import DeliveryState
from pwc_kpi_forecasting.observability import configure_logging
from pwc_kpi_forecasting.operations.store import SQL_AUDIENCE, Store, connect
from pwc_kpi_forecasting.portal.data import NotVisible, PortalData, SelfGrant

LOGGER = logging.getLogger(__name__)
OPERATOR = "Kpi.Operator"
ACCESS_ADMIN = "Kpi.AccessAdmin"
STATIC = files("pwc_kpi_forecasting.portal") / "static"
# App Service names a claim by its short name or by its older URI.
_SCHEMAS = "http://schemas.microsoft.com/identity/claims"
OBJECT_ID = ("oid", f"{_SCHEMAS}/objectidentifier")
TENANT_ID = ("tid", f"{_SCHEMAS}/tenantid")
EMAIL = (
    "email",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "preferred_username",
)
ROLES = ("roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role")
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def _printable(value: str) -> str:
    if value and not value.isprintable():
        raise ValueError("Use one line of printable text")
    return value.strip()


Line = Annotated[str, AfterValidator(_printable)]


@dataclass(frozen=True)
class PortalSettings:
    environment: str
    tenant_id: UUID
    base_url: str
    recipient_domains: frozenset[str]
    replay_max_items: int = 100

    @classmethod
    def from_environment(cls, values: dict[str, str]) -> "PortalSettings":
        if values.get("WEBSITE_AUTH_ENABLED", "").lower() != "true":
            raise RuntimeError("The portal needs App Service authentication")
        domains = json.loads(values["KPI_RECIPIENT_DOMAINS"])
        return cls(
            environment=values["KPI_ENVIRONMENT"],
            tenant_id=UUID(values["KPI_TENANT_ID"]),
            base_url=values["KPI_PORTAL_URL"].rstrip("/"),
            recipient_domains=frozenset(domain.lower() for domain in domains),
            replay_max_items=int(values.get("KPI_REPLAY_MAX_ITEMS", "100")),
        )


@dataclass(frozen=True)
class Person:
    user_id: UUID
    name: str
    email: str
    roles: frozenset[str]


def read_person(header: str | None, settings: PortalSettings) -> Person:
    """Read the identity that App Service verified."""
    try:
        principal = json.loads(base64.b64decode(header or "", validate=True))
        claims: dict[str, list[str]] = {}
        for claim in principal["claims"]:
            claims.setdefault(claim["typ"], []).append(claim["val"])

        def values(names: tuple[str, ...]) -> list[str]:
            return next((claims[name] for name in names if name in claims), [])

        tenant = UUID(values(TENANT_ID)[0])
        user = UUID(values(OBJECT_ID)[0])
        email = values(EMAIL)[0]
        name = values(("name",)) or [email]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise HTTPException(401, "Sign in again") from None
    domain = email.rpartition("@")[2].lower()
    if (
        tenant != settings.tenant_id
        or len(email) > 254
        or not ADDRESS_PATTERN.fullmatch(email)
        or domain not in settings.recipient_domains
    ):
        raise HTTPException(403, "This account cannot use the portal")
    shown = "".join(character for character in name[0] if character.isprintable())[:200]
    return Person(user, shown or email, email, frozenset(values(ROLES)))


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SubscriptionBody(Body):
    node: NodeId = Field(max_length=200)
    kpi: KPI
    description: Line = Field(max_length=200)
    threshold_percent: float = Field(ge=0, le=10_000)
    direction: Literal["above", "below", "either"]
    minimum_delta: float = Field(default=0, ge=0, le=1e14)
    enabled: bool = True


class DeadLetterBody(Body):
    action: Literal["retry", "discard"]
    ids: list[UUID] = Field(min_length=1, max_length=1000)
    reason: Line = Field(min_length=5, max_length=500)


class ReconciliationBody(Body):
    action: Literal["submitted", "dead_letter", "discard"]
    ids: list[UUID] = Field(min_length=1, max_length=1000)
    reason: Line = Field(min_length=5, max_length=500)


class ActivationBody(Body):
    active: bool


class ScopeBody(Body):
    node: NodeId = Field(max_length=200)
    kpi: KPI | Literal["*"]


class RoleBody(Body):
    name: Line = Field(min_length=1, max_length=100)
    scopes: list[ScopeBody] = Field(max_length=200)
    members: list[UUID] = Field(max_length=500)


def create_app(settings: PortalSettings, open_store: Callable[[], Store]) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request: Request, call_next: Any) -> Response:
        if request.method not in ("GET", "HEAD"):
            # A page of another site can send neither this header nor our origin.
            origin = request.headers.get("origin")
            if request.headers.get("x-kpi-request") != "1" or origin not in (
                None,
                settings.base_url,
            ):
                return JSONResponse({"detail": "Request refused"}, 403, HEADERS)
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.exception_handler(NotVisible)
    def not_visible(request: Request, error: NotVisible) -> Response:
        return JSONResponse({"detail": "Not found, or not shared with you"}, 404)

    @app.exception_handler(SelfGrant)
    def self_grant(request: Request, error: SelfGrant) -> Response:
        return JSONResponse(
            {"detail": "Another access administrator must change your own access"}, 403
        )

    @app.exception_handler(Exception)
    def failed(request: Request, error: Exception) -> Response:
        LOGGER.error("Request failed", exc_info=error, extra={"event_code": "request_failed"})
        # This handler runs outside the middleware above.
        return JSONResponse({"detail": "The portal could not answer. Try again."}, 500, HEADERS)

    def person(request: Request) -> Person:
        return read_person(request.headers.get("x-ms-client-principal"), settings)

    def store() -> Iterator[Store]:
        opened = open_store()
        try:
            yield opened
        finally:
            opened.connection.close()

    Who = Annotated[Person, Depends(person)]
    Database = Annotated[Store, Depends(store)]

    def reader(who: Who, database: Database) -> PortalData:
        data = PortalData(database, who.user_id)
        if not data.sign_in(who.name, who.email):
            raise HTTPException(403, "An access administrator must activate your account")
        return data

    def holder(role: str) -> Callable[..., PortalData]:
        def check(who: Who, database: Database) -> PortalData:
            if role not in who.roles:
                raise HTTPException(403, "You do not have this role")
            data = PortalData(database, who.user_id)
            data.sign_in(who.name, who.email)
            return data

        return check

    Reader = Annotated[PortalData, Depends(reader)]
    Operator = Annotated[PortalData, Depends(holder(OPERATOR))]
    AccessAdmin = Annotated[PortalData, Depends(holder(ACCESS_ADMIN))]

    @app.get("/healthz")
    def health() -> dict[str, str]:
        # Without the database: restarting the portal does not repair a database.
        return {"status": "ok"}

    @app.get("/api/me")
    def me(who: Who, database: Database) -> dict[str, Any]:
        data = PortalData(database, who.user_id)
        active = data.sign_in(who.name, who.email)
        return {
            "name": who.name,
            "active": active,
            "operator": OPERATOR in who.roles,
            "access_admin": ACCESS_ADMIN in who.roles,
            "environment": settings.environment,
            "publication": data.publication() if active else None,
            "start": data.start() if active else None,
        }

    @app.get("/api/search")
    def search(
        data: Reader,
        text: Annotated[str, Query(min_length=1, max_length=100)],
        kpi: Annotated[str, Query(min_length=1, max_length=100)],
    ) -> list:
        return data.search(text, kpi)

    @app.get("/api/series")
    def series(
        data: Reader, node: Annotated[str, Query(max_length=200)], kpi: KPI
    ) -> dict[str, Any]:
        return data.series(node, kpi)

    @app.get("/api/anomalies/{identifier}")
    def anomaly(data: Reader, identifier: UUID) -> dict[str, Any]:
        return data.anomaly(identifier)

    @app.get("/api/subscriptions")
    def subscriptions(data: Reader) -> list:
        return data.subscriptions()

    @app.put("/api/subscriptions", status_code=204)
    def subscribe(data: Reader, body: SubscriptionBody) -> None:
        data.subscribe(**body.model_dump())

    @app.delete("/api/subscriptions/{identifier}", status_code=204)
    def unsubscribe(data: Reader, identifier: UUID) -> None:
        data.unsubscribe(identifier)

    @app.get("/api/delivery")
    def delivery(data: Operator) -> dict[str, Any]:
        return data.delivery(settings.replay_max_items)

    @app.post("/api/dead-letters")
    def resolve(data: Operator, body: DeadLetterBody) -> dict[str, int]:
        if len(body.ids) > settings.replay_max_items:
            raise HTTPException(422, f"Select at most {settings.replay_max_items} emails")
        retry = body.action == "retry"
        done = data.store.resolve_dead_letters(
            body.ids,
            target=DeliveryState.QUEUED if retry else DeliveryState.DISCARDED,
            actor=data.user,
            reason=body.reason,
            now=utc_now(),
        )
        return {"changed": done}

    @app.post("/api/reconciliations")
    def reconcile(data: Operator, body: ReconciliationBody) -> dict[str, int]:
        if len(body.ids) > settings.replay_max_items:
            raise HTTPException(422, f"Select at most {settings.replay_max_items} emails")
        target = {
            "submitted": DeliveryState.SUBMITTED,
            "dead_letter": DeliveryState.DEAD_LETTERED,
            "discard": DeliveryState.DISCARDED,
        }[body.action]
        done = data.store.resolve_reconciliation(
            body.ids,
            target=target,
            actor=data.user,
            reason=body.reason,
            now=utc_now(),
        )
        return {"changed": done}

    @app.get("/api/access")
    def access(data: AccessAdmin) -> dict[str, Any]:
        return data.access()

    @app.put("/api/access/users/{identifier}", status_code=204)
    def activate(data: AccessAdmin, identifier: UUID, body: ActivationBody) -> None:
        data.set_active(identifier, body.active)

    @app.put("/api/access/role", status_code=204)
    def save_role(data: AccessAdmin, body: RoleBody) -> None:
        data.save_role(body.name, [(item.node, item.kpi) for item in body.scopes], body.members)

    @app.delete("/api/access/role", status_code=204)
    def delete_role(data: AccessAdmin, name: Annotated[str, Query(max_length=100)]) -> None:
        data.delete_role(name)

    def page() -> FileResponse:
        return FileResponse(str(STATIC / "index.html"), media_type="text/html")

    # The page itself holds no data. Its script asks the API, which checks the rights.
    for path in ("/", "/anomalies/{identifier}", "/alerts", "/dead-letters", "/access"):
        app.get(path, include_in_schema=False)(page)
    app.mount("/static", StaticFiles(directory=str(STATIC)))
    return app


def create() -> FastAPI:
    """The portal as it runs in App Service, with its managed identity."""
    import mssql_python
    from azure.identity import ManagedIdentityCredential

    configure_logging()
    settings = PortalSettings.from_environment(dict(os.environ))
    server, database = os.environ["KPI_SQL_SERVER"], os.environ["KPI_SQL_DATABASE"]
    credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])

    def open_store() -> Store:
        token = credential.get_token(SQL_AUDIENCE).token
        return Store(connect(server, database, token, driver=mssql_python))

    return create_app(settings, open_store)

"""budget-guard: makes the public API private once the month's spend reaches the budget
(ADR-0011). The last line of defence behind the per-caller limits (katalogi.api.limits).

The billing budget publishes the month's cost to Pub/Sub several times a day, whether or not
a threshold was crossed, and Pub/Sub pushes each message here. Once the cost reaches
`budget_guard_at` of the budget, the guard removes allUsers from the API's invoker role.
Google then turns strangers away before they reach the API, and requests it turns away
aren't billed. Every other part of the platform keeps running.

Opening the API again is deliberate: `make plan-dev && make apply-dev` puts the grant back
(Terraform still declares it), once you know why the spend got there.

Run with: uvicorn katalogi.budget_guard:create_app --factory

Only Pub/Sub's push identity may invoke this service (Cloud Run checks its OIDC token). A
2xx acks the message; a failure to change the policy is a 500, so Pub/Sub retries.
"""

from typing import Any, Protocol

import structlog
from fastapi import FastAPI, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from katalogi import __version__
from katalogi.config import Settings, get_settings
from katalogi.log import configure_logging
from katalogi.pubsub import PushEnvelope

log = structlog.get_logger("katalogi.budget_guard")

INVOKER = "roles/run.invoker"
PUBLIC = frozenset({"allUsers", "allAuthenticatedUsers"})


class BudgetStatus(BaseModel):
    """A budget notification (Cloud Billing's schema 1.0); only the fields used here."""

    model_config = ConfigDict(populate_by_name=True)

    budget_name: str = Field("", alias="budgetDisplayName")
    cost: float = Field(alias="costAmount")
    budget: float = Field(alias="budgetAmount")
    currency: str = Field("", alias="currencyCode")
    interval_start: str = Field("", alias="costIntervalStart")

    def reached(self, fraction: float) -> bool:
        return self.budget > 0 and self.cost >= self.budget * fraction


class ApiAccess(Protocol):
    def make_private(self) -> list[str]:
        """Remove public access. Returns the members removed: empty if it was private."""
        ...


def without_public_invokers(
    bindings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """The policy's bindings without public invokers, and the members removed."""
    kept: list[dict[str, Any]] = []
    removed: list[str] = []
    for binding in bindings:
        members = binding.get("members", [])
        if binding.get("role") == INVOKER:
            removed += [m for m in members if m in PUBLIC]
            members = [m for m in members if m not in PUBLIC]
        if members:
            kept.append({**binding, "members": members})
    return kept, removed


class CloudRunAccess:
    """Edits one Cloud Run service's IAM policy. The guard's identity may only read and set
    that service's policy (terraform/envs/dev/budget_guard.tf)."""

    def __init__(self, service: str, session: Any = None) -> None:
        self._url = f"https://run.googleapis.com/v2/{service}"
        self._session = session

    def _authorized(self) -> Any:
        if self._session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession

            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            self._session = AuthorizedSession(credentials)  # type: ignore[no-untyped-call]
        return self._session

    def make_private(self) -> list[str]:
        session = self._authorized()
        response = session.get(f"{self._url}:getIamPolicy", timeout=30)
        response.raise_for_status()
        policy = response.json()
        bindings, removed = without_public_invokers(policy.get("bindings", []))
        if removed:
            # The policy's etag makes this fail, rather than overwrite, if it changed meanwhile.
            policy["bindings"] = bindings
            response = session.post(
                f"{self._url}:setIamPolicy", json={"policy": policy}, timeout=30
            )
            response.raise_for_status()
        return removed


def create_app(settings: Settings | None = None, access: ApiAccess | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if access is None:
        if not settings.budget_guard_service:
            raise RuntimeError("BUDGET_GUARD_SERVICE is not set: no service to guard")
        access = CloudRunAccess(settings.budget_guard_service)
    guard: ApiAccess = access

    app = FastAPI(title="Katalogi budget-guard", version=__version__)

    @app.post("/budget", status_code=204)
    def budget_notification(envelope: PushEnvelope) -> Response:
        message_id = envelope.message.message_id
        try:
            status = BudgetStatus.model_validate_json(envelope.message.decoded())
        except (ValueError, ValidationError) as exc:  # retrying can't fix a bad message
            log.error("budget_notification_unreadable", message_id=message_id, error=str(exc)[:500])
            return Response(status_code=204)

        reached = status.reached(settings.budget_guard_at)
        log.info(
            "budget_notification",
            budget=status.budget_name,
            cost=status.cost,
            amount=status.budget,
            currency=status.currency,
            interval_start=status.interval_start,
            reached=reached,
        )
        if reached:
            removed = guard.make_private()
            if removed:
                log.error(  # an error, so it stands out: the public API is now off
                    "api_made_private",
                    service=settings.budget_guard_service,
                    removed=removed,
                    cost=status.cost,
                    amount=status.budget,
                    currency=status.currency,
                )
        return Response(status_code=204)

    return app

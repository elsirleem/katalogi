import base64
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from katalogi.budget_guard import BudgetStatus, CloudRunAccess, create_app, without_public_invokers
from katalogi.config import Settings

SERVICE = "projects/p/locations/europe-north1/services/api"


class FakeAccess:
    def __init__(self, public: bool = True) -> None:
        self.public = public
        self.calls = 0

    def make_private(self) -> list[str]:
        self.calls += 1
        was_public, self.public = self.public, False
        return ["allUsers"] if was_public else []


def push(payload: Any) -> dict[str, Any]:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return {
        "message": {"data": base64.b64encode(raw).decode(), "messageId": "1"},
        "subscription": "s",
    }


def notification(cost: float, budget: float = 10.0) -> dict[str, Any]:
    """As Cloud Billing sends it (schema 1.0)."""
    return {
        "budgetDisplayName": "katalogi-dev",
        "alertThresholdExceeded": 1.0,
        "costAmount": cost,
        "costIntervalStart": "2026-12-01T08:00:00Z",
        "budgetAmount": budget,
        "budgetAmountType": "SPECIFIED_AMOUNT",
        "currencyCode": "EUR",
    }


def client(access: FakeAccess, at: float = 1.0) -> TestClient:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, log_format="console", budget_guard_service=SERVICE, budget_guard_at=at
    )
    return TestClient(create_app(settings, access))


@pytest.mark.parametrize(("cost", "expected"), [(9.99, False), (10.0, True), (12.5, True)])
def test_the_budget_is_reached_at_its_amount(cost: float, expected: bool) -> None:
    status = BudgetStatus.model_validate(notification(cost))
    assert status.reached(1.0) is expected


def test_a_zero_budget_is_never_reached() -> None:
    assert not BudgetStatus.model_validate(notification(5, budget=0)).reached(1.0)


def test_below_the_budget_nothing_changes() -> None:
    access = FakeAccess()
    response = client(access).post("/budget", json=push(notification(4.2)))
    assert response.status_code == 204
    assert access.calls == 0


def test_at_the_budget_the_api_is_made_private_once() -> None:
    access = FakeAccess()
    guard = client(access)

    for _ in range(2):  # notifications keep coming; the second finds it private already
        assert guard.post("/budget", json=push(notification(10.3))).status_code == 204

    assert access.calls == 2
    assert not access.public


def test_the_trip_point_is_configurable() -> None:
    access = FakeAccess()
    client(access, at=0.5).post("/budget", json=push(notification(5.0)))
    assert not access.public


@pytest.mark.parametrize("payload", [b"not json", {"costAmount": "lots"}, {"other": 1}])
def test_an_unreadable_message_is_acked_and_changes_nothing(payload: Any) -> None:
    access = FakeAccess()
    assert client(access).post("/budget", json=push(payload)).status_code == 204
    assert access.calls == 0


def test_bad_base64_is_acked() -> None:
    access = FakeAccess()
    body = {"message": {"data": "%%%", "messageId": "1"}}
    assert client(access).post("/budget", json=body).status_code == 204


def test_without_a_service_to_guard_it_refuses_to_start() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="BUDGET_GUARD_SERVICE"):
        create_app(settings)


def test_only_public_invokers_are_removed() -> None:
    bindings = [
        {"role": "roles/run.invoker", "members": ["allUsers", "serviceAccount:ci@p.iam"]},
        {"role": "roles/run.invoker", "members": ["allAuthenticatedUsers"]},
        {"role": "roles/run.developer", "members": ["allUsers"]},  # not ours to judge
    ]
    kept, removed = without_public_invokers(bindings)
    assert removed == ["allUsers", "allAuthenticatedUsers"]
    assert kept == [
        {"role": "roles/run.invoker", "members": ["serviceAccount:ci@p.iam"]},
        {"role": "roles/run.developer", "members": ["allUsers"]},
    ]


class FakeResponse:
    def __init__(self, body: dict[str, Any]) -> None:
        self.body = body

    def raise_for_status(self) -> None: ...

    def json(self) -> dict[str, Any]:
        return self.body


class FakeSession:
    def __init__(self, policy: dict[str, Any]) -> None:
        self.policy = policy
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, timeout: float) -> FakeResponse:
        assert url == f"https://run.googleapis.com/v2/{SERVICE}:getIamPolicy"
        return FakeResponse(self.policy)

    def post(self, url: str, json: dict[str, Any], timeout: float) -> FakeResponse:
        self.posts.append((url, json))
        return FakeResponse(json["policy"])


def test_cloud_run_access_sets_the_policy_without_allusers_keeping_its_etag() -> None:
    session = FakeSession(
        {"etag": "BwY=", "bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]}
    )
    assert CloudRunAccess(SERVICE, session).make_private() == ["allUsers"]
    [(url, body)] = session.posts
    assert url.endswith(":setIamPolicy")
    assert body == {"policy": {"etag": "BwY=", "bindings": []}}


def test_cloud_run_access_leaves_a_private_service_alone() -> None:
    session = FakeSession({"etag": "BwY=", "bindings": []})
    assert CloudRunAccess(SERVICE, session).make_private() == []
    assert session.posts == []

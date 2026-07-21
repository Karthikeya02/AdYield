"""Tests for the shared service plumbing: HTTP clients, app factory, catalogue.

The Kafka wrapper is deliberately not unit-tested — it is a thin binding over
librdkafka with no branching logic of our own, and the integration smoke test
covers it against a real broker.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from adyield.common import clients
from adyield.common.service import create_app
from adyield.demand import catalogue


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload if payload is not None else {}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "boom", request=httpx.Request("GET", "http://x"), response=self
            )

    def json(self):
        return self._payload


class FakeClient:
    """Stands in for httpx.Client, replaying a scripted sequence of outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def fake_http(monkeypatch):
    def install(*outcomes):
        fake = FakeClient(outcomes)
        monkeypatch.setattr(clients.httpx, "Client", fake)
        return fake

    return install


# --- retry behaviour --------------------------------------------------------


def test_transient_connect_error_is_retried(fake_http):
    fake = fake_http(httpx.ConnectError("refused"), FakeResponse({"ok": True}))

    result = clients._request("GET", "http://svc/thing")

    assert result == {"ok": True}
    assert len(fake.calls) == 2


def test_persistent_failure_raises_after_retries(fake_http):
    fake = fake_http(httpx.ConnectError("refused"), httpx.ConnectError("refused"))

    with pytest.raises(RuntimeError, match="failed"):
        clients._request("GET", "http://svc/thing")

    assert len(fake.calls) == 2


def test_http_errors_are_not_retried(fake_http):
    """A 409 oversell is a real answer, not a transient fault — surface it."""
    fake = fake_http(FakeResponse(status_code=409))

    with pytest.raises(httpx.HTTPStatusError):
        clients._request("PATCH", "http://svc/thing")

    assert len(fake.calls) == 1


# --- client surface ---------------------------------------------------------


def test_empty_query_params_are_dropped(fake_http):
    fake = fake_http(FakeResponse([]))

    clients.InventoryClient("http://inv").list_slots(
        show_id="show-a", device_type=None, region="", limit=10
    )

    _, url, kwargs = fake.calls[0]
    assert url == "http://inv/slots"
    assert kwargs["params"] == {"show_id": "show-a", "limit": 10}


def test_trailing_slash_in_base_url_does_not_double(fake_http):
    fake = fake_http(FakeResponse({}))

    clients.InventoryClient("http://inv/").get_slot("slot-1")

    assert fake.calls[0][1] == "http://inv/slots/slot-1"


def test_reserve_sends_the_expected_body(fake_http):
    fake = fake_http(FakeResponse({}))

    clients.InventoryClient("http://inv").reserve("slot-1", 500, "guaranteed", "ord-1")

    method, url, kwargs = fake.calls[0]
    assert (method, url) == ("PATCH", "http://inv/slots/slot-1/reserve")
    assert kwargs["json"] == {
        "impressions": 500,
        "inventory_type": "guaranteed",
        "order_id": "ord-1",
    }


def test_allocation_is_sent_as_a_query_parameter(fake_http):
    fake = fake_http(FakeResponse({}))

    clients.InventoryClient("http://inv").set_allocation("slot-1", 250)

    _, url, kwargs = fake.calls[0]
    assert url == "http://inv/slots/slot-1/allocation"
    assert kwargs["params"] == {"guaranteed_impressions": 250}


# --- app factory ------------------------------------------------------------


def test_health_endpoint_reports_the_service_name():
    app = create_app("widget", init_infra=False)

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "widget"}


def test_startup_hook_runs_once():
    calls = []
    app = create_app("widget", on_startup=lambda: calls.append(1), init_infra=False)

    with TestClient(app):
        pass

    assert calls == [1]


# --- catalogue --------------------------------------------------------------


def test_ctv_is_priced_above_mobile_and_web():
    ctv = catalogue.base_cpm_for("ctv", "us-east", "drama")
    mobile = catalogue.base_cpm_for("mobile", "us-east", "drama")
    web = catalogue.base_cpm_for("web", "us-east", "drama")

    assert ctv > mobile > web


def test_sports_carries_the_highest_category_premium():
    sports = catalogue.base_cpm_for("ctv", "us-east", "sports")
    comedy = catalogue.base_cpm_for("ctv", "us-east", "comedy")

    assert sports > comedy


def test_regional_multipliers_apply():
    assert catalogue.base_cpm_for("ctv", "us-east", "drama") > catalogue.base_cpm_for(
        "ctv", "apac", "drama"
    )


def test_unknown_segment_falls_back_to_a_sane_default():
    assert catalogue.base_cpm_for("hologram", "mars", "opera") > 0


def test_every_show_has_a_complete_device_mix():
    for show in catalogue.SHOWS:
        assert sum(share for _, share in show.device_mix) == pytest.approx(1.0)
        assert show.breaks_per_episode >= 1

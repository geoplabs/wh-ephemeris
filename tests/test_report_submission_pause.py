from fastapi.testclient import TestClient
from fastapi.routing import APIRoute
import pytest

from api.app import app
from api.middleware.report_submission_pause import (
    REPORT_SUBMISSION_PATHS,
    is_report_submission_request,
)
from api.schemas.reports import ReportSubmissionStatus


QUEUED_REPORT_SUBMISSION_PATHS = tuple(sorted(REPORT_SUBMISSION_PATHS))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    with TestClient(app) as test_client:
        yield test_client


def test_pause_path_inventory_covers_every_report_submission_route():
    report_submit_routes = {
        route.path
        for route in app.routes
        if isinstance(route, APIRoute)
        and "POST" in route.methods
        and route.response_model is ReportSubmissionStatus
    }

    assert report_submit_routes == REPORT_SUBMISSION_PATHS


@pytest.mark.parametrize("path", QUEUED_REPORT_SUBMISSION_PATHS)
def test_pause_rejects_every_queued_report_submission_route(client, monkeypatch, path):
    monkeypatch.setenv("REPORT_SUBMISSIONS_PAUSED", "true")

    response = client.post(path, json={})

    assert response.status_code == 503
    assert response.json()["code"] == "REPORT_SUBMISSIONS_PAUSED"
    assert response.headers["Retry-After"] == "60"
    assert response.headers["Cache-Control"] == "no-store"


def test_pause_leaves_health_and_non_submission_apis_available(client, monkeypatch):
    monkeypatch.setenv("REPORT_SUBMISSIONS_PAUSED", "true")

    health = client.get("/__health")
    compute = client.post("/v1/forecasts/yearly", json={})
    status = client.get("/v1/reports/rpt_000000000000000000")
    download = client.get("/v1/reports/rpt_000000000000000000/download")

    assert health.status_code == 200
    assert health.json() == {"ok": True}
    assert compute.status_code == 422
    assert compute.status_code != 503
    assert status.status_code != 503
    assert download.status_code != 503


def test_pause_is_off_by_default_and_trailing_slash_is_normalized(client, monkeypatch):
    monkeypatch.delenv("REPORT_SUBMISSIONS_PAUSED", raising=False)

    assert is_report_submission_request("POST", "/v1/reports/")
    assert not is_report_submission_request("GET", "/v1/reports")
    assert not is_report_submission_request("POST", "/v1/forecasts/yearly")
    response = client.post("/v1/products/natal/report", json={})

    assert response.status_code == 422
    assert response.status_code != 503


def test_invalid_pause_setting_fails_closed(client, monkeypatch):
    monkeypatch.setenv("REPORT_SUBMISSIONS_PAUSED", "tru")

    response = client.post("/v1/products/natal/report", json={})

    assert response.status_code == 503
    assert response.json()["code"] == "REPORT_SUBMISSIONS_PAUSED"

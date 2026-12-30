"""Startup settings, the health check and the error format every endpoint shares."""

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import Settings
from app.errors import AppError
from app.main import create_app

VALID = {
    "database_url": "postgresql://user:db-secret@localhost:5432/postgres",
    "supabase_project_url": "https://example.supabase.co",
    "supabase_service_key": "key-secret",
}


def settings(**changes) -> Settings:
    return Settings(_env_file=None, **{**VALID, **changes})


class Teapot(AppError):
    status, code, message = 418, "teapot", "I am a teapot."


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: int


@pytest.fixture
def client():
    routes = APIRouter()

    @routes.get("/teapot")
    async def teapot():
        raise Teapot

    @routes.get("/crash")
    async def crash():
        raise RuntimeError("internal detail")

    @routes.post("/body")
    async def body(body: Body):
        return body

    app = create_app(settings())
    app.include_router(routes)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_health(client):
    response = client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_expected_errors_use_their_status_and_code(client):
    response = client.get("/teapot")
    assert response.status_code == 418
    assert response.json() == {"error": {"code": "teapot", "message": "I am a teapot."}}


def test_unexpected_errors_do_not_reveal_details(client):
    response = client.get("/crash")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "internal detail" not in response.text


def test_invalid_input_names_the_field_but_does_not_echo_the_value(client):
    response = client.post("/body", json={"size": "submitted-value"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert [field["field"] for field in error["fields"]] == ["body.size"]
    assert "submitted-value" not in response.text


@pytest.mark.parametrize("content", ["{not json", "", '{"size": 1, "\\ud800": 1}'])
def test_malformed_bodies_are_rejected(client, content):
    response = client.post(
        "/body", content=content, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_routing_errors_use_the_same_format(client):
    missing, wrong_method = client.get("/missing"), client.post("/health")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_found")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"
    assert "GET" in wrong_method.headers["allow"]


@pytest.mark.parametrize(
    "changes",
    [
        {"database_url": "not a url"},
        {"database_url": "mysql://user:db-secret@localhost/x"},
        {"supabase_project_url": "http://example.supabase.co"},
        {"supabase_service_key": ""},
    ],
)
def test_bad_settings_stop_startup_without_printing_secrets(changes):
    with pytest.raises(ValidationError) as caught:
        settings(**changes)
    assert "secret" not in str(caught.value)


def test_missing_settings_stop_startup_without_printing_secrets(monkeypatch):
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", VALID["database_url"])
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)
    assert "supabase_service_key" in str(caught.value)
    assert "db-secret" not in str(caught.value)

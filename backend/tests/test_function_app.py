import json
from unittest.mock import Mock

import azure.functions as func
import pytest

import function_app
from function_app import app
from pattern_store import CosmosAccessError


@pytest.fixture(scope="module")
def functions():
    return {function.get_function_name(): function for function in app.get_functions()}


def test_health_is_registered_as_anonymous_get(functions):
    route = functions["health"].get_trigger().get_dict_repr()
    assert route["route"] == "health"
    assert route["authLevel"] == func.AuthLevel.ANONYMOUS
    assert route["methods"] == [func.HttpMethod.GET]


def test_health_reports_api_liveness(functions):
    handler = functions["health"].get_user_function()
    request = func.HttpRequest(method="GET", url="/api/health", body=b"")

    response = handler(request)

    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert json.loads(response.get_body()) == {
        "status": "ok",
        "service": "ChaosComposer API",
    }


def test_readiness_is_registered_as_function_key_protected_get(functions):
    route = functions["cosmos_readiness"].get_trigger().get_dict_repr()
    assert route["route"] == "health/cosmos"
    assert route["authLevel"] == func.AuthLevel.FUNCTION
    assert route["methods"] == [func.HttpMethod.GET]


def test_health_does_not_initialize_cosmos(functions, monkeypatch):
    repo_factory = Mock(side_effect=AssertionError("Health should not access Cosmos"))
    monkeypatch.setattr(function_app, "get_chain_repository", repo_factory)
    request = func.HttpRequest(method="GET", url="/api/health", body=b"")

    assert functions["health"].get_user_function()(request).status_code == 200
    repo_factory.assert_not_called()


def test_readiness_calls_repository_check(functions, monkeypatch):
    repo = Mock()
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: repo)
    request = func.HttpRequest(method="GET", url="/api/health/cosmos", body=b"")

    response = functions["cosmos_readiness"].get_user_function()(request)

    repo.check_ready.assert_called_once_with()
    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"status": "ok", "dependency": "cosmos"}


def test_readiness_returns_safe_error_for_failed_credentials(functions, monkeypatch, caplog):
    detail = "Cosmos access denied. Check the Cosmos DB for NoSQL data-plane role."
    monkeypatch.setattr(function_app, "get_chain_repository", Mock(side_effect=CosmosAccessError(detail)))
    request = func.HttpRequest(method="GET", url="/api/health/cosmos", body=b"")

    response = functions["cosmos_readiness"].get_user_function()(request)

    assert response.status_code == 503
    assert detail in caplog.text
    assert json.loads(response.get_body()) == {
        "code": "storage_unavailable",
        "detail": "Game storage is unavailable.",
    }



def test_openapi_lists_current_gameplay_and_authenticated_negotiate(functions):
    request = func.HttpRequest(method="GET", url="/api/openapi.json", body=b"")

    response = functions["openapi_json"].get_user_function()(request)
    spec = json.loads(response.get_body())

    assert response.status_code == 200
    assert "200" in spec["paths"]["/api/health"]["get"]["responses"]
    assert "201" in spec["paths"]["/api/sessions"]["post"]["responses"]
    assert "/api/negotiate" not in spec["paths"]
    assert "/api/sessions/{session_code}/realtime/negotiate" in spec["paths"]
    assert "negotiate" not in functions


def test_start_prompt_and_advance_routes_are_wired_with_signalr_bindings(functions, monkeypatch):
    for fn_name in ("start_session", "submit_prompt", "advance_round"):
        bindings = [b.get_dict_repr() for b in functions[fn_name].get_bindings()]
        assert any(b.get("type") == "signalR" and b.get("name") == "signalRMessages" for b in bindings)

    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: Mock())
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: Mock())

    start_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    prompt_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    advance_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    monkeypatch.setattr(function_app, "execute_start_game", start_mock)
    monkeypatch.setattr(function_app, "execute_submit_prompt", prompt_mock)
    monkeypatch.setattr(function_app, "execute_advance_round", advance_mock)

    out = Mock()
    req = func.HttpRequest(method="POST", url="/api/sessions/k7qx/start", route_params={"session_code": "k7qx"}, body=b"{}")

    assert functions["start_session"].get_user_function()(req, out).status_code == 200
    assert start_mock.call_args.kwargs["session_code"] == "K7QX"

    assert functions["submit_prompt"].get_user_function()(req, out).status_code == 200
    assert prompt_mock.call_args.kwargs["session_code"] == "K7QX"

    assert functions["advance_round"].get_user_function()(req, out).status_code == 200
    assert advance_mock.call_args.kwargs["session_code"] == "K7QX"

    bad_req = func.HttpRequest(method="POST", url="/api/sessions/bad!/start", route_params={"session_code": "bad!"}, body=b"{}")
    assert functions["start_session"].get_user_function()(bad_req, out).status_code == 404
    assert functions["submit_prompt"].get_user_function()(bad_req, out).status_code == 404
    assert functions["advance_round"].get_user_function()(bad_req, out).status_code == 404

import json
from types import SimpleNamespace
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


def test_endgame_routes_are_registered_and_documented(functions):
    get_route = functions['get_endgame'].get_trigger().get_dict_repr()
    post_route = functions['submit_endgame'].get_trigger().get_dict_repr()
    assert get_route['route'] == 'sessions/{session_code}/endgame'
    assert get_route['methods'] == [func.HttpMethod.GET]
    assert post_route['route'] == 'sessions/{session_code}/endgame/{action}'
    assert post_route['methods'] == [func.HttpMethod.POST]
    response = functions['openapi_json'].get_user_function()(func.HttpRequest(method='GET', url='/api/openapi.json', body=b''))
    paths = json.loads(response.get_body())['paths']
    assert 'get' in paths['/api/sessions/{session_code}/endgame']
    assert 'post' in paths['/api/sessions/{session_code}/endgame/{action}']


def test_endgame_rejects_invalid_room_codes_before_storage_access(functions, monkeypatch):
    monkeypatch.setattr(function_app, 'get_gameplay_room_repository', Mock(side_effect=AssertionError('No storage lookup for invalid code')))
    req = func.HttpRequest(method='GET', url='/api/sessions/bad/endgame', body=b'', route_params={'session_code': 'bad'})
    assert functions['get_endgame'].get_user_function()(req).status_code == 404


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


def test_ai_probe_is_admin_only_and_disabled_by_default(functions, monkeypatch):
    import ai_smoke

    route = functions["ai_readiness"].get_trigger().get_dict_repr()
    assert route["route"] == "health/ai"
    assert route["authLevel"] == func.AuthLevel.ADMIN
    assert route["methods"] == [func.HttpMethod.POST]
    probe = Mock()
    monkeypatch.delenv("AZURE_OPENAI_ENABLE_SMOKE_CHECK", raising=False)
    monkeypatch.setattr(ai_smoke, "check_ai_deployment", probe)
    req = func.HttpRequest(method="POST", url="/api/health/ai", body=b"")
    handler = functions["ai_readiness"].get_user_function()
    assert handler(req, SimpleNamespace(invocation_id="unused")).status_code == 404
    probe.assert_not_called()


def test_ai_probe_uses_invocation_context_and_contains_failures(functions, monkeypatch):
    import ai_smoke
    from ai_service import AIAuthenticationError

    probe = Mock(side_effect=[
        {"status": "ok", "check": "embedding", "embedding_dimensions": 3},
        AIAuthenticationError("Provider error contains private detail"),
    ])
    monkeypatch.setattr(ai_smoke, "check_ai_deployment", probe)
    monkeypatch.setenv("AZURE_OPENAI_ENABLE_SMOKE_CHECK", "1")
    monkeypatch.setenv("AZURE_OPENAI_AUTH_MODE", "azure_cli")
    request = func.HttpRequest(method="POST", url="/api/health/ai", body=b"", params={"check": "embedding"})
    context = SimpleNamespace(invocation_id="ead41873-aa04-473b-a7f1-53156641037f")
    handler = functions["ai_readiness"].get_user_function()
    assert handler(request, context).status_code == 503
    probe.assert_not_called()

    monkeypatch.setenv("AZURE_OPENAI_AUTH_MODE", "managed_identity")
    assert json.loads(handler(request, context).get_body())["embedding_dimensions"] == 3
    probe.assert_called_once_with("embedding", context.invocation_id)
    response = handler(request, context)
    assert response.status_code == 503
    assert json.loads(response.get_body())["code"] == "authentication"
    assert b"private detail" not in response.get_body()
    health_request = func.HttpRequest(method="GET", url="/api/health", body=b"")
    assert functions["health"].get_user_function()(health_request).status_code == 200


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


def test_start_prompt_and_advance_routes_send_best_effort_notifications(functions, monkeypatch):
    for fn_name in ("start_session", "submit_prompt", "advance_round"):
        bindings = [b.get_dict_repr() for b in functions[fn_name].get_bindings()]
        assert not any(b.get("type") == "signalR" for b in bindings)

    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: Mock())
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: Mock())

    start_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    prompt_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    advance_mock = Mock(return_value=func.HttpResponse("{}", status_code=200, mimetype="application/json"))
    monkeypatch.setattr(function_app, "execute_start_game", start_mock)
    monkeypatch.setattr(function_app, "execute_submit_prompt", prompt_mock)
    monkeypatch.setattr(function_app, "execute_advance_round", advance_mock)

    out = Mock()
    monkeypatch.setattr(function_app, "GameNotifications", lambda: out)
    req = func.HttpRequest(method="POST", url="/api/sessions/k7qx/start", route_params={"session_code": "k7qx"}, body=b"{}")

    assert functions["start_session"].get_user_function()(req).status_code == 200
    assert start_mock.call_args.kwargs["session_code"] == "K7QX"
    assert start_mock.call_args.kwargs["signalr_out"] is out

    assert functions["submit_prompt"].get_user_function()(req).status_code == 200
    assert prompt_mock.call_args.kwargs["session_code"] == "K7QX"
    assert prompt_mock.call_args.kwargs["signalr_out"] is out

    assert functions["advance_round"].get_user_function()(req).status_code == 200
    assert advance_mock.call_args.kwargs["session_code"] == "K7QX"
    assert advance_mock.call_args.kwargs["signalr_out"] is out

    bad_req = func.HttpRequest(method="POST", url="/api/sessions/bad!/start", route_params={"session_code": "bad!"}, body=b"{}")
    assert functions["start_session"].get_user_function()(bad_req).status_code == 404
    assert functions["submit_prompt"].get_user_function()(bad_req).status_code == 404
    assert functions["advance_round"].get_user_function()(bad_req).status_code == 404


def test_deadline_timer_processes_bounded_repository_batch(functions, monkeypatch):
    trigger = functions["process_expired_games"].get_trigger().get_dict_repr()
    assert trigger["type"] == "timerTrigger"
    assert trigger["schedule"] == "*/15 * * * * *"
    rooms, chains = Mock(), Mock()
    rooms.expired_room_codes.return_value = ["K7QX", "ABCD"]
    reconciliation = Mock(side_effect=[CosmosAccessError("temporary error"), (Mock(), [])])
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: rooms)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chains)
    monkeypatch.setattr(function_app, "reconcile_room", reconciliation)
    functions["process_expired_games"].get_user_function()(Mock())
    assert [call.args[0] for call in reconciliation.call_args_list] == ["K7QX", "ABCD"]
    assert all(call.kwargs["expired_only"] for call in reconciliation.call_args_list)


def test_expired_state_refresh_reconciles_only_after_membership_check(functions, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from models import GameStatus, SessionState
    old = SessionState(session_code="K7QX", status="prompt_submission", state_version=1,
                       current_round=0, total_rounds=4, players=[], prompted_player_ids=[], submitted_player_ids=[],
                       round_deadline=datetime.now(timezone.utc) - timedelta(seconds=1))
    current = old.model_copy(update={"status": GameStatus.composing, "state_version": 2, "current_round": 1})
    room_repo, chain_repo = Mock(), Mock()
    reconcile = Mock(return_value=(current, []))
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chain_repo)
    monkeypatch.setattr(function_app, "reconcile_room", reconcile)
    handler = Mock(side_effect=[func.HttpResponse(status_code=401), func.HttpResponse(old.model_dump_json(), status_code=200)])
    monkeypatch.setattr(function_app, "run_player_handler", handler)
    req = func.HttpRequest(method="GET", url="/api/sessions/K7QX", body=b"")
    assert functions["get_session"].get_user_function()(req).status_code == 401
    reconcile.assert_not_called()
    response = functions["get_session"].get_user_function()(req)
    assert json.loads(response.get_body())["status"] == "composing"
    assert reconcile.call_args.args == ("K7QX", room_repo, chain_repo)
    assert reconcile.call_args.kwargs["expired_only"] is True


def test_check_ai_rate_limit_returns_429_with_retry_after():
    from chat_service import RateLimiter

    limiter = RateLimiter(max_events=2, window=30.0)
    no_token = func.HttpRequest(method="POST", url="/api/sessions/K7QX/prompts", body=b"{}")
    assert function_app._check_ai_rate_limit(no_token, "K7QX", limiter) is None

    req = func.HttpRequest(
        method="POST",
        url="/api/sessions/K7QX/prompts",
        body=b"{}",
        headers={"X-Player-Token": "player-token"},
    )
    assert function_app._check_ai_rate_limit(req, "K7QX", limiter) is None
    assert function_app._check_ai_rate_limit(req, "K7QX", limiter) is None

    blocked = function_app._check_ai_rate_limit(req, "K7QX", limiter)
    assert blocked is not None
    assert blocked.status_code == 429
    assert json.loads(blocked.get_body())["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) == 30

"""The load tester must keep up with the API it drives."""
import re

import function_app
from load_test import InProcessFunctionTransport, LoadTestConfig, offline_prompt_check, run_load_test
from gameplay_service import InMemoryRoomRepository
from pattern_store import InMemoryChainRepository


def run(rooms=3):
    room_repo, chain_repo = InMemoryRoomRepository(), InMemoryChainRepository()
    with offline_prompt_check():
        return run_load_test(
            LoadTestConfig(rooms=rooms, max_workers=rooms),
            lambda: InProcessFunctionTransport(room_repo, chain_repo),
        )


def test_every_simulated_game_completes():
    report = run()
    assert (report.completed_rooms, report.failed_requests) == (3, 0)


def test_every_endpoint_it_calls_exists_in_the_app():
    routes = set()
    # The SDK refuses to list the same app's functions twice, and other tests list them too.
    function_app.app.functions_bindings = {}
    functions = function_app.app.get_functions()
    function_app.app.functions_bindings = {}
    for function in functions:
        trigger = function.get_trigger().get_dict_repr()
        for method in trigger.get("methods") or []:
            routes.add((getattr(method, "value", method), re.sub(r"\{\w+\}", "{}", trigger["route"])))
    for endpoint in run(rooms=1).endpoint_stats:
        method, path = endpoint.split(" ")
        assert (method, re.sub(r"\{\w+\}", "{}", path.lstrip("/"))) in routes, endpoint

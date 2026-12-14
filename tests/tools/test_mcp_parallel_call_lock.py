"""A server that opted into ``supports_parallel_tool_calls`` really runs its calls concurrently.

The batch planner already admits such calls in one parallel segment, but every call then took the
server's ``_rpc_lock``: two calls to the same server still ran one after another.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tools import mcp_tool
from tools.mcp_tool_handlers import _make_tool_handler


class _Result:
    isError = False
    structuredContent = None

    def __init__(self):
        self.content = [SimpleNamespace(type="text", text="ok")]


@pytest.fixture
def mcp_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _peak_concurrency(mcp_loop, *, parallel_safe: bool) -> int:
    state = {"now": 0, "peak": 0}

    async def call_tool(tool_name, arguments=None):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.2)
        state["now"] -= 1
        return _Result()

    async def _lock():
        return asyncio.Lock()

    server = SimpleNamespace(
        session=SimpleNamespace(call_tool=call_tool),
        _rpc_lock=asyncio.run_coroutine_threadsafe(_lock(), mcp_loop).result(5),
    )

    def _run(coro_or_factory, timeout=30):
        coro = coro_or_factory() if callable(coro_or_factory) else coro_or_factory
        return asyncio.run_coroutine_threadsafe(coro, mcp_loop).result(timeout)

    safe = {"srv"} if parallel_safe else set()
    with patch.dict(mcp_tool._servers, {"srv": server}), \
         patch("tools.mcp_tool_loop._run_on_mcp_loop", side_effect=_run), \
         patch.object(mcp_tool, "_parallel_safe_servers", safe), \
         patch.dict(mcp_tool._server_error_counts, {}, clear=True):
        handler = _make_tool_handler("srv", "search", 30)
        results: list = []
        threads = [threading.Thread(target=lambda: results.append(handler({"q": "x"}))) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
    assert len(results) == 3 and all("ok" in str(result) for result in results), results
    return state["peak"]


def test_opted_in_server_runs_its_calls_concurrently(mcp_loop):
    assert _peak_concurrency(mcp_loop, parallel_safe=True) == 3


def test_other_servers_keep_one_call_at_a_time(mcp_loop):
    assert _peak_concurrency(mcp_loop, parallel_safe=False) == 1

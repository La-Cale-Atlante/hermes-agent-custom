"""Late ACP servers must stay reachable through this agent's scoped bridge."""
import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from acp.schema import McpServerStdio

from acp_adapter.server import HermesACPAgent
from acp_adapter.session import SessionManager
from agent.tool_executor import _parse_tool_call
from tools import tool_search as ts


def test_direct_mcp_is_explicit_and_never_grants_new_tools(monkeypatch):
    monkeypatch.setattr(ts, "_registry_toolset", lambda name: "mcp-docs")
    names = ["mcp__docs__read", "mcp__docs__write"]
    tools = [{"function": {"name": name}} for name in names]
    config = ts.ToolSearchConfig.from_raw({"direct_mcp": [names[0], "mcp__missing__read"]})
    monkeypatch.setattr(ts, "load_config_readonly", lambda: config)
    result = ts.assemble_tool_defs(tools, config=config)
    visible = {t["function"]["name"] for t in result.tool_defs}
    assert visible == {names[0], *ts.BRIDGE_TOOL_NAMES}
    assert ts.scoped_deferrable_names(tools) == {names[1]}
    assert ts.assemble_tool_defs(tools, config=ts.ToolSearchConfig.from_raw({})).deferred_count == 2


@pytest.mark.asyncio
async def test_first_search_waits_for_secondary_but_direct_calls_do_not(monkeypatch, tmp_path):
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def register(configs):
        if "archive" in configs:
            started.set()
            release.wait(5)
            done.set()

    manager = SessionManager(agent_factory=lambda: MagicMock(name="MockAIAgent"))
    server = HermesACPAgent(session_manager=manager)
    config = ts.ToolSearchConfig.from_raw({"background_mcp": ["archive"]})
    monkeypatch.setattr(ts, "load_config_readonly", lambda: config)
    monkeypatch.setattr("tools.mcp_tool_discovery.register_mcp_servers", register)
    monkeypatch.setattr("model_tools.get_tool_definitions", lambda **kw: [])
    servers = [McpServerStdio(name=n, command="unused", args=[], env=[]) for n in ("archive", "docs")]
    try:
        session = await server.new_session(cwd=str(tmp_path), mcp_servers=servers)
        agent = manager.get_session(session.session_id).agent
        assert started.wait(1) and not done.is_set()
        assert "archive" in next(t["function"]["description"] for t in agent.tools
                                 if t["function"]["name"] == ts.TOOL_SEARCH_NAME)

        def parse(name, arguments="{}"):
            call = SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))
            return _parse_tool_call(agent, call)

        parse("terminal")
        parse(ts.TOOL_DESCRIBE_NAME, '{"names": ["mcp__docs__read"]}')
        assert not done.is_set()
        search = asyncio.create_task(asyncio.to_thread(parse, ts.TOOL_SEARCH_NAME))
        await asyncio.sleep(.1)
        assert not search.done()
        release.set()
        await asyncio.wait_for(search, 2)
        assert done.is_set()
    finally:
        release.set()

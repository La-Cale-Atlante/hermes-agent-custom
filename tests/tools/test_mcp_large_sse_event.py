"""One MCP response delivered as a single SSE event larger than 1 MiB.

httpx2 >= 2.10 bounds every ``EventSource`` at 1 MiB by default. Left at that default, the SDK's HTTP
clients drop a large tool result (an image or a document in base64) that Hermes' own 10 MiB wire cap
accepts. Each test runs a real local MCP server and the real registration and tool-call path.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest

_SERVER = """
import asyncio, socket, sys
import uvicorn
from mcp.server import MCPServer
server = MCPServer("large")

@server.tool()
def blob(size: int) -> str:
    return "x" * size

app = server.sse_app() if sys.argv[1] == "sse" else server.streamable_http_app()
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
uv = uvicorn.Server(uvicorn.Config(app, log_level="warning"))

async def main():
    task = asyncio.create_task(uv.serve(sockets=[sock]))
    while not uv.started:
        await asyncio.sleep(0.01)
    open(sys.argv[2], "w", encoding="utf-8").write(str(sock.getsockname()[1]))
    await task

asyncio.run(main())
"""

_OVER_SDK_DEFAULT = 1024 * 1024 + 1


@pytest.mark.parametrize("transport", ["http", "sse"])
def test_tool_result_over_one_mib_reaches_the_agent(transport, tmp_path):
    from tools.mcp_tool_discovery import register_mcp_servers
    from tools.mcp_tool_lifecycle import shutdown_mcp_servers
    from tools.registry import registry

    script, port_file = tmp_path / "server.py", tmp_path / "port"
    script.write_text(_SERVER, encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(script), transport, str(port_file)])
    try:
        deadline = time.monotonic() + 60
        while not (port_file.exists() and port_file.read_text(encoding="utf-8")):
            assert proc.poll() is None and time.monotonic() < deadline, "the MCP test server did not start"
            time.sleep(0.05)
        base = f"http://127.0.0.1:{port_file.read_text(encoding='utf-8')}"
        entry = {"url": f"{base}/sse", "transport": "sse"} if transport == "sse" else {"url": f"{base}/mcp"}
        register_mcp_servers({"large": entry})
        result = json.loads(registry.dispatch("mcp__large__blob", {"size": _OVER_SDK_DEFAULT}))
        assert result.get("result") == "x" * _OVER_SDK_DEFAULT, str(result)[:300]
    finally:
        shutdown_mcp_servers()
        proc.terminate()
        proc.wait(10)

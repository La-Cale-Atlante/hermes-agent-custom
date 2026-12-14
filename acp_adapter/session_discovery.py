"""Client-selected secondary MCP servers for a single ACP agent."""

import contextvars
import logging
import threading

from tools import tool_search as ts

logger = logging.getLogger(__name__)


def _prefix(server):
    from tools.mcp_tool_schema import sanitize_mcp_name_component

    return f"mcp__{sanitize_mcp_name_component(server)}__"[:55]


def _needs_catalog(name, args, prefixes):
    if name == ts.TOOL_SEARCH_NAME:
        return True
    if name == ts.TOOL_CALL_NAME:
        entries, _ = ts.normalize_tool_call_entries(args)
        return any(entry["name"].startswith(prefixes) for entry in entries)
    names = args.get("names", [])
    if isinstance(names, str):
        names = [names]
    return isinstance(names, list) and any(str(n).startswith(prefixes) for n in names)


def register_session_servers(agent, configs, register):
    """Keep the caller's profile/cwd on both paths. Only existing ACP grants can be selected."""
    config = ts.load_config_readonly()
    background = config.background_mcp if config.enabled != "off" else ()
    # An explicitly direct tool must be present in the initial snapshot.
    secondary = {name: cfg for name, cfg in configs.items() if name in background
                 and not any(tool.startswith(_prefix(name)) for tool in config.direct_mcp)}
    if not secondary:
        register(configs)
        return ()

    def connect():
        try:
            register(secondary)
        except Exception:
            logger.warning("Background ACP MCP discovery failed")

    context = contextvars.copy_context()
    worker = threading.Thread(target=context.run, args=(connect,), daemon=True, name="acp-mcp-discovery")
    worker.start()
    prefixes = tuple(map(_prefix, secondary))

    def wait_for_catalog(name, args):
        if worker.is_alive() and _needs_catalog(name, args, prefixes):
            worker.join(timeout=45)

    agent._wait_for_acp_mcp = wait_for_catalog
    primary = {name: cfg for name, cfg in configs.items() if name not in secondary}
    if primary:
        register(primary)
    return tuple(secondary)


def with_discovery_hint(tools, names):
    """Keep the first prompt stable. The bridge reads the live scoped registry on demand."""
    if not names:
        return tools
    tools = list(tools or [])
    if not any(t["function"]["name"] == ts.TOOL_SEARCH_NAME for t in tools):
        tools.extend(ts.bridge_tool_schemas(0))
    for index, tool in enumerate(tools):
        fn = tool["function"]
        if fn["name"] == ts.TOOL_SEARCH_NAME:
            hint = " Also search here for tools from " + ", ".join(names) + " (connecting in background)."
            tools[index] = {**tool, "function": {**fn, "description": fn["description"] + hint}}
    return tools

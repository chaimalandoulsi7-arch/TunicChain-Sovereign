"""Synchronous MCP client used by the LangGraph nodes.

transport="memory" (default): real MCP JSON-RPC session with the in-process TuniWaterMCP server
                              (no subprocess, fast; same protocol messages as stdio).
transport="stdio":            spawns `python -m mcp_server.tuniwater_mcp` and talks over stdio.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    """Run a coroutine from sync code, even if the caller already has an event loop."""
    result: dict[str, Any] = {}

    def target():
        try:
            result["v"] = asyncio.run(coro)
        except BaseException as e:  # noqa: BLE001
            result["e"] = e

    t = threading.Thread(target=target)
    t.start()
    t.join()
    if "e" in result:
        raise result["e"]
    return result["v"]


def _decode(contents) -> Any:
    texts = [getattr(c, "text", None) for c in contents]
    texts = [t for t in texts if t is not None]
    if not texts:
        return None
    joined = texts[0] if len(texts) == 1 else "[" + ",".join(texts) + "]"
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return joined


class MCPToolClient:
    def __init__(self, transport: str | None = None):
        self.transport = transport or os.environ.get("MCP_TRANSPORT", "memory")

    async def _with_session(self, fn):
        if self.transport == "stdio":
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "mcp_server.tuniwater_mcp"], cwd=str(ROOT), env=dict(os.environ)
            )
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    return await fn(s)
        from .tuniwater_mcp import mcp as server

        async with create_connected_server_and_client_session(server._mcp_server) as s:
            return await fn(s)

    def call_tool(self, name: str, arguments: dict) -> Any:
        async def f(s):
            res = await s.call_tool(name, arguments)
            if res.isError:
                raise RuntimeError(f"MCP tool {name} failed: {_decode(res.content)}")
            if getattr(res, "structuredContent", None):
                sc = res.structuredContent
                return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
            return _decode(res.content)

        return _run(self._with_session(f))

    def read_resource(self, uri: str) -> Any:
        async def f(s):
            res = await s.read_resource(uri)
            return _decode(res.contents)

        return _run(self._with_session(f))

    def get_prompt(self, name: str, arguments: dict) -> str:
        async def f(s):
            res = await s.get_prompt(name, arguments)
            return "\n".join(getattr(m.content, "text", "") for m in res.messages)

        return _run(self._with_session(f))

    def list_capabilities(self) -> dict:
        async def f(s):
            tools = await s.list_tools()
            templates = await s.list_resource_templates()
            prompts = await s.list_prompts()
            return {
                "tools": [t.name for t in tools.tools],
                "resource_templates": [t.uriTemplate for t in templates.resourceTemplates],
                "prompts": [p.name for p in prompts.prompts],
            }

        return _run(self._with_session(f))

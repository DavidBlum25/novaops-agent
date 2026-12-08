"""Synchronous facade over an MCP stdio client. The graph talks to tools ONLY through this.

The application injects `caller_id` and `request_id` into every call and hides them from the
schemas shown to the model — caller identity is never a model inference.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

INJECTED = ("caller_id", "request_id")


class McpToolClient:
    def __init__(self, env: dict[str, str] | None = None):
        self._env = {**os.environ, **(env or {})}
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._ready = asyncio.run_coroutine_threadsafe(self._start(), self._loop)
        self._ready.result(timeout=60)
        self._tools: dict[str, dict] = {}
        self._refresh()

    async def _start(self):
        params = StdioServerParameters(command=sys.executable, args=["-m", "novaops.mcp_server"], env=self._env)
        self._cm = stdio_client(params)
        r, w = await self._cm.__aenter__()
        self._session = ClientSession(r, w)
        await self._session.__aenter__()
        await self._session.initialize()

    def _run(self, coro, timeout=120):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    def _refresh(self) -> None:
        res = self._run(self._session.list_tools())
        self._tools = {t.name: {"description": t.description or "", "schema": t.inputSchema} for t in res.tools}

    # ------------------------------------------------------------------ discovery
    def tool_names(self) -> list[str]:
        return sorted(self._tools)

    def model_spec(self, names: list[str]) -> list[dict]:
        """Bedrock Converse toolSpec entries for the given tools, with injected params removed."""
        specs = []
        for n in names:
            if n not in self._tools:
                continue
            schema = json.loads(json.dumps(self._tools[n]["schema"]))
            props = schema.get("properties", {})
            for k in INJECTED + ("thread_id", "approval_request_id"):
                props.pop(k, None)
            schema["properties"] = props
            schema["required"] = [r for r in schema.get("required", []) if r in props]
            schema.pop("title", None)
            specs.append({"toolSpec": {"name": n, "description": self._tools[n]["description"],
                                       "inputSchema": {"json": schema}}})
        return specs

    # ------------------------------------------------------------------ invocation
    def call(self, name: str, args: dict[str, Any], *, caller_id: str, request_id: str) -> dict:
        if name not in self._tools:
            return {"ok": False, "error": {"code": "unknown_tool", "message": name}, "sources": []}
        payload = {k: v for k, v in args.items() if k not in INJECTED}
        payload["caller_id"] = caller_id  # injected, overrides anything the model sent
        if "request_id" in self._tools[name]["schema"].get("properties", {}):
            payload["request_id"] = request_id
        res = self._run(self._session.call_tool(name, payload))
        text = "".join(getattr(c, "text", "") for c in res.content)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"ok": False, "error": {"code": "bad_tool_output", "message": text[:500]}, "sources": []}

    def close(self) -> None:
        try:
            self._run(self._session.__aexit__(None, None, None), timeout=10)
            self._run(self._cm.__aexit__(None, None, None), timeout=10)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)

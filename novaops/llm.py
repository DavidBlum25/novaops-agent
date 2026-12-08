"""Every model call goes through `converse()` — one small function, so a provider swap touches one place.

Default provider: Amazon Bedrock Converse API (Nova 2 Lite). Tests install a scripted fake with `set_llm`.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import config, tracing


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict


@dataclass
class LLMResult:
    text: str = ""
    tool_uses: list[ToolUse] = field(default_factory=list)
    stop_reason: str = ""
    usage: dict = field(default_factory=dict)
    content: list[dict] = field(default_factory=list)  # raw assistant content blocks (to replay in history)


class LLM(Protocol):
    def converse(self, *, system: str, messages: list[dict], tools: list[dict] | None,
                 tool_choice: dict | None, max_tokens: int) -> LLMResult: ...


def _parse_json_loose(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class BedrockLLM:
    def __init__(self, model_id: str | None = None, region: str | None = None):
        self.model_id = model_id or config.MODEL_ID
        self.region = region or config.AWS_REGION
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config
            self._client = boto3.client("bedrock-runtime", region_name=self.region,
                                        config=Config(read_timeout=120, retries={"max_attempts": 2}))
        return self._client

    def converse(self, *, system, messages, tools=None, tool_choice=None, max_tokens=1800) -> LLMResult:
        req: dict[str, Any] = {
            "modelId": self.model_id,
            "system": [{"text": system}],
            "messages": messages,
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0},
        }
        if tools:
            req["toolConfig"] = {"tools": tools}
            if tool_choice:
                req["toolConfig"]["toolChoice"] = tool_choice
        resp = self._call(req)
        blocks = resp["output"]["message"]["content"]
        out = LLMResult(stop_reason=resp.get("stopReason", ""), usage=resp.get("usage", {}), content=blocks)
        for b in blocks:
            if "text" in b:
                out.text += b["text"]
            if "toolUse" in b:
                tu = b["toolUse"]
                out.tool_uses.append(ToolUse(tu["toolUseId"], tu["name"], tu.get("input") or {}))
        # forced-tool fallback: model answered in text with JSON instead of a tool call
        if tool_choice and "tool" in tool_choice and not out.tool_uses:
            parsed = _parse_json_loose(out.text)
            if parsed is not None:
                out.tool_uses.append(ToolUse("fallback-json", tool_choice["tool"]["name"], parsed))
        return out

    def _call(self, req: dict) -> dict:
        delay = 1.5
        for attempt in range(4):
            try:
                return self.client.converse(**req)
            except Exception as e:  # noqa: BLE001
                name = type(e).__name__
                msg = str(e)
                transient = name in ("ThrottlingException", "ModelTimeoutException", "ServiceUnavailableException",
                                     "InternalServerException") or "Throttl" in msg
                forced_unsupported = "toolChoice" in msg and "tool" in req.get("toolConfig", {}).get("toolChoice", {})
                if forced_unsupported:
                    req["toolConfig"]["toolChoice"] = {"any": {}}
                    continue
                if not transient or attempt == 3:
                    raise
                time.sleep(delay)
                delay *= 2
        raise RuntimeError("unreachable")


_llm: LLM | None = None


def set_llm(llm: LLM | None) -> None:
    global _llm
    _llm = llm


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        _llm = BedrockLLM()
    return _llm


def converse(*, name: str, system: str, messages: list[dict], tools: list[dict] | None = None,
             tool_choice: dict | None = None, max_tokens: int = 1800) -> LLMResult:
    """The single model-call entry point. `name` labels the Langfuse generation."""
    with tracing.generation(name, model=getattr(get_llm(), "model_id", "fake"), input={"system": system[:4000], "messages": messages[-6:]}) as g:
        res = get_llm().converse(system=system, messages=messages, tools=tools, tool_choice=tool_choice, max_tokens=max_tokens)
        g.update(output={"text": res.text, "tool_uses": [{"name": t.name, "input": t.input} for t in res.tool_uses]},
                 usage={"input": res.usage.get("inputTokens"), "output": res.usage.get("outputTokens")})
    return res

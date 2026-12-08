"""A scripted stand-in for Bedrock so the WHOLE graph (real MCP server, real gate, real SQLite) runs offline.
It scripts what the model *proposes*; everything the system *does* is real code."""
from __future__ import annotations

import re
from collections import deque

from novaops.llm import LLMResult, ToolUse


class ScriptedLLM:
    model_id = "scripted-fake"

    def __init__(self):
        self.plans: deque[dict] = deque()
        self.gather_rounds: deque[list[list[tuple[str, dict]]]] = deque()  # per turn: list of rounds of (tool, args)
        self.answers: deque[dict] = deque()
        self._current_rounds: list[list[tuple[str, dict]]] = []
        self.calls: list[dict] = []

    def turn(self, plan: dict, rounds: list[list[tuple[str, dict]]] | None = None, answer: dict | None = None):
        self.plans.append(plan)
        self.gather_rounds.append(rounds or [])
        self.answers.append(answer or {})
        return self

    def converse(self, *, system, messages, tools=None, tool_choice=None, max_tokens=1800) -> LLMResult:
        forced = tool_choice["tool"]["name"] if tool_choice and "tool" in tool_choice else None
        self.calls.append({"forced": forced, "tools": [t["toolSpec"]["name"] for t in (tools or [])]})
        if forced == "classify_message":
            plan = self.plans.popleft()
            self._current_rounds = list(self.gather_rounds.popleft())
            self._ans = self.answers.popleft()
            return LLMResult(tool_uses=[ToolUse("c1", "classify_message", plan)])
        if forced == "submit_answer":
            prompt = messages[0]["content"][0]["text"]
            ids = re.findall(r"(db:[A-Za-z_]+/[A-Za-z0-9_]+|documents/[A-Za-z_/\-]+\.md)", prompt)
            cite = f" [{ids[0]}]" if ids else ""
            payload = {"answer": self._ans.get("text", "Here is what I found.") + cite, "status": self._ans.get("status", "completed")}
            payload.update({k: v for k, v in self._ans.items() if k not in ("text", "status")})
            return LLMResult(tool_uses=[ToolUse("a1", "submit_answer", payload)])
        # gather round
        if self._current_rounds:
            step = self._current_rounds.pop(0)
            uses = [ToolUse(f"g{i}", n, a) for i, (n, a) in enumerate(step)]
            return LLMResult(tool_uses=uses, content=[{"toolUse": {"toolUseId": u.id, "name": u.name, "input": u.input}} for u in uses])
        return LLMResult(text="done")

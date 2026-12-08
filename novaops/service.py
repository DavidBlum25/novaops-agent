"""Public entry points. The core functions are callable directly (tests, evals, a CLI) —
there is never a second path into the workflow.

    run_turn(workflow="maya"|"webex", caller_id="E004", thread_id="...", message="...")
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field

from . import config, db, tracing
from .access_workflow import AccessWorkflow
from .agent import Agent
from .mcp_client import McpToolClient
from .retrieval import resolve_caller


@dataclass
class TurnResult:
    answer: str
    status: str
    intent: str
    workflow: str
    caller_id: str
    caller_group: str
    thread_id: str
    request_id: str
    trace_id: str | None
    visible_tools: list[str]
    tool_sequence: list[str]
    sources: list[str]
    withheld_collections: list[str]
    actions_taken: list[str]
    handoff: dict | None
    structured: dict
    flags: dict
    latency_s: float
    item_id: str | None = None
    turn: int | None = None
    tools_detail: list[dict] = field(default_factory=list)

    def asdict(self) -> dict:
        return asdict(self)


class Runtime:
    _inst: "Runtime | None" = None
    _lock = threading.Lock()

    def __init__(self):
        self.tools = McpToolClient()
        self.access = AccessWorkflow(self.tools)
        self.agent = Agent(self.tools, self.access)

    @classmethod
    def get(cls) -> "Runtime":
        with cls._lock:
            if cls._inst is None:
                cls._inst = cls()
            return cls._inst

    def close(self) -> None:
        """Release every file handle (Windows cannot delete a SQLite file that is still open)."""
        for saver in (self.agent.saver, self.access.saver):
            try:
                saver.conn.close()
            except Exception:  # noqa: BLE001
                pass
        self.tools.close()

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            if cls._inst is not None:
                cls._inst.close()
            cls._inst = None


def run_turn(*, workflow: str, caller_id: str, thread_id: str, message: str, item_id: str | None = None,
             turn: int | None = None, record: bool = True) -> TurnResult:
    if workflow not in ("maya", "webex"):
        raise ValueError("workflow must be 'maya' or 'webex'")
    conn = db.connect()
    try:
        caller = resolve_caller(conn, caller_id)
    finally:
        conn.close()
    if caller is None:  # fail closed: identity is an application input
        raise PermissionError(f"unknown caller {caller_id}")
    rt = Runtime.get()
    request_id = f"req-{uuid.uuid4().hex[:12]}"
    name = f"{workflow}:{item_id or thread_id}" + (f":t{turn}" if turn is not None else "")
    t0 = time.time()
    with tracing.trace(name, caller_id=caller_id, caller_group=caller.group, workflow=workflow, thread_id=thread_id,
                       request_id=request_id, input=message,
                       metadata={"item_id": item_id, "turn": turn, "caller_is_manager": caller.is_manager},
                       tags=[t for t in (item_id,) if t]) as th:
        final = rt.agent.graph.invoke(
            {"workflow": workflow, "caller_id": caller_id, "thread_id": thread_id, "message": message,
             "request_id": request_id},
            {"configurable": {"thread_id": thread_id}})
        tool_seq = [c["tool"] for c in final.get("tool_calls", [])]
        ad = final.get("access_decision")
        if ad:
            tool_seq += [f"access_workflow:{t}" for t in ad.get("tool_sequence", [])]
        res = TurnResult(
            answer=final["answer"], status=final["status"], intent=final["intent"], workflow=workflow,
            caller_id=caller_id, caller_group=caller.group, thread_id=thread_id, request_id=request_id,
            trace_id=getattr(th, "trace_id", None), visible_tools=final.get("visible_tools", []),
            tool_sequence=tool_seq, sources=final.get("sources", []), withheld_collections=final.get("withheld", []),
            actions_taken=final.get("actions_taken", []), handoff=final.get("handoff"),
            structured=final.get("structured", {}), flags=final.get("flags", {}),
            latency_s=round(time.time() - t0, 2), item_id=item_id, turn=turn,
            tools_detail=[{"tool": c["tool"], "args": c["args"], "ok": c["ok"]} for c in final.get("tool_calls", [])],
        )
        th.update(output=res.answer, metadata={
            "intent": res.intent, "visible_tools": res.visible_tools, "tool_sequence": res.tool_sequence,
            "status": res.status, "terminal_state": res.status, "withheld_collections": res.withheld_collections,
            "actions_taken": res.actions_taken, "handoff": res.handoff, "flags": res.flags,
            "sources": res.sources[:20], "latency_s": res.latency_s})
    if record:
        with open(config.RUNS_DIR / "turns.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(res.asdict(), default=str) + "\n")
    return res


def resume_access(*, employee_id: str, system: str) -> dict:
    """Continue a paused access workflow after a human recorded the approval (works in a fresh process)."""
    return Runtime.get().access.resume(employee_id=employee_id, system=system)


def reset_world() -> None:
    """Reseed the business database AND drop workflow checkpoints (used between independent eval cases).
    Within a multi-turn session, never call this: state must persist."""
    Runtime.reset()
    db.reseed()
    for suffix in ("", "-wal", "-shm"):
        config.CHECKPOINT_PATH.parent.joinpath(config.CHECKPOINT_PATH.name + suffix).unlink(missing_ok=True)

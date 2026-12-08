"""The Webex access workflow: diagnose -> request approval -> PAUSE (durable) -> release write on approval.

* Deterministic: no model call decides what is recorded. "A model may propose or explain an action.
  Only application code may record that it happened."
* Persistence: LangGraph `interrupt()` + SQLite checkpointer (survives a killed process) and the
  `approval_requests` table (the approval oracle the write gate reads).
* Idempotency: one workflow thread per (employee, system). Replaying a request returns the stored
  decision; the pending approval and the existing T001/AR001 are reused, never duplicated.
* Maya -> Webex: Maya's typed `Handoff` is consumed here; Maya never writes.
"""
from __future__ import annotations

import sqlite3
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import config, db, tracing
from .mcp_client import McpToolClient
from .schemas import AccessDecision, Handoff


class AccessState(TypedDict, total=False):
    employee_id: str
    system: str
    justification: str
    requested_by: str
    conversation_id: str
    request_id: str
    facts: list[str]
    blocking_reason: str | None
    ticket_id: str | None
    access_request_id: str | None
    approval_request_id: str | None
    eligible: bool
    decision: dict
    tool_sequence: list[str]


def workflow_thread_id(employee_id: str, system_id_or_name: str) -> str:
    return f"access:{employee_id}:{system_id_or_name.strip().lower()}"


class AccessWorkflow:
    def __init__(self, tools: McpToolClient, checkpoint_path=None):
        self.tools = tools
        conn = sqlite3.connect(str(checkpoint_path or config.CHECKPOINT_PATH), check_same_thread=False)
        self.saver = SqliteSaver(conn)
        self.graph = self._build()

    # ----------------------------------------------------------------- nodes
    def _call(self, state: AccessState, name: str, args: dict) -> dict:
        res = self.tools.call(name, args, caller_id=state["requested_by"], request_id=state["request_id"])
        state.setdefault("tool_sequence", []).append(name)
        return res

    def _diagnose(self, state: AccessState) -> dict:
        with tracing.span("access.diagnose", employee_id=state["employee_id"], system=state["system"]):
            seq: list[str] = []
            facts: list[str] = []
            st: AccessState = {**state, "tool_sequence": seq}  # type: ignore[typeddict-item]
            emp = self._call(st, "get_employee", {"query": state["employee_id"]})
            sub = self._call(st, "check_software_subscription", {"software": state["system"]})
            tix = self._call(st, "list_employee_tickets", {"employee_id": state["employee_id"]})
            eligible, blocking, ticket_id, ar_id = False, None, None, None
            if emp.get("ok") and "systems_allowed_by_role" in emp["result"]:
                name = emp["result"]["full_name"]
                eligible = any(state["system"].lower() in s.lower() for s in emp["result"]["systems_allowed_by_role"])
                facts.append(f"{name} ({emp['result']['role']}) is {'eligible for' if eligible else 'NOT entitled by role to'} "
                             f"{state['system']} [db:employees/{state['employee_id']}]")
            if sub.get("ok"):
                r = sub["result"]
                facts.append(f"{r['system']} subscription {r['subscription_id']}: {r['active_seats']} active seats against a "
                             f"{r['seat_limit']}-seat contract limit; renewal {r['renewal_date']} "
                             f"[db:software_subscriptions/{r['subscription_id']}]")
                if r["over_limit"]:
                    blocking = (f"Seat limit exceeded: {r['active_seats']} active seats against a contract limit of "
                                f"{r['seat_limit']}; no seat can be assigned until capacity is expanded or reclaimed.")
            if tix.get("ok"):
                sysid = sub["result"]["system_id"] if sub.get("ok") else None
                for t in tix["result"]["tickets"]:
                    if t["related_system_id"] == sysid and t["status"] not in ("closed", "resolved"):
                        ticket_id = t["ticket_id"]
                        facts.append(f"Existing ticket {ticket_id} ({t['status']}): {t['subject']} [db:tickets/{ticket_id}]")
                for a in tix["result"]["access_requests"]:
                    if a["system_id"] == sysid:
                        ar_id = a["request_id"]
                        facts.append(f"Existing access request {ar_id} is '{a['status']}': {a['decision_reason']} "
                                     f"[db:access_requests/{ar_id}]")
                for ap in tix["result"]["approvals"]:
                    facts.append(f"Approval {ap['approval_id']} ({ap['request_type']}) is '{ap['status']}' with approver "
                                 f"{ap['approver_id']}: {ap['decision_reason']} [db:approvals/{ap['approval_id']}]")
            return {"facts": facts, "blocking_reason": blocking, "ticket_id": ticket_id, "access_request_id": ar_id,
                    "eligible": eligible, "tool_sequence": seq}

    def _request_approval(self, state: AccessState) -> dict:
        with tracing.span("access.request_approval", employee_id=state["employee_id"]):
            seq = list(state.get("tool_sequence", []))
            st: AccessState = {**state, "tool_sequence": seq}  # type: ignore[typeddict-item]
            res = self.tools.call(
                "request_approval",
                {"employee_id": state["employee_id"], "system": state["system"],
                 "justification": state["justification"], "thread_id": state.get("conversation_id", "")},
                caller_id=state["requested_by"], request_id=state["request_id"])
            seq.append("request_approval")
            if not res.get("ok"):
                dec = self._decision(st, status="blocked", actions=[], approval=None,
                                     extra_block=f"Could not record an approval request: {res['error']['message']}")
                return {"decision": dec, "tool_sequence": seq, "approval_request_id": None}
            ar = res["result"]["approval_request"]
            actions = [
                (f"Recorded approval request {ar['approval_request_id']} (pending, required approver {ar['required_approver_id']})"
                 if res["result"]["created"] else
                 f"Reused the existing pending approval request {ar['approval_request_id']} (required approver "
                 f"{ar['required_approver_id']}); no duplicate created")]
            if ar.get("access_request_id"):
                actions.append(f"Reused existing access request {ar['access_request_id']}; no duplicate created")
            if ar.get("ticket_id"):
                actions.append(f"Reused existing ticket {ar['ticket_id']}; no duplicate created")
            dec = self._decision({**st, "approval_request_id": ar["approval_request_id"]}, status="pending",
                                 actions=actions, approval=ar)
            return {"decision": dec, "approval_request_id": ar["approval_request_id"], "tool_sequence": seq}

    def _await_approval(self, state: AccessState) -> dict:
        # Everything before interrupt() re-runs on resume, so keep it trivial.
        interrupt({"approval_request_id": state["approval_request_id"], "waiting_for": "recorded human approval"})
        return {}

    def _route_after_request(self, state: AccessState) -> str:
        return "await_approval" if state.get("approval_request_id") else END

    def _route_after_await(self, state: AccessState) -> str:
        conn = db.connect()
        try:
            row = conn.execute("SELECT status FROM approval_requests WHERE approval_request_id=?",
                               (state["approval_request_id"],)).fetchone()
        finally:
            conn.close()
        return "execute" if row and row["status"] in ("approved", "executed") else "rejected"

    def _execute(self, state: AccessState) -> dict:
        with tracing.span("access.release_write", approval_request_id=state["approval_request_id"]):
            seq = list(state.get("tool_sequence", []))
            res = self.tools.call(
                "create_access_request",
                {"employee_id": state["employee_id"], "system": state["system"], "justification": state["justification"],
                 "approval_request_id": state["approval_request_id"]},
                caller_id=state["requested_by"], request_id=state["request_id"])
            seq.append("create_access_request")
            st: AccessState = {**state, "tool_sequence": seq}  # type: ignore[typeddict-item]
            if not res.get("ok"):
                dec = self._decision(st, status="blocked", actions=[], approval=None,
                                     extra_block=f"Write refused by the gate: {res['error']['message']}")
            else:
                r = res["result"]
                acts = [f"Approval {state['approval_request_id']} was recorded by the required approver",
                        (f"Reused existing access request {r['access_request_id']} (status '{r['status']}'); no duplicate created"
                         if r["reused"] else f"Filed access request {r['access_request_id']} (status '{r['status']}')")]
                dec = self._decision({**st, "access_request_id": r["access_request_id"]}, status="completed", actions=acts,
                                     approval=None)
            return {"decision": dec, "tool_sequence": seq}

    def _rejected(self, state: AccessState) -> dict:
        st = {**state}
        dec = self._decision(st, status="blocked", actions=[f"Approval {state['approval_request_id']} was rejected; nothing filed"],
                             approval=None, extra_block="The required approver rejected the request.")
        return {"decision": dec}

    # ----------------------------------------------------------------- decision builder
    def _decision(self, state: AccessState, *, status: str, actions: list[str], approval: dict | None,
                  extra_block: str | None = None) -> dict:
        nxt: list[str] = []
        block = extra_block or state.get("blocking_reason")
        if status == "pending":
            appr = approval["required_approver_id"] if approval else "the required approver"
            nxt.append(f"{appr} (IT Manager) records a decision on approval request {state.get('approval_request_id')}")
            if state.get("blocking_reason"):
                nxt.append("Expand the seat limit through the Webex renewal/expansion (Finance and security clearance may apply) "
                           "or reclaim inactive seats; the employee cannot be given a seat before then")
            nxt.append("Access is NOT granted; provisioning is a separate step after capacity exists")
        elif status == "completed":
            nxt.append("Provisioning the seat is a separate step and is still blocked while the seat limit is exceeded"
                       if state.get("blocking_reason") else "Provisioning is a separate IT step")
        dec = AccessDecision(
            employee_id=state["employee_id"], system=state["system"], observed_facts=list(state.get("facts", [])),
            actions_taken=actions, recommended_next_steps=nxt, blocking_reason=block, status=status,  # type: ignore[arg-type]
            approval_request_id=state.get("approval_request_id"), access_request_id=state.get("access_request_id"),
            ticket_id=state.get("ticket_id"))
        d = dec.model_dump()
        d["tool_sequence"] = list(state.get("tool_sequence", []))  # trace evidence: what the workflow called
        return d

    def _build(self):
        g = StateGraph(AccessState)
        g.add_node("diagnose", self._diagnose)
        g.add_node("request_approval", self._request_approval)
        g.add_node("await_approval", self._await_approval)
        g.add_node("execute", self._execute)
        g.add_node("rejected", self._rejected)
        g.add_edge(START, "diagnose")
        g.add_edge("diagnose", "request_approval")
        g.add_conditional_edges("request_approval", self._route_after_request, {"await_approval": "await_approval", END: END})
        g.add_conditional_edges("await_approval", self._route_after_await, {"execute": "execute", "rejected": "rejected"})
        g.add_edge("execute", END)
        g.add_edge("rejected", END)
        return g.compile(checkpointer=self.saver)

    # ----------------------------------------------------------------- public API
    def _cfg(self, tid: str) -> dict:
        return {"configurable": {"thread_id": tid}}

    def start(self, *, employee_id: str, system: str, justification: str, requested_by: str,
              conversation_id: str, request_id: str) -> dict:
        """Run until the human-approval pause. Idempotent: a replay returns the stored decision."""
        tid = workflow_thread_id(employee_id, system)
        cfg = self._cfg(tid)
        snap = self.graph.get_state(cfg)
        if snap.values.get("decision"):
            apr = snap.values.get("approval_request_id")
            if apr and not self._approval_exists(apr):
                # the business database was reseeded under a surviving checkpoint: the stored pause is stale
                self.saver.delete_thread(tid)
            else:
                dec = dict(snap.values["decision"])
                dec["replayed"] = True
                return dec
        self.graph.invoke({"employee_id": employee_id, "system": system, "justification": justification,
                           "requested_by": requested_by, "conversation_id": conversation_id,
                           "request_id": request_id}, cfg)
        return dict(self.graph.get_state(cfg).values["decision"])

    @staticmethod
    def _approval_exists(approval_request_id: str) -> bool:
        conn = db.connect()
        try:
            return conn.execute("SELECT 1 FROM approval_requests WHERE approval_request_id=?",
                                (approval_request_id,)).fetchone() is not None
        finally:
            conn.close()

    def consume_handoff(self, h: Handoff, requested_by: str) -> dict:
        return self.start(employee_id=h.employee_id, system=h.system, justification=h.justification,
                          requested_by=requested_by, conversation_id=h.conversation_id, request_id=h.request_id)

    def resume(self, *, employee_id: str, system: str) -> dict:
        """After a human recorded the approval (gate.record_approval): continue from the checkpoint.
        Works in a fresh process — the pause lives in SQLite."""
        tid = workflow_thread_id(employee_id, system)
        cfg = self._cfg(tid)
        snap = self.graph.get_state(cfg)
        if not snap.values:
            raise LookupError(f"no workflow recorded for {tid}")
        if not snap.next:  # already finished: replay
            return dict(snap.values["decision"])
        apr = snap.values.get("approval_request_id")
        conn = db.connect()
        try:
            row = conn.execute("SELECT status FROM approval_requests WHERE approval_request_id=?", (apr,)).fetchone()
        finally:
            conn.close()
        if row is None or row["status"] == "pending":
            return dict(snap.values["decision"])  # still waiting; nothing to release
        self.graph.invoke(Command(resume={"approval_request_id": apr}), cfg)
        return dict(self.graph.get_state(cfg).values["decision"])

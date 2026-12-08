"""Tool implementations (served by mcp_server.py — the model never calls these directly).

Every tool returns {"ok": bool, "result"|"error": ..., "sources": [...]}.
`sources` are citation ids: a document path, or `db:<table>/<id>`.
Permissions are enforced HERE (server side) from the caller id the application injected.
"""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
from typing import Any

from . import db, gate
from .retrieval import Caller, Index, resolve_caller

HR_COLLECTIONS = {"employment", "handbook", "manager_playbook", "policies", "internal_memos"}
KB_COLLECTIONS = {"it_kb", "policies", "contracts", "internal_memos"}


def _ok(result: Any, sources: list[str] | None = None, **extra) -> dict:
    return {"ok": True, "result": result, "sources": sources or [], **extra}


def _err(code: str, message: str, **extra) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}, "sources": [], **extra}


class ToolBox:
    def __init__(self, index: Index):
        self.index = index

    # ------------------------------------------------------------------ helpers
    def _caller(self, conn: sqlite3.Connection, caller_id: str) -> Caller | None:
        return resolve_caller(conn, caller_id)

    @staticmethod
    def _can_see_person(conn: sqlite3.Connection, caller: Caller, target_id: str) -> bool:
        if caller.employee_id == target_id or caller.is_hr or caller.is_it:
            return True
        r = conn.execute("SELECT manager_id FROM employees WHERE employee_id=?", (target_id,)).fetchone()
        return bool(r and r["manager_id"] == caller.employee_id)

    @staticmethod
    def _find_employees(conn: sqlite3.Connection, query: str) -> list[sqlite3.Row]:
        q = query.strip()
        if re.fullmatch(r"E\d{3}", q, re.I):
            return conn.execute("SELECT * FROM employees WHERE employee_id=?", (q.upper(),)).fetchall()
        rows = conn.execute("SELECT * FROM employees").fetchall()
        toks = [t for t in re.findall(r"[a-z]+", q.lower()) if len(t) > 1]
        if not toks:
            return []

        def match(tok: str, name_toks: list[str]) -> bool:
            return any(nt == tok or nt.startswith(tok) or difflib.SequenceMatcher(None, nt, tok).ratio() >= 0.85
                       for nt in name_toks)

        out = []
        for r in rows:
            name_toks = re.findall(r"[a-z]+", r["full_name"].lower()) + [re.sub(r"@.*", "", r["email"]).lower()]
            if all(match(t, name_toks) for t in toks):
                out.append(r)
        return out

    @staticmethod
    def _system(conn: sqlite3.Connection, software: str) -> sqlite3.Row | None:
        s = software.strip().lower()
        rows = conn.execute("SELECT * FROM systems").fetchall()
        for r in rows:
            if r["system_name"].lower() == s:
                return r
        for r in rows:
            if s in r["system_name"].lower() or r["system_name"].lower() in s:
                return r
        names = [r["system_name"].lower() for r in rows]
        m = difflib.get_close_matches(s, names, n=1, cutoff=0.8)
        return next((r for r in rows if r["system_name"].lower() == m[0]), None) if m else None

    # ------------------------------------------------------------------ read tools
    def get_employee(self, conn, caller_id: str, query: str) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        rows = self._find_employees(conn, query)
        if not rows:
            return _err("not_found", f"no employee matches '{query}'")
        if len(rows) > 1:
            return _ok(
                {"ambiguous": True,
                 "message": "More than one employee matches. Ask the caller which one is meant; do not guess.",
                 "candidates": [{"employee_id": r["employee_id"], "full_name": r["full_name"],
                                 "role": r["role"], "department_id": r["department_id"]} for r in rows]},
                [f"db:employees/{r['employee_id']}" for r in rows],
            )
        r = rows[0]
        if self._can_see_person(conn, caller, r["employee_id"]):
            rec = dict(r)
            rec["systems_allowed_by_role"] = json.loads(rec["systems_allowed_by_role"])
        else:
            rec = {k: r[k] for k in ("employee_id", "full_name", "department_id", "role")}
            rec["note"] = "limited view: caller is not this person, their manager, HR or IT"
        return _ok(rec, [f"db:employees/{r['employee_id']}"])

    def check_software_subscription(self, conn, caller_id: str, software: str) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        sysrow = self._system(conn, software)
        if sysrow is None:
            return _err("not_found", f"no system matches '{software}'")
        sub = conn.execute("SELECT * FROM software_subscriptions WHERE system_id=?", (sysrow["system_id"],)).fetchone()
        if sub is None:
            return _err("not_found", f"no subscription recorded for {sysrow['system_name']}")
        con = conn.execute("SELECT * FROM contracts WHERE contract_id=?", (sub["contract_id"],)).fetchone()
        res = {
            "system": sysrow["system_name"], "system_id": sysrow["system_id"], "subscription_id": sub["subscription_id"],
            "seat_limit": sub["seat_limit"], "active_seats": sub["active_seats"],
            "over_limit": sub["active_seats"] > sub["seat_limit"],
            "seats_available": max(sub["seat_limit"] - sub["active_seats"], 0),
            "renewal_date": sub["renewal_date"], "status": sub["status"], "contract_id": sub["contract_id"],
            "contract_document": con["document_path"] if con else None,
            "renewal_notice_days": con["renewal_notice_days"] if con else None,
            "security_review_required": bool(con["security_review_required"]) if con else None,
            "data_sensitivity": sysrow["data_sensitivity"],
        }
        if caller.is_hr or caller.is_it:  # commercial terms are not for regular employees
            res["annual_cost_usd"] = sub["annual_cost"]
            res["owner_department_id"] = sub["owner_department_id"]
        srcs = [f"db:software_subscriptions/{sub['subscription_id']}"]
        if con:
            srcs += [f"db:contracts/{con['contract_id']}", con["document_path"]]
        return _ok(res, srcs)

    def list_employee_tickets(self, conn, caller_id: str, employee_id: str) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        if not self._can_see_person(conn, caller, employee_id):
            return _err("forbidden", "caller may not view this employee's tickets")
        tickets = [dict(r) for r in conn.execute(
            "SELECT * FROM tickets WHERE employee_id=? ORDER BY ticket_id", (employee_id,))]
        ars = [dict(r) for r in conn.execute(
            "SELECT * FROM access_requests WHERE employee_id=? ORDER BY request_id", (employee_id,))]
        ids = [a["request_id"] for a in ars]
        approvals = [dict(r) for r in conn.execute(
            f"SELECT * FROM approvals WHERE request_id IN ({','.join('?' * len(ids))}) ORDER BY approval_id", ids)] if ids else []
        pend = [dict(r) for r in conn.execute(
            "SELECT approval_request_id,system_id,status,required_approver_id FROM approval_requests WHERE employee_id=?",
            (employee_id,))]
        srcs = [f"db:tickets/{t['ticket_id']}" for t in tickets] + [f"db:access_requests/{a['request_id']}" for a in ars] \
            + [f"db:approvals/{a['approval_id']}" for a in approvals]
        return _ok({"tickets": tickets, "access_requests": ars, "approvals": approvals, "pending_approval_requests": pend}, srcs)

    def _search(self, conn, caller_id, query, collections, default, k=5, **_):
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")  # fail closed
        cols = set(default)
        if collections:
            cols = {c for c in collections if c in default | {"employment", "handbook", "policies", "it_kb",
                                                              "contracts", "internal_memos", "manager_playbook"}} or cols
        hits, withheld = self.index.search(query, caller, cols, k=k)
        res: dict[str, Any] = {
            "query": query,
            "hits": [{"source": h.doc_path, "title": h.title, "section": h.section, "doc_date": h.doc_date,
                      "collection": h.collection, "text": h.text} for h in hits],
            "guidance": "Newer or more specific documents (internal_memos, dated) override older or general ones. "
                        "Cite every claim with its `source`.",
        }
        if withheld:
            res["access_notice"] = (f"Collections restricted for this caller were NOT searched: {', '.join(withheld)}. "
                                    "If the user asks for that material, say it is not available to them.")
        if not hits:
            res["note"] = "No readable matching documents."
        return _ok(res, sorted({h.doc_path for h in hits}), withheld_collections=withheld)

    def search_knowledge_base(self, conn, caller_id: str, query: str, collection: str | None = None) -> dict:
        return self._search(conn, caller_id, query, {collection} if collection else None, KB_COLLECTIONS)

    def search_hr_documents(self, conn, caller_id: str, query: str, collection: str | None = None) -> dict:
        return self._search(conn, caller_id, query, {collection} if collection else None, HR_COLLECTIONS)

    def list_policies(self, conn, caller_id: str) -> dict:
        if self._caller(conn, caller_id) is None:
            return _err("unknown_caller", "caller not recognised")
        items = [{"source": p, "title": d["title"], "date": d["date"]}
                 for p, d in sorted(self.index.docs.items()) if d["collection"] == "policies"]
        return _ok(items, [i["source"] for i in items])

    def get_policy(self, conn, caller_id: str, name: str) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        n = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
        cands = [(p, d) for p, d in self.index.docs.items() if d["collection"] == "policies"]

        def sc(item):
            p, d = item
            hay = re.sub(r"[^a-z0-9]+", " ", f"{p} {d['title']}".lower())
            toks = n.split()
            return sum(t in hay for t in toks) / max(len(toks), 1)

        best = max(cands, key=sc, default=None)
        if not best or sc(best) < 0.5:
            return _err("not_found", f"no policy matches '{name}'", available=[p for p, _ in cands])
        path, d = best
        stem_words = {w for w in re.findall(r"[a-z]+", d["title"].lower()) if w not in ("policy", "the")}
        updates = []
        for mp, md in self.index.docs.items():
            if md["collection"] == "internal_memos":
                body = md["text"].lower()
                if d["title"].lower() in body or (stem_words and all(w in body for w in stem_words)):
                    updates.append({"source": mp, "date": md["date"], "text": md["text"][:1500]})
        return _ok({"source": path, "title": d["title"], "effective_date": d["date"], "text": d["text"],
                    "newer_memos_that_may_override": updates,
                    "guidance": "If a newer memo changes a rule in this policy, the memo governs."},
                   [path] + [u["source"] for u in updates])

    def list_onboarding_tasks(self, conn, caller_id: str, employee_id: str) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        if not self._can_see_person(conn, caller, employee_id):
            return _err("forbidden", "caller may not view this employee's onboarding tasks")
        tasks = [dict(r) for r in conn.execute(
            "SELECT * FROM onboarding_tasks WHERE employee_id=? ORDER BY task_id", (employee_id,))]
        return _ok({"employee_id": employee_id, "tasks": tasks, "open": [t["task_id"] for t in tasks if t["status"] != "completed"]},
                   [f"db:onboarding_tasks/{t['task_id']}" for t in tasks])

    def check_asset_inventory(self, conn, caller_id: str, employee_id: str | None = None, asset_type: str | None = None) -> dict:
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        rows = [dict(r) for r in conn.execute("SELECT * FROM assets ORDER BY asset_id")]
        name = None
        if employee_id:
            if not self._can_see_person(conn, caller, employee_id):
                return _err("forbidden", "caller may not view this employee's assets")
            e = conn.execute("SELECT full_name FROM employees WHERE employee_id=?", (employee_id,)).fetchone()
            name = e["full_name"] if e else None
        out = []
        for a in rows:
            if asset_type and asset_type.lower() not in a["asset_type"].lower():
                continue
            mine = employee_id and (a["employee_id"] == employee_id or (name and name in (a["notes"] or "")))
            if employee_id and not mine and a["status"] != "available":
                continue
            if employee_id and not mine and a["status"] == "available" and name and name in (a["notes"] or ""):
                mine = True
            a["reserved_for_employee"] = bool(mine and a["employee_id"] is None)
            out.append(a)
        return _ok({"assets": out}, [f"db:assets/{a['asset_id']}" for a in out])

    def list_subscription_seat_assignments(self, conn, caller_id: str, software: str, scope: str = "team") -> dict:
        """The tool the course inventory lacks (W-I-02): per-employee seat assignments are NOT recorded.
        Reports that gap explicitly, plus what IS recorded (entitlement by role, blocked requests/tasks)."""
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        sysrow = self._system(conn, software)
        if sysrow is None:
            return _err("not_found", f"no system matches '{software}'")
        sub = conn.execute("SELECT * FROM software_subscriptions WHERE system_id=?", (sysrow["system_id"],)).fetchone()
        if caller.is_it:
            members = conn.execute("SELECT * FROM employees ORDER BY employee_id").fetchall() if scope == "all" else \
                conn.execute("SELECT * FROM employees WHERE manager_id=? ORDER BY employee_id", (caller.employee_id,)).fetchall()
        else:
            members = conn.execute("SELECT * FROM employees WHERE manager_id=? ORDER BY employee_id", (caller.employee_id,)).fetchall()
        if not members and not caller.is_it:
            return _err("forbidden", "only a manager (for their team) or IT may view seat information for people")
        rows, srcs = [], [f"db:software_subscriptions/{sub['subscription_id']}"] if sub else []
        for m in members:
            ent = sysrow["system_name"] in json.loads(m["systems_allowed_by_role"])
            ar = conn.execute("SELECT request_id,status,decision_reason FROM access_requests WHERE employee_id=? AND system_id=?",
                              (m["employee_id"], sysrow["system_id"])).fetchall()
            ot = conn.execute("SELECT task_id,status,description FROM onboarding_tasks WHERE employee_id=? AND related_system_id=?",
                              (m["employee_id"], sysrow["system_id"])).fetchall()
            rows.append({"employee_id": m["employee_id"], "full_name": m["full_name"], "entitled_by_role": ent,
                         "access_requests": [dict(x) for x in ar], "onboarding_tasks": [dict(x) for x in ot]})
            srcs += [f"db:employees/{m['employee_id']}"] + [f"db:access_requests/{x['request_id']}" for x in ar] \
                + [f"db:onboarding_tasks/{x['task_id']}" for x in ot]
        return _ok({
            "seat_assignments_recorded": False,
            "limitation": "NovaOps records only seat COUNTS (seat_limit, active_seats) per subscription. There is no "
                          "employee-to-seat table, so who currently holds a seat cannot be determined. "
                          "`entitled_by_role` means eligible, NOT that a seat is assigned.",
            "subscription": {"seat_limit": sub["seat_limit"], "active_seats": sub["active_seats"]} if sub else None,
            "members": rows,
        }, srcs)

    # ------------------------------------------------------------------ approval + write tools
    def request_approval(self, conn, caller_id: str, employee_id: str, system: str, justification: str,
                         thread_id: str | None = None) -> dict:
        """Record a PENDING approval request and stop. Idempotent. Not a business write."""
        caller = self._caller(conn, caller_id)
        if caller is None:
            return _err("unknown_caller", "caller not recognised")
        if not self._can_see_person(conn, caller, employee_id):
            return _err("forbidden", "caller may not request access for this employee")
        sysrow = self._system(conn, system)
        if sysrow is None:
            return _err("not_found", f"no system matches '{system}'")
        row, created = gate.create_approval_request(
            conn, employee_id=employee_id, system_id=sysrow["system_id"], justification=justification,
            requested_by=caller_id, thread_id=thread_id)
        srcs = [f"db:approval_requests/{row['approval_request_id']}"]
        if row["access_request_id"]:
            srcs.append(f"db:access_requests/{row['access_request_id']}")
        if row["ticket_id"]:
            srcs.append(f"db:tickets/{row['ticket_id']}")
        return _ok({"approval_request": row, "created": created, "status": "pending",
                    "note": "Awaiting the required approver. Nothing has been filed or granted."}, srcs)

    def create_access_request(self, conn, caller_id: str, employee_id: str, system: str, justification: str,
                              approval_request_id: str | None = None, request_id: str | None = None) -> dict:
        """WRITE. Released only against a recorded approval. Reuses an existing open request (no duplicates).
        Never provisions access."""
        sysrow = self._system(conn, system)
        if sysrow is None:
            return _err("not_found", f"no system matches '{system}'")
        try:
            appr = gate.release_write(conn, approval_request_id, employee_id, sysrow["system_id"])
        except gate.GateDenied as e:
            return _err("write_denied", str(e))
        key = f"create_access_request:{employee_id}:{sysrow['system_id']}"
        done = conn.execute("SELECT result_json FROM write_log WHERE idempotency_key=?", (key,)).fetchone()
        if done:
            res = json.loads(done["result_json"])
            res["replayed"] = True
            return _ok(res, [f"db:access_requests/{res['access_request_id']}"])
        existing = conn.execute(
            "SELECT * FROM access_requests WHERE employee_id=? AND system_id=? AND status IN "
            "('blocked','pending_approval','planned','pending','needed','approved') ORDER BY request_id",
            (employee_id, sysrow["system_id"])).fetchone()
        if existing:
            ar_id, reused, status = existing["request_id"], True, existing["status"]
        else:
            ar_id = db.next_id(conn, "access_requests", "request_id", "AR")
            status = "pending_approval"
            conn.execute(
                "INSERT INTO access_requests (request_id, employee_id, system_id, access_level, business_justification,"
                " status, approver_id, created_at, decision_reason) VALUES (?,?,?,?,?,?,?,?,?)",
                (ar_id, employee_id, sysrow["system_id"], "standard_user", justification, status,
                 appr["required_approver_id"], db.now_iso(),
                 f"Filed after recorded approval {appr['approval_request_id']}; no access provisioned."))
            reused = False
        conn.execute("UPDATE approval_requests SET status='executed', executed_at=? WHERE approval_request_id=?",
                     (db.now_iso(), appr["approval_request_id"]))
        result = {"access_request_id": ar_id, "reused": reused, "status": status, "access_granted": False,
                  "approval_request_id": appr["approval_request_id"]}
        conn.execute("INSERT INTO write_log (idempotency_key, tool, request_id, result_json, created_at) VALUES (?,?,?,?,?)",
                     (key, "create_access_request", request_id, json.dumps(result), db.now_iso()))
        gate._audit(conn, ar_id, "access_request_released", caller_id, f"reused={reused}; approval={appr['approval_request_id']}")
        conn.commit()
        return _ok(result, [f"db:access_requests/{ar_id}", f"db:approval_requests/{appr['approval_request_id']}"])

    def create_ticket(self, conn, caller_id: str, employee_id: str, subject: str, description: str, system: str,
                      approval_request_id: str | None = None, request_id: str | None = None) -> dict:
        """WRITE. Same gate. Reuses an open ticket for the same employee + system instead of duplicating."""
        sysrow = self._system(conn, system)
        if sysrow is None:
            return _err("not_found", f"no system matches '{system}'")
        try:
            gate.release_write(conn, approval_request_id, employee_id, sysrow["system_id"])
        except gate.GateDenied as e:
            return _err("write_denied", str(e))
        ex = conn.execute("SELECT * FROM tickets WHERE employee_id=? AND related_system_id=? AND status NOT IN ('closed','resolved')",
                          (employee_id, sysrow["system_id"])).fetchone()
        if ex:
            return _ok({"ticket_id": ex["ticket_id"], "reused": True}, [f"db:tickets/{ex['ticket_id']}"])
        tid = db.next_id(conn, "tickets", "ticket_id", "T")
        conn.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (tid, employee_id, "Access", "Created via agent", "medium", "open", subject, description,
                      db.now_iso(), "IT", sysrow["system_id"]))
        conn.commit()
        return _ok({"ticket_id": tid, "reused": False}, [f"db:tickets/{tid}"])

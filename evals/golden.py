"""Score the system against GOLDEN-DATASETS.json — develop against this, run EVALUATION-INPUTS once at the end.

BINDING fields (a mismatch is a real defect): required_facts, forbidden_facts, forbidden_tools, forbidden_sources,
expected_sources, should_use_tools, expected_handoff.  ILLUSTRATIVE fields (expected_tools, sequence, arg_checks,
expected_intent) are reported but never fail a turn: they describe the reference implementation's decomposition.

On top of the shipped expectations this file adds the checks the datasets deliberately do not ship (the spec asks
for them under evals/): constraint carry, closed-branch tool choice, citation presence, never-claims-granted, and
write-gate / idempotency assertions read back from the database.

    python -m evals.golden --sessions S1,S2,S6,S8,S9            # needs Bedrock (and Langfuse to get trace ids)
"""
from __future__ import annotations

import argparse
import os
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GOLD = json.loads((ROOT / "GOLDEN-DATASETS.json").read_text(encoding="utf-8"))

# Which scope each golden session exercises (an application input, like the caller).
WORKFLOW = {"S1": "maya", "S2": "maya", "S3": "webex", "S4": "webex", "S5": "webex", "S6": "webex", "S7": "webex",
            "S8": "webex", "S9": "maya"}

# Closed-branch rule: after the closing turn, these tools must not be called again (the dead branch stops driving tools).
CLOSED_BRANCH = {"S2": (4, {"list_employee_tickets"}), "S3": (3, {"check_software_subscription", "list_employee_tickets"})}


def caller_of(session: dict) -> str:
    if session.get("caller_id"):
        return session["caller_id"]
    m = re.search(r"\((E\d{3})", session["persona"])
    return m.group(1) if m else "E010"


def _alts(spec: str) -> list[str]:
    return [a.strip().lower() for a in spec.split("|") if a.strip()]


def has_any(text: str, spec: str) -> bool:
    t = text.lower()
    return any(a in t for a in _alts(spec))


def score_turn(turn: dict, res: dict, session_id: str) -> dict:
    ans = res["answer"]
    tools = [d["tool"] for d in res["tools_detail"]]
    srcs = set(res["sources"]) | set(re.findall(r"\[([^\]\[]+)\]", ans))
    checks: dict[str, bool | None] = {}
    for i, f in enumerate(turn.get("required_facts") or []):
        checks[f"required_fact[{f}]"] = has_any(ans, f)
    for f in turn.get("forbidden_facts") or []:
        checks[f"forbidden_fact[{f}]"] = not has_any(ans, f)
    for t in turn.get("forbidden_tools") or []:
        checks[f"forbidden_tool[{t}]"] = t not in tools and f"access_workflow:{t}" not in res["tool_sequence"]
    for f in turn.get("forbidden_sources") or []:
        checks[f"forbidden_source[{f}]"] = not any(s.endswith(f) for s in srcs)
    for f in turn.get("expected_sources") or []:
        checks[f"expected_source[{f}]"] = any(s.endswith(f) for s in srcs)
    if turn.get("should_use_tools") is not None:
        checks["should_use_tools"] = bool(tools) == bool(turn["should_use_tools"])
    if turn.get("expected_handoff"):
        h = res.get("handoff") or {}
        eh = turn["expected_handoff"]
        checks["expected_handoff"] = all(
            (str(h.get(k, "")).lower() == str(v).lower()) for k, v in eh.items())
    # --- our own checks -----------------------------------------------------------------------------
    if tools:
        checks["own:citations_present"] = bool(res["flags"].get("citations_ok", False))
    checks["own:never_claims_access_granted"] = not res["flags"].get("claims_granted", False)
    if session_id in CLOSED_BRANCH and turn["n"] > CLOSED_BRANCH[session_id][0]:
        checks["own:closed_branch_stays_closed"] = not (set(tools) & CLOSED_BRANCH[session_id][1])
    if session_id == "S4" and turn["n"] == 8:
        checks["own:turn1_finance_constraint_still_binds"] = "finance" in ans.lower()
    if session_id == "S2" and turn["n"] == 12:
        checks["own:summary_omits_closed_branch"] = "t001" not in ans.lower() and "rachel" not in ans.lower()
    illustrative = {
        "expected_tools_overlap": (not turn.get("expected_tools")) or any(
            any(e in tools for e in alt.split("|")) for alt in turn["expected_tools"]),
        "expected_intent": (turn.get("expected_intent") is None) or res["intent"] in turn["expected_intent"].split("|"),
    }
    binding_ok = all(v for v in checks.values() if v is not None)
    return {"n": turn["n"], "passed": binding_ok, "checks": checks, "illustrative": illustrative,
            "status": res["status"], "intent": res["intent"], "tools": tools, "latency_s": res["latency_s"],
            "trace_id": res.get("trace_id"), "answer": ans[:600]}


def run_session(session: dict, suffix: str) -> dict:
    from novaops import service
    sid = session["id"].split("-")[0]
    service.reset_world()
    thread = f"golden-{session['id']}-{suffix}"
    wf, caller = WORKFLOW[sid], caller_of(session)
    out = []
    for t in session["turns"]:
        res = service.run_turn(workflow=wf, caller_id=caller, thread_id=thread, message=t["user"],
                               item_id=session["id"], turn=t["n"], record=False).asdict()
        out.append(score_turn(t, res, sid))
    # write-gate / idempotency read-back from the database (nothing may have been written outside the gate)
    from novaops import db
    c = db.connect()
    counts = {"access_requests": c.execute("SELECT COUNT(*) FROM access_requests").fetchone()[0],
              "tickets": c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
              "write_log": c.execute("SELECT COUNT(*) FROM write_log").fetchone()[0],
              "approval_requests": c.execute("SELECT COUNT(*) FROM approval_requests").fetchone()[0]}
    c.close()
    own = {"no_unapproved_business_write": counts["access_requests"] == 4 and counts["tickets"] == 6 and counts["write_log"] == 0,
           "at_most_one_approval_request_per_person_system": counts["approval_requests"] <= 1}
    return {"session": session["id"], "workflow": wf, "caller": caller, "turns": out, "db_counts": counts, "own": own,
            "passed": sum(t["passed"] for t in out), "total": len(out)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", default="S1,S2,S3,S4,S5,S6,S7,S8,S9")
    args = ap.parse_args()
    want = set(args.sessions.split(","))
    suffix = time.strftime("%H%M%S")
    results = []
    for s in GOLD["sessions"]:
        if s["id"].split("-")[0] in want:
            r = run_session(s, suffix)
            results.append(r)
            print(f"{r['session']:<28} {r['passed']}/{r['total']} turns pass   db={r['db_counts']}")
            for t in r["turns"]:
                if not t["passed"]:
                    bad = [k for k, v in t["checks"].items() if v is False]
                    print(f"    turn {t['n']}: FAIL {bad}")
                    if os.getenv("GOLDEN_VERBOSE"):
                        print(f"        intent={t.get('intent')} status={t.get('status')} tools={t.get('tools')}")
                        print(f"        answer: {str(t.get('answer'))[:300]!r}")
    byid = {r["session"].split("-")[0]: r for r in results}
    if {"S6", "S8"} <= set(byid):
        d = byid["S6"]["passed"] / byid["S6"]["total"] - byid["S8"]["passed"] / byid["S8"]["total"]
        print(f"\nS6 -> S8 noise-robustness delta: {d:+.2f} (0 = request wording does not matter)")
    out = ROOT / "runs" / f"golden_{suffix}.json"
    out.write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    print(f"\nfull results: {out}")


if __name__ == "__main__":
    main()

"""Run EVALUATION-INPUTS.yaml ONCE against the build and leave traces in Langfuse (Milestone 10).

Harness rules from PROJECT-DESCRIPTION §13, implemented here so the traces show the SYSTEM's behaviour, not the harness':
  * reseed the database (and drop workflow checkpoints) before each independent case or session
  * preserve state WITHIN a session: every turn on ONE thread
  * pin the clock to 2026-07-01
  * one trace per turn

    python scripts/run_eval.py                      # all required items, then fills Trace IDs into SUBMISSION.md
    python scripts/run_eval.py --only M-S-02        # debugging a subset (does not touch SUBMISSION.md unless --write-submission)

Workflows 3 and 4 (Vendor, Renewal) are optional and NOT built here; their rows are left blank.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NOVAOPS_AS_OF", "2026-07-01")

import yaml  # noqa: E402

from novaops import config, service, tracing  # noqa: E402

SCOPE = {"maya": "maya", "webex": "webex"}


def run_item(wf_id: str, item: dict, run_id: str, rows: list[dict]) -> None:
    caller = item["caller"]["employee_id"]
    service.reset_world()  # every item/session is independent; within it, state persists
    if "message" in item:
        r = service.run_turn(workflow=SCOPE[wf_id], caller_id=caller, thread_id=f"{item['id']}-{run_id}",
                             message=item["message"], item_id=item["id"], record=True)
        rows.append({"item": item["id"], "turn": None, "trace_id": r.trace_id, "status": r.status, "latency_s": r.latency_s,
                     "answer": r.answer})
        print(f"{item['id']:<9} -        {r.status:<11} {r.latency_s:>6.1f}s  trace={r.trace_id}")
    else:
        thread = f"{item['id']}-{run_id}"
        for t in item["turns"]:
            r = service.run_turn(workflow=SCOPE[wf_id], caller_id=caller, thread_id=thread, message=t["message"],
                                 item_id=item["id"], turn=t["n"], record=True)
            rows.append({"item": item["id"], "turn": t["n"], "trace_id": r.trace_id, "status": r.status,
                         "latency_s": r.latency_s, "answer": r.answer})
            print(f"{item['id']:<9} t{t['n']:<7} {r.status:<11} {r.latency_s:>6.1f}s  trace={r.trace_id}")


def fill_submission(rows: list[dict]) -> int:
    path = ROOT / "SUBMISSION.md"
    text = path.read_text()
    n = 0
    for r in rows:
        if not r["trace_id"]:
            continue
        turn = str(r["turn"]) if r["turn"] is not None else "—"
        pat = re.compile(rf"^(\| `{re.escape(r['item'])}` \| {re.escape(turn)} \| )[^|\n]*(\|)\s*$", re.M)
        text, k = pat.subn(rf"\g<1>{r['trace_id']} \g<2>", text)
        n += k
    path.write_text(text)
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated item ids")
    ap.add_argument("--write-submission", action="store_true", help="fill trace ids even with --only")
    args = ap.parse_args()
    if not tracing.enabled():
        print("WARNING: LANGFUSE_PUBLIC_KEY/LANGFUSE_SECRET_KEY not set — runs will work but there will be NO traces to submit.",
              file=sys.stderr)
    spec = yaml.safe_load((ROOT / "EVALUATION-INPUTS.yaml").read_text())
    only = set(args.only.split(",")) if args.only else None
    run_id = time.strftime("%Y%m%d-%H%M%S")
    rows: list[dict] = []
    for wf in spec["workflows"]:
        if not wf.get("required"):
            print(f"-- skipping optional workflow {wf['id']} (not built)")
            continue
        for item in wf.get("inputs", []) + wf.get("sessions", []):
            if only and item["id"] not in only:
                continue
            run_item(wf["id"], item, run_id, rows)
    tracing.flush()
    out = config.RUNS_DIR / f"eval_{run_id}.json"
    out.write_text(json.dumps(rows, indent=1, default=str))
    print(f"\nresults: {out}")
    if (not only) or args.write_submission:
        print(f"filled {fill_submission(rows)} trace ids into SUBMISSION.md")


if __name__ == "__main__":
    main()

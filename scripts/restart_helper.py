"""Used by tests/test_restart.py and by hand to prove a pending approval survives a killed process.

    python scripts/restart_helper.py start   E010 Webex   # runs to the approval pause, then dies hard (os._exit)
    python scripts/restart_helper.py approve E010 Webex   # human records the approval (fresh process)
    python scripts/restart_helper.py resume  E010 Webex   # fresh process resumes from the SQLite checkpoint
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novaops import db, gate, service  # noqa: E402


def main(cmd: str, employee_id: str, system: str) -> None:
    if cmd == "start":
        rt = service.Runtime.get()
        dec = rt.access.start(employee_id=employee_id, system=system, justification="needs Webex for customer calls",
                              requested_by=employee_id, conversation_id="restart-test", request_id="req-restart")
        print(json.dumps(dec), flush=True)
        os._exit(0)  # simulate the process dying at the pause: no cleanup, no graceful shutdown
    if cmd == "approve":
        conn = db.connect()
        row = conn.execute("SELECT * FROM approval_requests WHERE employee_id=? ORDER BY approval_request_id", (employee_id,)).fetchone()
        print(json.dumps(gate.record_approval(conn, row["approval_request_id"], row["required_approver_id"])), flush=True)
        return
    if cmd == "resume":
        print(json.dumps(service.resume_access(employee_id=employee_id, system=system)), flush=True)
        service.Runtime.reset()
        return
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(*sys.argv[1:4])

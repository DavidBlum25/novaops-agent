"""The HUMAN approval channel. Not a tool: the model can never reach this.

    python scripts/approve.py list
    python scripts/approve.py approve APR001 E006     # only the required approver's id is accepted
    python scripts/approve.py reject  APR001 E006
    python scripts/approve.py resume  E010 Webex      # release the write for an approved request (idempotent)
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novaops import db, gate, service  # noqa: E402


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    conn = db.connect()
    if cmd == "list":
        for r in conn.execute("SELECT * FROM approval_requests ORDER BY approval_request_id"):
            print(dict(r))
    elif cmd in ("approve", "reject"):
        print(json.dumps(gate.record_approval(conn, sys.argv[2], sys.argv[3], "approved" if cmd == "approve" else "rejected"), indent=1))
    elif cmd == "resume":
        print(json.dumps(service.resume_access(employee_id=sys.argv[2], system=sys.argv[3]), indent=1))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

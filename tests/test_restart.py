"""A pending approval survives the process being killed, and replaying creates no second row."""
import json
import os
import subprocess
import sys
from pathlib import Path

from novaops import db, service

ROOT = Path(__file__).resolve().parent.parent


def run(cmd, emp="E010", system="Webex"):
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "restart_helper.py"), cmd, emp, system],
                       capture_output=True, text=True, env=os.environ.copy(), timeout=120, cwd=ROOT)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def count(sql):
    c = db.connect()
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def test_pending_approval_survives_process_death_and_resumes_once():
    service.reset_world()
    # process 1: run to the pause, then die hard (os._exit)
    first = run("start")
    assert first["status"] == "pending" and first["access_granted"] is False
    assert count("SELECT COUNT(*) FROM approval_requests WHERE status='pending'") == 1
    # process 2: nobody approved yet -> resume releases nothing
    assert run("resume")["status"] == "pending"
    assert count("SELECT COUNT(*) FROM write_log") == 0
    # process 3 replays the request: no second approval row, same decision
    replay = run("start")
    assert replay.get("replayed") is True and count("SELECT COUNT(*) FROM approval_requests") == 1
    # a human records the approval (process 4); process 5 resumes from the SQLite checkpoint
    assert run("approve")["status"] == "approved"
    done = run("resume")
    assert done["status"] == "completed" and done["access_request_id"] == "AR001" and done["access_granted"] is False
    # replaying the resume is a no-op
    assert run("resume")["status"] == "completed"
    assert count("SELECT COUNT(*) FROM write_log") == 1
    assert count("SELECT COUNT(*) FROM access_requests") == 4  # T001/AR001 reused, nothing duplicated
    assert count("SELECT COUNT(*) FROM tickets") == 6

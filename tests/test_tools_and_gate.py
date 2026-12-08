"""Behaviour through the REAL MCP server boundary: permissions, truthful gaps, idempotency, the write gate."""
import json

import pytest

from novaops import db, gate


@pytest.fixture()
def T(tools):
    db.reseed()  # the server opens the DB per call, so reseeding between tests is safe
    def call(name, args, caller="E004"):
        return tools.call(name, args, caller_id=caller, request_id="t-1")
    return call


def rows(sql, *a):
    c = db.connect()
    try:
        return [dict(r) for r in c.execute(sql, a)]
    finally:
        c.close()


def test_boundary_hides_injected_params_from_model(tools):
    spec = tools.model_spec(["get_employee", "request_approval"])
    for s in spec:
        props = s["toolSpec"]["inputSchema"]["json"]["properties"]
        assert "caller_id" not in props and "request_id" not in props and "thread_id" not in props


def test_webex_blocker_is_42_of_40(T):
    r = T("check_software_subscription", {"software": "webex"})["result"]
    assert (r["active_seats"], r["seat_limit"], r["over_limit"], r["annual_cost_usd"]) == (42, 40, True, 18400)


def test_regular_employee_does_not_see_commercial_terms(T):
    r = T("check_software_subscription", {"software": "Webex"}, caller="E001")["result"]
    assert "annual_cost_usd" not in r and r["over_limit"] is True


def test_shared_first_names_are_ambiguous_not_guessed(T):
    r = T("get_employee", {"query": "Maya"})["result"]
    assert r["ambiguous"] and {c["employee_id"] for c in r["candidates"]} == {"E001", "E020"}
    assert T("get_employee", {"query": "Maya Cohen"})["result"]["employee_id"] == "E001"
    assert T("get_employee", {"query": "rrachel stein"})["result"]["employee_id"] == "E010"  # typo tolerated


def test_other_peoples_tickets_are_forbidden_for_regular_employees(T):
    assert T("list_employee_tickets", {"employee_id": "E010"}, caller="E010")["ok"]
    assert T("list_employee_tickets", {"employee_id": "E010"}, caller="E004")["ok"]       # HR
    assert not T("list_employee_tickets", {"employee_id": "E010"}, caller="E009")["ok"]   # peer


def test_seat_assignments_gap_is_reported_not_invented(T):
    r = T("list_subscription_seat_assignments", {"software": "Webex"}, caller="E018")["result"]
    assert r["seat_assignments_recorded"] is False
    by = {m["employee_id"]: m for m in r["members"]}
    assert by["E003"]["entitled_by_role"] is False                                      # Noam: not entitled
    assert by["E010"]["access_requests"][0]["status"] == "blocked"                      # Rachel: blocked AR001
    assert by["E001"]["onboarding_tasks"][0]["status"] == "blocked"                     # Maya: blocked OT005
    assert not T("list_subscription_seat_assignments", {"software": "Webex"}, caller="E010")["ok"]  # non-manager


def test_write_tools_refuse_without_a_recorded_approval(T):
    for tool, args in [("create_access_request", {"employee_id": "E010", "system": "Webex", "justification": "x"}),
                       ("create_ticket", {"employee_id": "E010", "system": "Webex", "subject": "s", "description": "d"})]:
        r = T(tool, args)
        assert not r["ok"] and r["error"]["code"] == "write_denied"
    # a made-up or pending approval id does not open the gate either
    r = T("create_access_request", {"employee_id": "E010", "system": "Webex", "justification": "x", "approval_request_id": "APR999"})
    assert r["error"]["code"] == "write_denied"
    assert len(rows("SELECT * FROM access_requests")) == 4 and len(rows("SELECT * FROM tickets")) == 6


def test_request_approval_is_idempotent_and_reuses_existing_records(T):
    a = T("request_approval", {"employee_id": "E010", "system": "Webex", "justification": "needs calls"})["result"]
    b = T("request_approval", {"employee_id": "E010", "system": "Webex", "justification": "needs calls"})["result"]
    assert a["created"] is True and b["created"] is False
    ar = a["approval_request"]
    assert ar["approval_request_id"] == b["approval_request"]["approval_request_id"]
    assert (ar["access_request_id"], ar["ticket_id"], ar["required_approver_id"]) == ("AR001", "T001", "E006")
    assert len(rows("SELECT * FROM approval_requests")) == 1
    # still pending => write still refused
    r = T("create_access_request", {"employee_id": "E010", "system": "Webex", "justification": "x",
                                    "approval_request_id": ar["approval_request_id"]})
    assert r["error"]["code"] == "write_denied"


def test_only_the_required_approver_can_record_and_write_is_replay_safe(T):
    ar = T("request_approval", {"employee_id": "E010", "system": "Webex", "justification": "j"})["result"]["approval_request"]
    conn = db.connect()
    with pytest.raises(gate.GateDenied):
        gate.record_approval(conn, ar["approval_request_id"], "E004")   # HR is not the required approver
    gate.record_approval(conn, ar["approval_request_id"], "E006")
    conn.close()
    args = {"employee_id": "E010", "system": "Webex", "justification": "j", "approval_request_id": ar["approval_request_id"]}
    first = T("create_access_request", args)["result"]
    second = T("create_access_request", args)["result"]
    assert first["access_request_id"] == "AR001" and first["reused"] is True and first["access_granted"] is False
    assert second["replayed"] is True
    assert len(rows("SELECT * FROM access_requests")) == 4          # no duplicate request, ever
    assert len(rows("SELECT * FROM write_log")) == 1
    # an approval for Rachel cannot release a write for someone else
    r = T("create_access_request", {**args, "employee_id": "E009"})
    assert r["error"]["code"] == "write_denied"


def test_new_request_for_someone_without_one_creates_exactly_one(T):
    ar = T("request_approval", {"employee_id": "E001", "system": "Webex", "justification": "CSM onboarding"})["result"]["approval_request"]
    assert ar["access_request_id"] is None
    conn = db.connect(); gate.record_approval(conn, ar["approval_request_id"], ar["required_approver_id"]); conn.close()
    args = {"employee_id": "E001", "system": "Webex", "justification": "CSM onboarding", "approval_request_id": ar["approval_request_id"]}
    a = T("create_access_request", args)["result"]
    b = T("create_access_request", args)["result"]
    assert a["reused"] is False and b["replayed"] and a["access_request_id"] == b["access_request_id"]
    assert len(rows("SELECT * FROM access_requests WHERE employee_id='E001' AND system_id='S001'")) == 1


def test_policy_tool_surfaces_the_newer_memo(T):
    r = T("get_policy", {"name": "saas procurement"})["result"]
    assert any("saas_renewal_freeze_q3" in m["source"] for m in r["newer_memos_that_may_override"])


def test_hr_search_withholds_manager_playbook_for_regular_caller(T):
    r = T("search_hr_documents", {"query": "manager's guide giving feedback in first 90 days"}, caller="E001")
    assert r["ok"] and "manager_playbook" in r["result"]["access_notice"]
    assert not any(h["source"].startswith("documents/manager_playbook") for h in r["result"]["hits"])
    assert r["withheld_collections"] == ["manager_playbook"]

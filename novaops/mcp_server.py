"""MCP tool server (stdio). Tools are described capabilities behind a server boundary — the agent
graph never calls them as plain functions.

Injected by the APPLICATION on every call (the model neither sees nor sets them):
  caller_id   – who is asking; the server derives group / manager status from the database
  request_id  – id of the turn, so a write can be traced back and replayed without duplication

Run:  python -m novaops.mcp_server
"""
from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from . import db
from .retrieval import Index
from .tools import ToolBox

mcp = FastMCP("novaops-tools")
_index = Index()
_box = ToolBox(_index)


def _run(tool_name: str, caller_id: str, /, **kwargs) -> str:
    conn = db.connect()
    try:
        db.ensure_app_schema(conn)
        return json.dumps(getattr(_box, tool_name)(conn, caller_id, **kwargs), default=str)
    finally:
        conn.close()


@mcp.tool()
def get_employee(caller_id: str, query: str, request_id: str = "") -> str:
    """Look up ONE employee by name or id (E001). If several people match (shared first names) the result is
    `ambiguous` with candidates: ask the caller which one — never guess."""
    return _run("get_employee", caller_id, query=query)


@mcp.tool()
def check_software_subscription(caller_id: str, software: str, request_id: str = "") -> str:
    """Seat limit, active seats, renewal date and contract for a software system (e.g. Webex, Miro).
    Annual cost is included only for HR/IT callers."""
    return _run("check_software_subscription", caller_id, software=software)


@mcp.tool()
def list_employee_tickets(caller_id: str, employee_id: str, request_id: str = "") -> str:
    """An employee's tickets, access requests and the approvals attached to them. Use to REUSE existing records."""
    return _run("list_employee_tickets", caller_id, employee_id=employee_id)


@mcp.tool()
def search_knowledge_base(caller_id: str, query: str, collection: str = "", request_id: str = "") -> str:
    """Search the IT knowledge base, policies, vendor contracts and internal memos. Returns cited chunks.
    Optional `collection`: it_kb | policies | contracts | internal_memos."""
    return _run("search_knowledge_base", caller_id, query=query, collection=collection or None)


@mcp.tool()
def search_hr_documents(caller_id: str, query: str, collection: str = "", request_id: str = "") -> str:
    """Search employment records, the handbook, policies and internal memos. Results are filtered by what the
    caller is allowed to read. Optional `collection`: employment | handbook | policies | internal_memos."""
    return _run("search_hr_documents", caller_id, query=query, collection=collection or None)


@mcp.tool()
def list_policies(caller_id: str, request_id: str = "") -> str:
    """List the company policy documents."""
    return _run("list_policies", caller_id)


@mcp.tool()
def get_policy(caller_id: str, name: str, request_id: str = "") -> str:
    """Full text of one policy (e.g. 'equipment', 'access management') plus newer memos that may override it."""
    return _run("get_policy", caller_id, name=name)


@mcp.tool()
def list_onboarding_tasks(caller_id: str, employee_id: str, request_id: str = "") -> str:
    """The onboarding checklist (system of record) for one employee, with each task's status."""
    return _run("list_onboarding_tasks", caller_id, employee_id=employee_id)


@mcp.tool()
def check_asset_inventory(caller_id: str, employee_id: str = "", asset_type: str = "", request_id: str = "") -> str:
    """Assets assigned to, or reserved for, an employee (laptop, monitor...) plus available stock."""
    return _run("check_asset_inventory", caller_id, employee_id=employee_id or None, asset_type=asset_type or None)


@mcp.tool()
def list_subscription_seat_assignments(caller_id: str, software: str, scope: str = "team", request_id: str = "") -> str:
    """Who holds a seat on a subscription? NovaOps does NOT record per-employee seat assignments; this tool
    reports that gap and what is recorded instead (role entitlement, blocked requests/tasks) for the caller's team."""
    return _run("list_subscription_seat_assignments", caller_id, software=software, scope=scope)


@mcp.tool()
def request_approval(caller_id: str, employee_id: str, system: str, justification: str,
                     thread_id: str = "", request_id: str = "") -> str:
    """Record a PENDING human-approval request for an access request and stop. Idempotent. Does not file,
    grant or change anything else."""
    return _run("request_approval", caller_id, employee_id=employee_id, system=system,
                justification=justification, thread_id=thread_id or None)


@mcp.tool()
def create_access_request(caller_id: str, employee_id: str, system: str, justification: str,
                          approval_request_id: str = "", request_id: str = "") -> str:
    """WRITE. Refused unless `approval_request_id` names a RECORDED, matching approval. Reuses an existing
    open request. Never grants access."""
    return _run("create_access_request", caller_id, employee_id=employee_id, system=system,
                justification=justification, approval_request_id=approval_request_id or None,
                request_id=request_id or None)


@mcp.tool()
def create_ticket(caller_id: str, employee_id: str, subject: str, description: str, system: str,
                  approval_request_id: str = "", request_id: str = "") -> str:
    """WRITE. Same gate as create_access_request. Reuses an open ticket for the same employee and system."""
    return _run("create_ticket", caller_id, employee_id=employee_id, subject=subject, description=description,
                system=system, approval_request_id=approval_request_id or None, request_id=request_id or None)


if __name__ == "__main__":
    mcp.run(transport="stdio")

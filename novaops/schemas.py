"""Typed return contracts (PROJECT-DESCRIPTION §6.5)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Status = Literal["completed", "blocked", "pending", "needs_human", "failed"]
STATUSES = ("completed", "blocked", "pending", "needs_human", "failed")


class ChecklistItem(BaseModel):
    item: str
    category: Literal["system", "equipment", "policy", "task"]
    status: Literal["ready", "pending", "planned", "blocked", "completed"]
    blocked_reason: str | None = None
    citations: list[str] = Field(min_length=1)  # at least one citation per item

    @model_validator(mode="after")
    def _blocked_needs_reason(self):
        if self.status == "blocked" and not self.blocked_reason:
            raise ValueError("a blocked item must carry its reason")
        return self


class OnboardingChecklist(BaseModel):
    employee_id: str
    employee_name: str
    start_date: str | None = None
    items: list[ChecklistItem]
    status: Status


class AccessDecision(BaseModel):
    """Separates what was OBSERVED, what was DONE, and what is RECOMMENDED. Never says access was granted."""
    employee_id: str
    system: str
    observed_facts: list[str]
    actions_taken: list[str]
    recommended_next_steps: list[str]
    blocking_reason: str | None = None
    status: Status
    access_granted: Literal[False] = False
    approval_request_id: str | None = None
    access_request_id: str | None = None
    ticket_id: str | None = None

    @field_validator("actions_taken", "observed_facts", "recommended_next_steps")
    @classmethod
    def _no_grant_claims(cls, v: list[str]):
        import re
        for s in v:
            if re.search(r"\b(access (was|has been|is now) granted|granted access|provisioned)\b", s, re.I):
                raise ValueError("an AccessDecision must never claim access was granted")
        return v


class Handoff(BaseModel):
    """Maya -> Webex. Maya proposes; the Webex workflow files. Carries the conversation id for replay."""
    employee_id: str
    system: str
    justification: str
    conversation_id: str
    request_id: str


def inline_refs(schema: dict) -> dict:
    """Bedrock tool schemas are happiest without $defs/$ref: inline them."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            node = {k: walk(v) for k, v in node.items() if k not in ("$defs", "title", "default")}
            if "const" in node:  # keep the schema inside the common JSON-Schema subset every provider accepts
                node["enum"] = [node.pop("const")]
            # pydantic emits anyOf [{type:X},{type:null}] for Optional: collapse to X
            if "anyOf" in node:
                non_null = [a for a in node["anyOf"] if a.get("type") != "null"]
                if len(non_null) == 1:
                    rest = {k: v for k, v in node.items() if k != "anyOf"}
                    return {**non_null[0], **rest}
            return node
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)

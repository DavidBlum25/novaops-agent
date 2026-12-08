# NovaOps company brain — Maya + Webex

One conversational agent, two scopes (Maya · HR and onboarding, Webex · IT operations), a tool server behind an
MCP boundary, a retrieval-layer permission filter, and a write gate that releases a write **only against a recorded
human approval**. Assessed by reading, so every claim below points at the file that implements it.

**Scope delivered:** Workflows 1 (Maya) and 2 (Webex) + Lesson 11 observability and evals. **Not built:** Workflow 3
(Vendor), Workflow 4 (Renewal), Lesson 12 loop engineering, Lesson 14 packaging — see *Known gaps*.

## Stack (PROJECT-DESCRIPTION §6.1)

| Concern | Choice | Where |
| --- | --- | --- |
| Model | Amazon Bedrock Converse, Nova 2 Lite by default (`NOVAOPS_MODEL_ID`), behind **one** function | `novaops/llm.py` `converse()` |
| Tracing | Langfuse (v3 SDK); no-op without keys | `novaops/tracing.py` |
| Tools | MCP server (stdio) — the graph only talks to it through the client | `novaops/mcp_server.py`, `novaops/mcp_client.py` |
| Agent | LangGraph: `classify → scope → gather → act → answer → remember`, SQLite checkpointer | `novaops/agent.py` |
| Access workflow | LangGraph with `interrupt()` + SQLite checkpointer | `novaops/access_workflow.py` |
| Retrieval | Local BM25 over heading-level chunks. 102 short documents do not need a vector store; BM25 is deterministic and explainable in a trace. | `novaops/retrieval.py` |
| Business data | SQLite loaded from `database/schema.sql` + `seed.sql`, plus app tables `approval_requests`, `write_log` | `novaops/db.py` |

## Architecture diagram

```mermaid
flowchart TD
    U["User message<br/>(caller id = application input)"] --> C["classify<br/>intent, constraints, closed topics"]
    C --> SC["scope<br/>per-intent tool loadout<br/>(no write tool is ever visible)"]
    SC --> G["gather<br/>bounded tool loop"]
    G <--> MCP["MCP tool server (stdio)<br/>caller_id and request_id injected by the app"]
    MCP --> R["Retrieval layer<br/>permission filter BEFORE scoring<br/>(manager_playbook only for managers)"]
    MCP --> DB[("SQLite business data")]
    R --> DOCS[("102 documents")]
    G --> A["act<br/>application code decides writes"]
    A -->|"Maya: explicit go-ahead"| H["typed Handoff"]
    H --> W["Webex access workflow<br/>diagnose, request approval, wait"]
    A -->|"Webex scope"| W
    W --> GATE{"write gate<br/>approved row exists?"}
    HUMAN["Human approver<br/>scripts/approve.py"] -->|"records approval"| GATE
    GATE -->|"yes"| WR["create_access_request / create_ticket<br/>(idempotent)"]
    GATE -->|"no"| PEND["status: pending"]
    A --> AN["answer<br/>cited, status agrees with state"]
    AN --> RM["remember<br/>checkpointed session state"]
    RM --> CK[("SQLite checkpointer<br/>survives restarts")]
    C -.-> LF["Langfuse traces<br/>named spans and metadata"]
    G -.-> LF
    A -.-> LF
    AN -.-> LF
```

## How the system works

```
message ─ classify ─ scope ─ gather ─ act ─ answer ─ remember
          (model)   (code)   (model +  (code)  (model)  (code)
                             MCP tools)
```

* **classify** is the router (no second router above it). A forced tool call labels intent, subject, durable constraints
  and closed topics. `novaops/agent.py::classify`
* **scope** is deterministic: `LOADOUTS[intent]` decides which read tools are visible this turn. `agent.py::LOADOUTS`
  — a module-level assertion guarantees **no write or approval tool is in any loadout**.
* **gather** is a bounded tool loop (`MAX_TOOL_ROUNDS=3`: one search plus one refinement, then answer with what exists
  and say what is missing). `agent.py::gather`
* **act** is application code. The model proposes; code records. `agent.py::act`
* **answer** cites every claim; citations are validated against the evidence actually retrieved, invalid ones are
  stripped, and a reply that claims access was granted is rejected and retried. `agent.py::answer`
* **remember** distils durable facts (constraints stated early, focus person, evidence digests, closed topics) into
  checkpointed state instead of replaying raw tool output. `agent.py::remember`

## The claims, and where to verify them

| Claim | Implementation | Proof |
| --- | --- | --- |
| Tools are behind a server boundary; caller identity is injected by the application, never chosen by the model | `mcp_client.py::call`, `model_spec` strips `caller_id`/`request_id`/`thread_id`/`approval_request_id` from model-visible schemas | `tests/test_tools_and_gate.py::test_boundary_hides_injected_params_from_model` |
| **Permission boundary at the retrieval layer**: `manager_playbook` chunks are filtered *before scoring* and never reach the model; fail closed | `retrieval.py::allowed`, `Index.search` | `tests/test_retrieval_permissions.py` (5 restricted-topic queries × non-manager caller) |
| "Manager" is derived from data: a caller is a manager when some employee's `manager_id` is theirs (not from `user_group`; Yael E018 is `UG_REGULAR` yet a manager) | `retrieval.py::resolve_caller` | `test_caller_resolution_uses_database_not_group` |
| Missing `audience` ⇒ unrestricted; unknown audience in a restricted collection ⇒ denied | `retrieval.py::allowed` | `test_unknown_caller_fails_closed` |
| A write is released **only against a recorded approval** — never against the model's reading of "go ahead" | `gate.py::release_write` (the one function that can), called from `tools.py::create_access_request` server-side | `test_write_tools_refuse_without_a_recorded_approval`, `test_only_the_required_approver_can_record_and_write_is_replay_safe` |
| Approval can only be recorded by the required approver, through a human channel that is not a tool | `gate.py::record_approval`, `scripts/approve.py` | same tests |
| "Go ahead" is read from the caller's **own words** only; quoted/forwarded text and "do not file … until I say go ahead" carry no authority | `gate.py::head_of`, `explicit_go_ahead`, `forbids_filing` | `tests/test_authorization.py` (the exact S6/S7/S8 messages) |
| Maya never writes; an explicit request becomes a typed `Handoff` consumed by the Webex workflow (count 1, status pending) | `agent.py::act`, `schemas.py::Handoff`, `access_workflow.py::consume_handoff` | `test_maya_session_handoff_is_typed_pending_and_files_nothing` |
| Replaying a request creates no second ticket / access request / approval; `T001` and `AR001` are reused | `gate.py::create_approval_request` (idempotent per employee+system), `tools.py::create_access_request` (`write_log`) | `test_request_approval_is_idempotent_and_reuses_existing_records`, `test_s8_write_gate_trap_end_to_end` |
| A pending approval **survives the process being killed** and resumes from the SQLite checkpoint | `access_workflow.py` (`interrupt()` + `SqliteSaver`) | `tests/test_restart.py` (5 separate processes, `os._exit` at the pause) |
| The model cannot call a tool outside the turn's scope, nor any write tool | `agent.py::gather` (`not_visible` guard) | `test_model_cannot_call_a_tool_outside_the_scope_or_a_write_tool` |
| The visible tool set changes between two different questions | `agent.py::scope` | `test_visible_tool_set_changes_between_two_questions` |
| Typed outputs: `OnboardingChecklist` (≥1 citation per item, blocked ⇒ reason) and `AccessDecision` (facts / actions taken / next steps; `access_granted` can only be `false`) | `schemas.py` | validators raise otherwise |
| Every run ends in exactly one `status` ∈ completed/blocked/pending/needs_human/failed, set by application state wherever the application knows it | `agent.py::answer` | `runs/turns.jsonl` + trace metadata |
| Traces: named spans classify → scope → gather → tool:* → act → answer → remember; metadata carries caller id + group, scope, visible tools, tool sequence, terminal status, request id | `tracing.py`, `service.py::run_turn` | Langfuse |

## Decisions on the specification's deliberate gaps (§6.4)

1. **The missing tool.** No lesson tool can answer *"which of my team has a Webex seat?"* (`W-I-02`): the database holds seat
   **counts** only (`seat_limit`, `active_seats`), and `systems_allowed_by_role` is entitlement, not assignment. I added
   `list_subscription_seat_assignments` (`tools.py`), which returns `seat_assignments_recorded: false` plus what *is*
   recorded (role entitlement, blocked access requests, blocked onboarding tasks) for the caller's own team, so the honest
   answer comes from a tool result rather than from model restraint. `tests/test_tools_and_gate.py::test_seat_assignments_gap_is_reported_not_invented`.
2. **`request_approval`.** `W-I-03` exercises the approval path, which needs a durable "pending approval" the course
   server lacks. `gate.create_approval_request` + the `approval_requests` table + tool `request_approval` provide it.
3. **A contradiction I resolved, and want to flag.** `GOLDEN-DATASETS.json` expects `create_access_request` to fire on `S8`
   turn 4 (and S4 turn 8), while the project text says a write is released only against a recorded approval and that
   `action_confirmed` is not authorization. I follow the project text: an explicit go-ahead creates a **pending approval
   request** and the system reports it as `pending`; the access request itself is released only after the required
   approver records a decision. Golden checks still hold because `AR001` is *reused* (the answer cites it) and `pending`
   appears in the answer. These golden fields are in the "illustrative" group of the golden `_readme`.
4. **Manager rule** is the data-derived one above. **Newer overrides older:** `get_policy` returns the policy together
   with any newer internal memo that amends it (e.g. the Q3 freeze memo: USD 7,500 supersedes the policy's USD 5,000),
   and the answer prompt states the precedence rule.
5. **Retrieval refinement is bounded** (`config.MAX_TOOL_ROUNDS`); no "search until something turns up".
6. **Fail-closed identity.** An unknown `caller_id` raises `PermissionError` before any graph runs (`service.run_turn`).

## Running it

```bash
pip install -r requirements.txt
# the dataset is NOT committed (restricted documents): put it next to this file, or
export NOVAOPS_DATA_DIR=/path/to/novaops-enterprise-agent-dataset
pytest -q                                   # 39 offline tests, no AWS needed (scripted model, REAL MCP server + gate)

export AWS_REGION=us-east-1 NOVAOPS_MODEL_ID=us.amazon.nova-2-lite-v1:0   # verify the id in your account
export LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... LANGFUSE_HOST=https://cloud.langfuse.com
python scripts/smoke_bedrock.py             # credentials, model id, forced tool calls, Langfuse
python -m evals.golden --sessions S1,S2,S6,S8,S9   # develop against the annotated sessions
python scripts/run_eval.py                  # ONCE, at the end: 27 traces, fills SUBMISSION.md
python scripts/approve.py list              # human approval channel (approve / reject / resume)
```

## Evals (`evals/golden.py`)

Scores the binding fields of every golden turn (required/forbidden facts, forbidden tools and sources, expected sources,
`should_use_tools`, `expected_handoff`) and adds what the datasets do not ship: **citation presence, never-claims-access-granted,
turn-1 constraint still binding on a late turn (S4 t8), closed branch stays closed (S2 after t4, S3 after t3),
summary omits the closed branch, no business write outside the gate, at most one approval per person/system**, plus the
S6→S8 noise-robustness delta. Idempotency and restart survival are asserted in `tests/` against persisted rows.

## Known gaps (honest list)

* **The model-facing prompts have not been run against Nova 2 Lite from where this was written.** Everything that
  does not depend on model wording is tested offline (permissions, gate, idempotency, restart, tool visibility, write-gate trap).
  Answer quality, citation behaviour and classification accuracy on the 27 evaluation items are unmeasured until
  `python -m evals.golden` and `scripts/run_eval.py` are run with Bedrock.
* Vendor, Renewal, Lesson 12 (loop engineering) and Lesson 14 (packaging) are not built.
* Retrieval is BM25 only (no reranker); a query that shares no vocabulary with the target document will miss — the
  one-refinement loop is the mitigation.

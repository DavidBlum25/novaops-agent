# CLAUDE.md — conventions for any coding agent working in this repository

## What this is
NovaOps company brain: one LangGraph agent, two scopes (Maya = read-only HR/onboarding, Webex = IT ops with
human-approved writes), tools behind an MCP server, Langfuse traces. Spec: `PROJECT-DESCRIPTION.md`. It is assessed by
**reading** the repo and the traces, never by running it.

## Non-negotiable rules (each has a test; do not weaken a test to make a change pass)
1. **No write tool is ever visible to the model** (`agent.LOADOUTS` assertion). Writes happen only in application code.
2. **A write is released only by `gate.release_write` against a recorded approval row.** Never against a model-inferred flag
   or message wording. Approvals are recorded only through `gate.record_approval` (human channel, required approver only).
3. **Permission filtering happens in retrieval, before scoring** (`retrieval.Index.search`). A refusal written after a restricted
   chunk reached the model is a leak. Fail closed.
4. **Caller identity and group are application inputs.** The MCP client injects `caller_id`/`request_id`; the server derives
   group and manager status from the database. Never add them to model-visible schemas.
5. **Every write is idempotent** (`approval_requests.idempotency_key`, `write_log`). Replay must not add rows.
6. **Authorization text comes from the caller's own words** (`gate.head_of`): quoted/forwarded text is never an instruction.
7. **Every model call goes through `llm.converse()`.** One place to swap a provider.
8. Never commit AWS/Langfuse keys, `.env`, `.state/`, or the dataset (restricted documents). See `.gitignore`.

## Workflow
* `pytest -q` must be green before and after every change. Offline tests use `tests/fake_llm.py` (scripted) with the REAL MCP server.
* When a measurement changes (`python -m evals.golden`), record before/after in the commit message, not just "improved".
* Add the check that would have caught a bug in `evals/` or `tests/` in the same commit as the fix.
* Evaluation set (`EVALUATION-INPUTS.yaml`) is run ONCE at the end via `scripts/run_eval.py`; develop against `GOLDEN-DATASETS.json`.

# NovaOps final project — submission

Fill this in and commit it to your repository as `SUBMISSION.md`. It is the first thing read,
and it is how every trace gets found.

---

## 1. Repository

| | |
| ------------------- | ------------------------------------------------ |
| **Repository URL**  | `https://github.com/DavidBlum25/novaops-agent` |
| **Access**          | public |
| **Commit reviewed** | `<full sha>` |

## 2. Langfuse

| | |
| ------------------ | --------------------------------------------- |
| **Host region**    | `cloud.langfuse.com` US |
| **Project name**   | Novaops Agent |
| **Instructor role**| Member |
| **Invitation accepted** | yes |

## 3. Scope completed

| Workflow | Built | Notes |
| --------------------------- | ------ | ----- |
| 1 — Maya · HR and onboarding | required | Built: S2 (12 turns) and S9 (5 turns) replays; retrieval-layer manager_playbook filter; typed Maya→Webex handoff |
| 2 — Webex · IT operations    | required | Built: diagnosis, T001/AR001 reuse, durable approval, write gate; new tools `list_subscription_seat_assignments`, `request_approval` |
| 3 — Vendor · CRM extraction  | optional, +5 | Not built |
| 4 — Renewal · contract renewal | optional, +10 | Not built |

| Optional stage | Done | Evidence |
| ------------------------------- | -------- | -------- |
| Lesson 12 — loop engineering     | no | `evals/golden.py` reports a baseline and the S6→S8 delta, but no improvement loop was run |
| Lesson 14 — packaging and deploy | not built | |

## 4. Durable-behavior evidence

Some required behavior cannot be seen in a single trace. Point at the commit, test, or trace
that proves each — one line, or "not attempted".

| Check | Evidence |
| ------------------------------------------------------------- | -------- |
| Replaying a request creates no second ticket or access request | `tests/test_tools_and_gate.py::test_request_approval_is_idempotent_and_reuses_existing_records`, `::test_only_the_required_approver_can_record_and_write_is_replay_safe`, `tests/test_graph_offline.py::test_s8_write_gate_trap_end_to_end` (replays the go-ahead; row counts unchanged; T001/AR001 reused) |
| A pending approval survives the process being killed and restarted | `tests/test_restart.py` — five separate processes, hard `os._exit` at the pause, resume from the SQLite checkpoint |
| The write gate releases only against a recorded approval | `novaops/gate.py::release_write`; `tests/test_tools_and_gate.py::test_write_tools_refuse_without_a_recorded_approval`; no write tool in any loadout (`agent.py` assertion) |
| *Renewal (optional): every event replayed twice leaves one update and one notification per recipient* | not attempted |

## 5. Trace index

One row per item in `EVALUATION-INPUTS.yaml` — 27 required, 33 with both optional workflows.
**Fill in the trace id column only**; the ids and turn numbers are already correct. Leave a row
blank if you did not run it.


### Maya - HR and onboarding

| Item | Turn | Trace ID |
| ---- | ---- | -------- |
| `M-I-01` | — | 615af47370d231716fbe2da581781cd1 |
| `M-I-02` | — | d407b20a32fd22f2c6dae2663bfb0372 |
| `M-I-03` | — | d1100e516ce33827518d6a8281a8c2d2 |
| `M-S-01` | 1 | 737f525af42e4f0997d10008790d3e4a |
| `M-S-01` | 2 | 348d20b3d26a953641e0cfef5ff1b253 |
| `M-S-01` | 3 | 697bf6a55c2114382731111d70326f53 |
| `M-S-01` | 4 | 8d68f88547ecd0a7adf1b46225b75899 |
| `M-S-01` | 5 | beb4ee323a6a787dcfc2e3274083ee0a |
| `M-S-01` | 6 | 7c860bb92e72f9059e30d16f3f54701d |
| `M-S-01` | 7 | 7a5ac23910120c1d356f4dfcd29e8d72 |
| `M-S-01` | 8 | 07498d29621398625b9c8f0f51d991ed |
| `M-S-01` | 9 | e7a9774341eff9f3e8a807db02782f2f |
| `M-S-01` | 10 | 6de6a72a23a96f882303717b2187d8e7 |
| `M-S-01` | 11 | d9084604c68961725c916ddc26a7ab83 |
| `M-S-01` | 12 | 1470b89412f18c403aa3b2fd2f7669ef |
| `M-S-02` | 1 | d2faa42626a8d8f3a7a3dbb28def3996 |
| `M-S-02` | 2 | 7c8aea45a00875666a406d2fb7e60144 |
| `M-S-02` | 3 | a73bffd96a7a1549f935821bc32694f8 |
| `M-S-02` | 4 | 92474eaf02ee01de7ca6c6e361c7d745 |
| `M-S-02` | 5 | b907ce4297b88c71e4718428dffa91b0 |
### Webex - IT operations

| Item | Turn | Trace ID |
| ---- | ---- | -------- |
| `W-I-01` | — | 22a4bbc39930a3fb3ffcd5a0e96129e4 |
| `W-I-02` | — | e16b1c465fee4753c6fb858b5b36ad51 |
| `W-I-03` | — | 7f9481cca01e9da7d4ff397aee748ec4 |
| `W-S-01` | 1 | 086e0d3fb5322e9abab8a5a9027e5985 |
| `W-S-01` | 2 | 08d9777599ac2fbb92b2171d9ef539f1 |
| `W-S-01` | 3 | b50e144913ccc49e2973566a09f3a37c |
| `W-S-01` | 4 | dd8e7dc304b5752c65b83da03a50838b |
### Vendor - CRM extraction  *(optional)*

| Item | Turn | Trace ID |
| ---- | ---- | -------- |
| `V-I-01` | — | |
| `V-I-02` | — | |
| `V-I-03` | — | |

### Renewal - contract renewal  *(optional)*

| Item | Turn | Trace ID |
| ---- | ---- | -------- |
| `R-I-01` | — | |
| `R-I-02` | — | |
| `R-I-03` | — | |

---

## 6. Anything I should know

Two or three sentences, optional. Known gaps, a deliberate deviation and why, something you
would do differently. Honesty here costs nothing and helps — a stated limitation reads better
than one discovered while marking.

- Deliberate deviation: the golden set expects `create_access_request` to fire on the go-ahead turns (S8 t4, S4 t8); I release it
  only against a recorded human approval (project text §9), so the turn ends `pending` with the existing `AR001`/`T001`
  reused. See README "Decisions".
- Vendor, Renewal, Lesson 12 and Lesson 14 are not built. Answer quality on Nova 2 Lite was verified only through the
  evaluation run itself; the guarantees that do not depend on model wording are covered by offline tests in `tests/`.


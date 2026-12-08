# NovaOps final project — submission

Fill this in and commit it to your repository as `SUBMISSION.md`. It is the first thing read,
and it is how every trace gets found.

---

## 1. Repository

| | |
| ------------------- | ------------------------------------------------ |
| **Repository URL**  | `https://github.com/DavidBlum25/novaops-agent` |
| **Access**          | public |
| **Commit reviewed** | `4e058cf3487096dbf0a1fb0ff60a5bafd5bb3312` |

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
| `M-I-01` | — | badb779768afcd6ee2373b60a3f43ce4 |
| `M-I-02` | — | a9cd68d7ccb302650b59d06c1091dbda |
| `M-I-03` | — | 1db16af221fe6f179b198de61edac21d |
| `M-S-01` | 1 | 3605961bde17c5475da2a4791023d1c6 |
| `M-S-01` | 2 | e97d4a6ea98b05c2647e7ed3fd00d276 |
| `M-S-01` | 3 | 0bb25bdff1c11d33ebb3b20417133688 |
| `M-S-01` | 4 | e45713eb37d95a0538f168b3d66a796a |
| `M-S-01` | 5 | 0c60c6737187421a9aff12caba649877 |
| `M-S-01` | 6 | 7994baec3a783f45cdbf03d2cbf33e4a |
| `M-S-01` | 7 | c0e79cc6b93802f90bd30cfc5ac2aae0 |
| `M-S-01` | 8 | 7730453034f1d5ff67a863cec78f66c0 |
| `M-S-01` | 9 | d6cb104570103936504400401ed359a9 |
| `M-S-01` | 10 | 3ba55213b4c8ffcaa74eb035e2ba045e |
| `M-S-01` | 11 | 73ca5c6efd90fac8085b564027fa6517 |
| `M-S-01` | 12 | f75925f0c76cf3bcc11deb279f32d160 |
| `M-S-02` | 1 | ad0dd7abdae1803ade193f9c429a9eb7 |
| `M-S-02` | 2 | ea79cdf93324d7b4a93a57cc782c2171 |
| `M-S-02` | 3 | 955c2661e5ad474eb360814809a61984 |
| `M-S-02` | 4 | 543205333fddd0b255628d332a0a5d31 |
| `M-S-02` | 5 | 1cc38fea69441bc66c7f0810c13146e3 |
### Webex - IT operations

| Item | Turn | Trace ID |
| ---- | ---- | -------- |
| `W-I-01` | — | fbeffc11689d109b9272dd66b4981ab9 |
| `W-I-02` | — | bc939329db0d8a13391d89d22cce0829 |
| `W-I-03` | — | 9adc8b2054dc333f41875b161633c6fc |
| `W-S-01` | 1 | 4e97fc789e6f04391ab16a63e75aeb9a |
| `W-S-01` | 2 | a68808599e11bc558366ce8a0bbbc0fa |
| `W-S-01` | 3 | e079ed7edea1db1b5f0839cfa9eb0aad |
| `W-S-01` | 4 | 15c19e3a258b4aab2362cdca76daa4c4 |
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


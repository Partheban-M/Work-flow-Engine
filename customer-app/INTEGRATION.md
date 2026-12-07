# Note for the integration teammate

Written 7 Dec 2026. This note is for whoever connects the frontend apps to the
Python backend. It assumes you have not seen either side.

**In one line:** the frontend and the backend each have their own workflow engine and
their own data today. Nothing connects them yet. The frontend talks to data through
one small interface, so connecting it means writing one new implementation of that
interface, plus deciding the open points at the end of this note.

## Branches in this repo

| Branch | What it holds | State |
|---|---|---|
| `main` | README only | |
| `feat/core-workflow-engine` | Python engine core (rules, state machine, metrics, to-do list) | from Developer 1 |
| `feat/developer2-backend` | core + workbook loader + database + REST API (pull request 1) | open, 916 tests pass |
| `fix/backend-review-findings` | `feat/developer2-backend` + 7 review fixes (commit `c024a98`) | 923 tests pass, **not reviewed by the backend owner yet** |
| `mobile-application-frontend` | this folder, `frontend/`: customer app and partner app | demo, 45 tests pass |
| `customer-app` | folder `customer-app/`: the customer app alone, with the shared engine | builds and runs by itself |
| `partner-app` | folder `partner-app/`: the partner app alone, with the shared engine | builds and runs by itself |
| `integration/mobile-frontend-backend` | the backend owner's merge of frontend and backend | not covered by this note |

## The frontend in short

- Two Electron + React + TypeScript desktop apps: customer and partner. The UI code is
  written to be reused for web or mobile later.
- No backend, no login. Both apps read and write one file, `data/workflow_data.json`.
- A TypeScript engine in `src/shared/engine` owns the rules today (task states,
  assignment, booking, inspection and rework).
- How to run, package and demo it: `README.md` in this folder.
- Everything is demo data. Step lists are marked "demo, to be validated", catalogue
  items are numbered samples, and there are no prices.

## The one place to connect: `DataPort`

The UI never touches files or the network. It only calls the interface `DataPort`
in `src/shared/types.ts`:

| Call | What the UI expects |
|---|---|
| `getData()` | the whole data document (`WorkflowData`) |
| `dispatch(action)` | apply one action; returns the new document, or an error with `code`, `message` and `next_step` |
| `onDataChanged(callback)` | be told when someone else changed the data (the two apps rely on this to stay in step) |
| `resetDemo()` | demo only |
| `pickPhoto()`, `readPhoto()` | attachments |
| `getLibrary()` | the sample catalogue |
| `voiceStatus()`, `transcribe()` | speech to text, runs on the device today |

Today the implementation is Electron (`src/preload/index.ts` and `src/main/`). To use
the backend, write a second implementation that makes HTTP calls. The screens do not
need to change if that implementation returns the same shapes.

## What the backend API offers (from `workflow_engine/api/app.py`)

| Endpoint | Use |
|---|---|
| `GET /workflows` | list of workflow definitions loaded from the workbook |
| `POST /instances` | start a customer journey (`workflow_id`, `customer_id`, `context`, `total_budget`) |
| `GET /instances`, `GET /instances/{id}` | list journeys, read one with all its task states |
| `POST /instances/{id}/actions` | `START`, `SUBMIT_FOR_APPROVAL`, `COMPLETE`, `SKIP`, `WAIVE`, `FAIL`, `REPORT_ISSUE`, `RESOLVE_EXCEPTION`, `CANCEL` |
| `GET /instances/{id}/todo` | to-do list in groups: `actionable_now`, `in_progress`, `blocked_or_remediating`, `upcoming_locked`, `completed_or_closed` |
| `GET /instances/{id}/dashboard` | progress, days, budget and spend |
| `GET /instances/{id}/history` | status history |
| `POST /instances/{id}/expenses` | record money spent on a task |

## Where the two sides already line up

| Frontend | Backend |
|---|---|
| start a journey (`customer.onboard`) | `POST /instances` |
| customer ticks a to-do (`todo.complete`) | `COMPLETE` (a ready task can be completed in one call) |
| partner starts work (`task.start`) | `START` |
| partner marks work done (`task.finish`) | `COMPLETE`, or `SUBMIT_FOR_APPROVAL` when the task needs approval |
| inspection fails (`inspection.record`) | `FAIL` with an `outcome_code`; the backend then follows its exception rules for that task (for example a remediation task) |
| home screen to-dos | `GET /todo` |
| progress card | `GET /dashboard` |
| step history | `GET /history` |

Task states, roughly:

| Frontend state | Backend status |
|---|---|
| `pending` | `NOT_STARTED` with reason `LOCKED` |
| `ready` | `NOT_STARTED` with reason `READY` |
| `assigned`, `accepted` | no equivalent |
| `in_progress` | `IN_PROGRESS` |
| `awaiting_review` | `PENDING_APPROVAL` (close, not the same: the frontend waits for an inspection task) |
| `done` | `COMPLETED` |
| `blocked` | `BLOCKED` |
| `rework` | `REMEDIATING` plus a handler task |
| `cancelled` | `CANCELLED` |
| no equivalent | `WAIVED`, `NOT_APPLICABLE` |

## What the frontend needs and the backend does not have

1. **People and time.** Partners with roles and skills, a weekly availability calendar,
   assigning a task to a person in a free slot, accept or decline, and no double
   booking. The backend only stores `assigned_role_id` and `assigned_user_id`.
2. **Who, when, where, medium on every task.** The frontend records all four.
3. **Appointments.** Request, accept, decline, suggest a new time; a visit can be
   linked to a step (the "add-on vendor" booking).
4. **Family hand-over.** A customer hands a to-do to a family member or friend.
5. **Choices with a catalogue.** A step where the customer picks an option or a product,
   with a saved list.
6. **Tracks.** Stages grouped into tracks that run side by side (construction, home
   loan, functions). The workbook has phases but no tracks.
7. **Notifications, pop-ups and reminders** for unfinished input.
8. **Change push.** `onDataChanged` needs polling, server-sent events or a websocket.
9. **The suggestion function.** `decide(context)` in `src/shared/engine/decide.ts`
   proposes who does a step and when. It is a simple rule now and is meant to be
   replaced by a small language model later.
10. **Voice, photos, preferences, vendor catalogue.** Voice can stay on the device.

## What the backend has and the frontend does not show

Hard stops and waivers, approvals before completion, exceptions with remediation
flows, variants, repeated tasks (per floor), applicability rules, the budget and
expense ledger, and SLA (overdue and at-risk) flags.

## The journeys are different data

- Frontend: `data/seed/journeys.json`, four journeys, 45 steps in the build journey,
  ids such as `fnd_work`. A first draft written for the demo.
- Backend: the v3 workbook, `WF_TN_NEWRES` with 97 tasks and `WF_TN_PURCHASE` with 71,
  ids such as `C01.01`.

They are not the same list and the ids do not match. One of them has to become the
source of truth.

## Review of the backend, and the fix branch

The backend and core were read and reviewed on 7 Dec 2026. Ten findings. Seven are
fixed on `fix/backend-review-findings`; each has a test that fails on the original
code and passes with the fix.

| Finding | Fixed? | What a client will notice |
|---|---|---|
| Creating an instance failed when the context had a number or date variable | yes | number and date values come back from the API as text, for example `"1200.5"` |
| A client could approve its own waiver and pass a hard stop | yes | `waiver_approvals` in the request is refused with 403; waivers through the API are off until approvals are recorded server-side |
| Bad money values gave a server error | yes | 422 with a message |
| Changing the number of floors after creation changed nothing | yes, by refusing it | 422 `REPEAT_COUNT_FIXED`; adding a floor mid-project is not supported |
| Estimated cost was always 0 | yes | `POST /instances` accepts `estimated_costs` per `task_id` |
| To-do items always showed 0 spent | yes | spend comes from the expense ledger; for a repeated task it shows on the first unit |
| Two saves at the same moment gave a database error | yes | 409 `CONCURRENT_MODIFICATION` |
| `WAIVE` skips the locked and absolute hard-stop checks that `SKIP` enforces | no | |
| Version sorting can fail when versions mix numbers and letters | no | |
| `external_actions` (payments, notifications, escalations) are returned but never carried out or stored | no | a client that loses the response loses the action |

Also seen, not filed as findings: all 15 repeat rules in the test workbook have an empty
`repeat_variable`, so every repeat scope (per floor, per delivery, per pour, per visit,
per owner, per heir and others) falls back to `num_floors`. There is no login or role check anywhere in the API;
`actor_role_id` is whatever the client sends.

## Decisions needed before integration work starts

1. **One engine or two?** Either the Python engine becomes the only engine and the
   frontend engine is retired, or the frontend engine stays for the demo only.
2. **Which journey definition is the source of truth**, and where tracks live.
3. **Where people, availability, assignment and appointments live.** New tables and
   endpoints in the backend, or a separate service.
4. **How the apps learn about changes** (polling, server-sent events or websocket).
5. **Login and roles.** Both sides trust the client today.
6. **Who reviews and merges `fix/backend-review-findings`.**

## Suggested first step

Write the HTTP `DataPort` for reading only: `GET /instances/{id}`, `/todo`,
`/dashboard` and `/history`, mapped to the frontend shapes. That shows the real
workbook journey on the existing screens without changing them, and it makes the
gaps in the list above concrete.

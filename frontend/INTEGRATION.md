# Note for the integration teammate

> **Update, 7 Dec 2026: Customer-only integration** on branch
> `integration/customer-frontend-backend`. Only the **Customer app** is connected to the
> Python service. The **Partner app is not part of this branch**: its screens, page, build
> configuration and icon were removed here. Cyril maintains it on
> `mobile-application-frontend`. (An earlier checkpoint that also connected the Partner app
> is kept on `integration/mobile-frontend-backend`, commit `5246b45`.)
> Scope, limitations and test results: `docs/integration/INTEGRATION_STATUS.md`.
> The section "Integration status" below gives the technical detail. The original note
> follows it unchanged, as a **historical record**: it was written when the folder held
> two apps, so its mentions of the partner app describe `mobile-application-frontend`,
> not this branch.

## Integration status

### How it is connected

```
screens  ->  DataPort (preload)  ->  Electron main process
                                      |- INIHOME_BACKEND_URL not set: Store        (demo file + TypeScript engine)
                                      `- INIHOME_BACKEND_URL set:     BackendStore (HTTP to the Python service)
```

- `src/shared/backend/client.ts`: HTTP client. Calls only the endpoints in
  `workflow_engine/api/app.py`. Pure TypeScript and `fetch`, so a web or mobile build can
  reuse it.
- `src/shared/backend/mapping.ts`: service responses to the shapes the Customer screens use.
- `src/shared/backend/integrated.ts`: routes every Customer action. A to-do change becomes
  a service action, a people-or-preferences change goes to the device profile, everything
  else (including every action of another role) is refused with a message.
- `src/main/backendStore.ts`: Electron side. Polls the service and writes the device
  profile.

In integrated mode **the Python engine is the only thing that changes task state.** The
TypeScript engine is not called for tasks. It is reused only to validate profile forms
(family, preferences) on a document that has no journeys and no projects.

HTTP runs in the Electron main process, so the service needs **no CORS** change. A browser
or mobile build that calls the service directly will need CORS on the service.

### Run it

Service (from the repository root, Python 3.13 as `pyproject.toml` asks):

```
pip install -e ".[all]"
set INIHOME_WORKBOOK=tests\fixtures\common_schema_v3.xlsx
uvicorn workflow_engine.api.app:create_app_from_env --factory --port 8000
```

Customer app (from `frontend/`):

```
npm install
set INIHOME_BACKEND_URL=http://127.0.0.1:8000
npm run dev
```

| Variable | Read by | Meaning |
|---|---|---|
| `INIHOME_WORKBOOK` | service | path of the v3 workbook (required) |
| `INIHOME_DB_URL` | service | database, default `sqlite:///inihome_workflow.db` |
| `INIHOME_BACKEND_URL` | Customer app | address of the service. Not set means demo mode |
| `INIHOME_BACKEND_POLL_MS` | Customer app | how often the app asks for changes, default 2000 |
| `INIHOME_DATA_DIR` | Customer app | folder of the demo file or of `integrated_profile.json` |

Tests: `npm test` (no server needed) and
`INIHOME_BACKEND_URL=http://127.0.0.1:8000 npm run test:integration` (real service).

### What each Customer action does in integrated mode

| UI action | Service call |
|---|---|
| open the app, refresh | `GET /workflows`, `GET /instances`, then per instance `GET /instances/{id}`, `/todo`, `/history`, `/dashboard` |
| `customer.onboard` | `POST /instances` (`workflow_id`, `customer_id`, `instance_id`, `total_budget`) |
| `todo.complete` | `COMPLETE`; for a task that needs approval `START` then `SUBMIT_FOR_APPROVAL`. Refused on a task that already waits for approval: the app never approves |
| `expense.add` (new) | `POST /instances/{id}/expenses` |
| family, preferences, read notifications | device profile only |
| everything else, including `task.start`, `task.finish`, `task.unblock` and partner profiles | refused: "This is not connected to the workflow service yet." |

Each action sends the task's `expected_version_no`. The service's own checks decide; a
409 or 422 is shown with what to do next and the screen is refreshed. Reads are retried,
writes are never repeated automatically. A lost answer to `POST /instances` is safe to
send again because the app chooses the instance id.

### Identifiers and states

- Project id = `instance_id`. Task id and step id = `task_instance_id`
  (for example `INST-...:C07.03:floor_2`). Workbook ids such as `C01.01` are kept on
  `task.backend.task_id` and are what is sent back.
- The journey of a project is the instance's own applicable task list, grouped by workbook
  phase. `data/seed/journeys.json` is not used in integrated mode. Nothing was merged.
- States follow the table further down, with `WAIVED` shown as done, `REMEDIATING` as
  "needs rework" and `NOT_APPLICABLE` hidden.

### Still not connected (kept unavailable, not faked)

| Feature | Why |
|---|---|
| The Partner app | not part of this branch. Maintained separately on `mobile-application-frontend` |
| Steps of other roles, approving, resolving a blocked task | not offered by the Customer app. They are recorded in the service by other means (API) |
| Assigning a task to a person, accept or decline, calendars, no double booking | the service has roles only |
| Appointments, vendor booking, vendor catalogue, drawings, change requests | no endpoints |
| Family hand-over of a to-do | not stored by the service |
| Choices with the product catalogue, saved lists | the workbook has no choice steps |
| Photos and voice recordings on a task | no attachment endpoint. A typed or spoken note is sent as `note` |
| Failing an inspection, reporting an issue from the app | `FAIL` and `REPORT_ISSUE` need an `outcome_code`, and the API does not list a task's codes |
| Skip, waive, cancel a journey | not offered. Waiver approvals are refused by the API |
| Checklist ticks and document uploads | shown read-only from `/todo`; the service does not store answers |
| Notifications about task changes | the service creates none; `external_actions` are not stored |
| Tracks (construction, loan, functions) | the workbook has phases only; one road is shown |
| Push | none. The Customer app polls every 2 seconds |
| Customer name, phone, address, preferences | kept in `integrated_profile.json` on the device; another device sees only the id |
| Login and roles | **not implemented.** The app sends no role. `actor_user_id` is the device's own id and is not verified |

### Decisions still needed

1. **Roles.** The Customer app only tells `R_CUSTOMER` tasks (the customer's to-dos) from
   all others, and labels the others with the workbook role id. No workbook role is mapped
   to an app role. See `docs/integration/role-mapping.md` for the 27 roles.
2. **Who approves.** The workbook names an approver role per task; the API neither exposes
   nor enforces it. The Customer app cannot approve anything. See
   `docs/integration/approval-limitation.md`.
3. **Where people, calendars and appointments live** (unchanged from the list below).
4. **Workflow context at onboarding.** The app sends an empty `context`, so applicability
   rules use workbook defaults. Which questions to ask (floors, loan, approval route) is open.
5. **One project per customer** is what the screens show; the service allows several.
6. **Login.**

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

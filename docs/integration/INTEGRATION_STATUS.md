# Integration status: Customer-only branch

Updated 7 Dec 2026. Branch `integration/customer-frontend-backend`.

## Scope

- **This branch contains one frontend application: the Customer app.** It is connected to the Python workflow service.
- **The Partner app is not part of this branch.** Its screens, page, build configuration and icon were removed here. Cyril maintains it separately on `mobile-application-frontend` (`c64bc8d`), which was not touched.
- **Backend: unchanged.** `workflow_engine/`, `tests/` and `pyproject.toml` are identical to `fix/backend-review-findings` (`c024a98`). The WAIVE and version-sorting fixes remain proposals (`backend-fix-proposal.md`).
- Checkpoint with both apps connected: branch `integration/mobile-frontend-backend`, commit `5246b45`. Not modified.

## Architecture

```
Customer screens -> DataPort (preload) -> Electron main process
                                           |- INIHOME_BACKEND_URL set:     BackendStore -> HTTP -> Python service
                                           `- INIHOME_BACKEND_URL not set: Store (demo file + TypeScript engine)
```

- One Electron process, one window, one page (`customer.html`). The main process starts no second app.
- Only the service changes task state. The TypeScript engine is used in integrated mode only to validate the family and preferences forms.
- Only endpoints that exist in `workflow_engine/api/app.py` are called. Nothing is invented.
- No role and no credentials are sent. There is no login.

## Partner exclusion

Removed from this branch (15 files):

| File | What it was |
| --- | --- |
| `frontend/src/renderer/src/partner/` (`App`, `Assign`, `Calendar`, `Catalogue`, `Me`, `ProfileForm`, `Requests`, `RoleWork`, `Technical`, `Today`, `Welcome`, `main`; 12 files) | Partner screens and entry point |
| `frontend/src/renderer/partner.html` | Partner page |
| `frontend/electron-builder.partner.yml` | Partner packaging |
| `frontend/build/icon-partner.png` | Partner icon |

Partner wiring removed from files that stay:

| File | Change |
| --- | --- |
| `frontend/electron.vite.config.ts` | only `customer.html` is built |
| `frontend/src/main/index.ts` | no app-kind detection, no second process, one Customer window |
| `frontend/src/preload/index.ts` | app kind is always `customer` |
| `frontend/package.json` | `dev:customer`, `dev:partner`, `package:customer`, `package:partner` removed; `package` builds the Customer AppImage only |
| `frontend/electron-builder.customer.yml` | `inihomeApp` metadata removed |
| `frontend/scripts/install-launchers.sh` | Customer launcher only |
| `frontend/src/shared/strings/en.ts` | the `partner` text block removed (no remaining use) |
| `frontend/src/renderer/src/styles.css` | the "partner app" style block removed (classes used by no remaining screen) |
| `frontend/README.md`, `frontend/INTEGRATION.md` | rewritten or annotated for one app |

Verified before removal: no Customer or shared file imported anything from `partner/`; no remaining code used a `partner.*` text; no npm dependency was Partner-only.

Kept on purpose, although they mention partners:

- **The demo data model and demo engine** (`shared/types.ts`, `shared/engine/*`, `shared/seed.ts`, `data/seed/journeys.json`, `tests/engine.test.ts`). The Customer app's demo mode needs them: demo journeys name who does each step and the Vendors tab lists demo vendors. They are data, not the Partner app. With no Partner app, a demo journey moves only as far as the customer's own steps.
- **Workbook roles** in the service and in `role-mapping.md`. Nothing was removed from the backend or the workbook.
- `AppKind = 'customer' | 'partner'` in `shared/types.ts` and the `kind` argument of `ui/Updates.tsx`: shared types of the demo data, left as Cyril wrote them to keep later merges simple.
- The lower part of `frontend/INTEGRATION.md`: Cyril's original note, now labelled as a historical record.

## Supported in the Customer app (verified against the real service)

| Function | What happens | Service call |
| --- | --- | --- |
| Onboarding | creates the journey; name, phone, address and preferences stay on the device | `POST /instances` |
| Dashboard | progress, budget, spent, balance, days left, counts of waiting, blocked and late tasks | `GET /instances/{id}/dashboard` |
| Roadmap | the instance's applicable tasks, grouped by workbook phase | `GET /instances/{id}/todo` |
| Task list | "Your to-dos" are the ready tasks of workbook role `R_CUSTOMER` | `GET /instances/{id}/todo` |
| Task details | status in plain words, who does the step, documents needed, checklist, money spent, history | `/todo`, `/history`, `/instances/{id}` |
| Completing a to-do | with an optional note; the state is kept by the service | `COMPLETE` |
| Approval submission | a to-do that needs approval is started and submitted, then shows "Waiting for approval" on Home and on the roadmap | `START`, `SUBMIT_FOR_APPROVAL` |
| Approval status | shown on the task, the roadmap and the dashboard count; turns to "Done" when the service records the approval | read only |
| Expense | amount and note on one of the customer's own to-dos; the dashboard follows. A task of another role is refused by the app and nothing is sent | `POST /instances/{id}/expenses` |
| History and progress | every status change the service recorded, with who and note | `GET /instances/{id}/history` |
| Service unavailable | banner, last known state stays on screen, changes are refused with "Nothing was changed" | - |
| Recovery | the app polls every 2 seconds; the banner clears and data refreshes by itself | - |
| Restart | the app and the service both restart into the same state | - |
| Conflicts | 404, 409 (state, lock, version) and 422 each give a message and a next step; the screen refreshes | - |

## Customer-side fixes in this pass

Each was seen in the running app first, then fixed and seen again.

1. **Demo wording on integrated screens.** To-dos said "Give the document to your coordinator" and the voice example named "Meena"; the Welcome screen said "There is no login in this demo". Integrated screens now use neutral text.
2. **Approval to-dos looked like ordinary ones.** The button said "Mark as shared" and the message "Done". A to-do that needs approval now says "Send for approval" and "Sent for approval".
3. **A to-do sent for approval disappeared from Home.** It was visible only on the roadmap. It now stays under "In progress" as "You, Waiting for approval".
4. **"Over budget" with no budget.** With no budget given the service holds 0, so the first expense showed "Over budget" and a negative balance. Without a budget the app now shows "Not set" for the balance and no "Over budget" mark. The service values are unchanged.
5. **Long journey name.** The 77-letter workbook name filled about 290 px of a 340 px wide Home screen. Names over 40 letters are now set smaller and across the full width, under the greeting (82 px high at 340 px). Nothing is cut: the full name stays in the heading. The repeat in the "Your journey" card is shortened to two lines.
6. **Roadmap labels.** At a U-turn the label could run into the label of the step beside it (seen at 1280 px), a long word could push a label over its neighbour (seen at 430 and 768 px), and a long stage flag could run past the edge. Label width at a turn now stops before the neighbour, long words wrap, and a flag ends inside the road with "…". Measured after the fix: no label overlaps and nothing past the edge at 340, 430, 768 and 1280 px.
7. **Technical values on the task sheet.** "Workbook role: Customer (R_CUSTOMER)" and "Service status: NOT_STARTED (READY)" are gone. The sheet shows "Status: Ready" and "Done by: You" or the role in words ("Project manager"). The service's own event codes ("CREATED") are no longer shown as notes in the history.
8. **"Not assigned yet".** A step of another role now says "Project manager does this step. No person is named for this step yet. You do not need to do anything here." The service names roles, not people, and the app does not invent a person.
9. **Expense on another role's task.** The customer could record money on any task, and the service accepts that. The button is now shown only on the customer's own to-dos, and the adapter refuses anything else with "You can record money only on your own to-dos" before a request is sent. The backend is unchanged. Covered by a unit test and a live test.
10. **Welcome screen.** With no sign-in the list holds every journey in the service. The screen now says so in a notice: "There is no sign-in yet. This list shows every journey in the workflow service, and anyone using this app can open any of them. Open only your own." A journey started on another device is labelled "Journey started on another device" with its customer id, where the bare id stood as a name before.
11. **Starting while the service is down.** Welcome showed an empty list and the journey choice in onboarding was empty, both without a reason. Both screens now show the "cannot be reached" banner; onboarding says the journeys appear by themselves when the service answers (seen to happen), and a name kept on this computer is shown as not available instead of leading nowhere.
12. **Double tap.** Three quick taps on Save recorded an expense three times (seen: 3 x 777). A second tap on a to-do sent the action twice; the service refused the second one, but the customer saw an error next to the success message. Expense, to-do and "Start my journey" now ignore taps while a request is under way (seen: one expense, one message).
13. **Raw block code.** A blocked to-do said `is blocked (BLOCKED:DOCUMENT_MISSING)`. It now says `is on hold. Reason: document missing.`
14. **Service address and file path on the Me tab.** Removed from the customer screen. The connection state, the "no sign-in" statement and the list of what is not connected stay.
15. **Small wording.** Role ids with short forms read "QA engineer" and "Government authority"; document names the workbook writes as field names (`property_type`) are shown with spaces; a journey from another device is greeted with "Hello" instead of its customer id.
16. (Earlier on this branch) Pressing a to-do again after it was submitted sent `COMPLETE`, which is the approval. The adapter now refuses it with `awaiting_approval`; covered by a live test.

## Limitations

1. **A journey cannot be finished from the Customer app alone.** Most tasks belong to other roles (78 of 97 in NEWRES, 41 of 71 in PURCHASE). Those steps, all approvals and resolving a blocked task have to be recorded in the service by other means (the API). The Customer app shows them and waits.
2. **The Customer app cannot approve anything**, including the 28 tasks where the workbook names the customer as approver. It submits and waits. See `approval-limitation.md`. No approval authority was added or widened.
3. **No authentication.** Anyone can pick any customer name, and the Welcome screen lists every journey in the service. The screen now says this; it does not prevent it. Only real sign-in can. `actor_user_id` is the device's own id and is not verified. The service checks no role.
4. **Roles are display only.** The app tells `R_CUSTOMER` tasks from all others and labels the others with the workbook role id ("Project manager", "Qa engineer"). The service returns role ids, not role names. See `role-mapping.md`.
5. **Kept on the device, not in the service:** customer name, phone, address, family, preferences. Another device sees the journey under the customer id only.
6. **Not offered in integrated mode** (refused with a message, never faked): vendors and booking, change requests, family hand-over of a to-do, product choices and saved lists, photos and voice recordings, reporting an issue, skip, waive, cancel.
7. **Checklists and document lists are read-only.** The service does not store answers or files.
8. **No push.** The app polls. A change made elsewhere appears within about 2 seconds.
9. **Empty workflow context at onboarding**, so applicability rules use workbook defaults.
10. **Demo mode is limited on this branch.** Without the Partner app nobody can act as the demo coordinator, vendors or labour.
11. **Open backend findings**, not fixed: WAIVE on a locked hard-stop gate (not reachable over HTTP), version sorting with mixed parts, external actions not persisted. See `backend-fix-proposal.md`.

## Remaining UI limitations

- **Very narrow roadmap.** Below about 450 px a label at a U-turn is 80 px wide, so a long word can break inside the word ("Requiremen-t gathering"). Labels no longer overlap.
- **Long journey names are still long.** They come from the workbook. The app sets them smaller; a short display name would need a field in the workbook or the service.
- **Roles, not people.** Other roles' steps show the role only, with no person, date or place, because the service has none.
- **Workbook wording.** Journey, task and document names are shown as the workbook has them ("Total Acquisition Cost & 11% TN Registration Budgeting", document "buyer profile flags"). Friendlier names need a change in the workbook.
- **Expenses are not protected against a lost answer.** If the service saves an expense but the answer is lost, the app reports a failure and a retry records it again. The expense endpoint has no idempotency key; the app never retries by itself.

## Test results (7 Dec 2026, this branch, after the Partner removal)

Python 3.11 was used; the project asks for 3.13, which is not installed on this machine.

| Suite | Covers | Result |
| --- | --- | --- |
| `python -m pytest -q` | backend, unchanged | 923 passed |
| `npm run typecheck` | Customer app and shared code | clean |
| `npm test`, `tests/backend.unit.test.ts` | Customer adapter, no server | 13 passed |
| `npm test`, `tests/engine.test.ts` | demo engine | 45 passed |
| `npm run build` | Customer app | built |
| `npm run test:integration` | Customer adapter against the running service | 20 passed |

The 20 live tests: onboarding and instance creation; onboarding refused when details are missing; dashboard, roadmap and task list match the service; task details; a task of another role is refused; work recorded elsewhere appears on refresh; blocked task shown, not completable, cleared when the service resolves it; completing a to-do; locked task refused (409); stale version refused (409); approval submitted and waiting, and the app cannot approve; history; expense and dashboard; expense on another role's task refused and never sent; restart; service unavailable (a to-do and an expense both refused) and recovery; profile changes never reach the service; journey from another device; unknown instance (404); waiver refused (403).

In those tests, steps of other roles, the approval and the resolve are sent with plain HTTP as "operator". They are not part of the app.

**No Partner app is built or started.** After `npm run build`, `out/` holds `main/index.js`, `preload/index.cjs`, `renderer/customer.html`, one script, one style sheet and three fonts; no file mentions `partner.html` or "INIHOME Partner". The started app had one main process and one window, titled "INIHOME Customer".

Checked in the running Customer app (production build, `INIHOME_BACKEND_URL` set), after the last fix:

- **Every screen at 340, 430, 768 and 1280 px:** Welcome, the five onboarding screens, Home, Roadmap, a task of another role, the customer's own to-do, the expense form and Me. At each width: no sideways scrolling, nothing past the edge, no overlapping roadmap labels.
- **Onboarding** created a NEWRES instance in the service (90 applicable tasks); Home, roadmap and to-dos matched it.
- **Task completion:** six customer to-dos were completed; a step recorded in the service by another role made the next to-do appear by itself.
- **Approval submission:** the seventh to-do said "Send for approval", was sent, and stayed on Home as "You, Waiting for approval" with no approve button. After the approval was recorded in the service the sheet turned to "Done".
- **Expenses:** recorded on the customer's own to-do and shown on the dashboard; a task of another role offers no expense button.
- **History:** the other role's finished step showed "Ready", "In progress", "Done" with the note that was sent.
- **Restart:** after closing and reopening the app the same person, progress and money came back.
- **Buy a Home:** a PURCHASE journey was created with a budget of ₹ 45,00,000 (33 applicable tasks); budget and balance were shown from the service.
- **Blocked to-do:** an issue recorded in the service showed under "Needs attention" with a plain reason and no action button; after it was resolved in the service the to-do returned to "Ready".
- **Start with the service down:** banner on Welcome and in onboarding; both filled in by themselves when the service started.
- **Offline and recovery:** with the service stopped the banner appeared, the last state stayed, and an expense was refused with "Nothing was changed. Check that it is running, then try again." After the service restarted the banner cleared and the same expense was saved.

Not checked in this pass: voice input (no speech model on this machine), the packaged Linux AppImage, and demo mode in the running app (its engine tests pass).

## Run it

```
pip install -e ".[all]"
set INIHOME_WORKBOOK=tests\fixtures\common_schema_v3.xlsx
uvicorn workflow_engine.api.app:create_app_from_env --factory --port 8000

cd frontend
npm install
set INIHOME_BACKEND_URL=http://127.0.0.1:8000
npm run dev
```

`npm run dev` starts the Customer app only.

## Decisions still open

1. How other roles' steps and approvals get recorded while only the Customer app is connected.
2. Whether the customer may approve the sign-offs the workbook assigns to the customer (needs the service to expose the approver, option 4 in `approval-limitation.md`).
3. Authentication.
4. Which questions onboarding should ask to fill the workflow context.
5. The backend fix proposals.
6. Root `CLAUDE.md` (untracked) still describes two apps; it needs a Customer-only wording if it is committed with this branch.

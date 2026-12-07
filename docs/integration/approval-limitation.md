# Approval in integrated mode: the current limitation

> **Scope note, branch `integration/customer-frontend-backend` (Customer-only).**
> "What the apps do today" below describes the checkpoint branch
> `integration/mobile-frontend-backend` (`5246b45`), where a coordinator in the Partner app
> could approve every task. On the Customer-only branch **no app can approve anything**:
> the Partner app is not part of this branch, and the Customer app submits its own tasks for approval
> and then refuses any further action on them (`awaiting_approval`). Approval is recorded
> in the service by other means (API). None of the options below has been applied; this is
> closest to option 2, as a consequence of the scope, not as a decision on who approves.

Status: **open decision.** Nothing described under "Options" has been applied.

## What the workbook says

- 48 of 97 NEWRES tasks and 35 of 71 PURCHASE tasks have `approval_required`.
- **Every one of them names its approver.** `task_roles` has at least one row with `assignment_type = APPROVER` for each (55 rows in NEWRES, 38 in PURCHASE; 7 and 3 tasks have more than one approver).
- Approver roles, NEWRES: customer 18, government authority 8, QA engineer 8, project manager 7, structural engineer 5, lender 3, utility 2, legal 1, contractor 1, architect 1, site engineer 1.
- Approver roles, PURCHASE: customer 10, legal 6, lender 5, seller 4, registrar 3, government authority 3, revenue 2, utility 2, association 1, project manager 1, income tax 1.
- On 20 NEWRES and 10 PURCHASE tasks the approver role is also the responsible role (the customer on 5 and 4 of them).

## What the service does

- A task with `approval_required` goes `IN_PROGRESS` → `SUBMIT_FOR_APPROVAL` → `PENDING_APPROVAL` → `COMPLETE`.
- `COMPLETE` on a `PENDING_APPROVAL` task is the approval. **The service does not check who sends it.** There is no login, and the APPROVER rows are not consulted.
- `/todo` returns `approval_required` and all `role_ids` of a task, but **not which of them is the approver**.

## What the apps do today

In `frontend/src/renderer/src/partner/RoleWork.tsx`:

- A partner with the `coordinator` role sees **every** task waiting for approval, of every role, and gets an Approve button.
- No other partner role and no customer gets an Approve button. They see "waiting".

## Why this is a limitation

1. **It is broader than the workbook.** The coordinator is the named approver (as project manager, if that mapping holds) on 7 NEWRES tasks and 1 PURCHASE task. The screen lets them approve all 48 and 35.
2. **It takes the customer's approvals away from the customer.** The workbook makes the customer the approver on 28 tasks (18 + 10), for example plan and agreement sign-offs. Today the customer cannot approve them in the Customer app; the coordinator can, on the customer's behalf, with no record that it was on their behalf.
3. **It is not enforced anyway.** Hiding the button is presentation. Any client can post `COMPLETE`. So this is a question of what the apps suggest is allowed, not of security.
4. **Self-approval is not prevented**, by the service or the apps.
5. `frontend/INTEGRATION.md` currently says "The service has no approver role". More exact: the workbook has approver roles; the API neither exposes nor enforces them. That line should be corrected when the decision is made.

This was chosen as a placeholder so the approval step could be exercised end to end. It should not ship as the rule.

## Options

None of these grants anyone more than they have now. Options 1 to 3 need no backend change.

### 1. Label it and keep it (smallest change)

Keep the coordinator-only button, add a visible note on the approval cards and in the task sheet: "Approval is not role-checked yet. The workbook names the approver; this screen does not know it."

- For: one string and two lines of UI. Demos keep working.
- Against: limitation 1 and 2 remain.

### 2. Turn approval off in the apps

Remove the Approve button. Tasks stop at "Waiting for review" in the apps; approval is done by whoever operates the service (API docs page or a script) until a contract exists.

- For: the apps claim nothing they cannot back.
- Against: no journey with an approval task can be finished from the apps. That is every journey.

### 3. Narrow it with what the apps already know (recommended as the interim)

- The coordinator's Approve button only on tasks whose `role_ids` include a role that maps to the coordinator.
- The customer gets an Approve action on tasks waiting for review whose `role_ids` include `R_CUSTOMER`.
- Other partner roles likewise, for tasks that list their role.
- Keep the label from option 1.

- For: closer to the workbook; the customer approves customer sign-offs; nobody gains a task they are not named on.
- Against: `role_ids` does not separate approver from supporter, so a role that only supports a task would also see Approve. Still narrower than today for the coordinator, but it is a **new** ability for the customer and partner roles, so it needs your yes. Depends on the role mapping in `role-mapping.md`, which is itself provisional.

### 4. The service exposes the approver (the right fix; backend owner)

- `/todo` items gain `approver_role_ids`, read from `task_roles` where `assignment_type = APPROVER`. Read-only, additive, no behaviour change.
- The apps then show Approve exactly to the named approver roles. Option 3's imprecision disappears.
- For: the workbook becomes the single source; small backend change.
- Against: needs the backend owner; still presentation only until option 5.

### 5. The service enforces the approver (needs authentication)

Once a login exists, `COMPLETE` on a `PENDING_APPROVAL` task is accepted only from an authenticated user holding an approver role, and optionally refused when that user also submitted the task. Until then, any role sent by a client would be a claim, not a fact, so this must not be simulated with `actor_role_id`.

## Recommendation

- Now: **option 1** (label only), because it changes no one's abilities.
- With your approval: **option 3** as the interim.
- Ask the backend owner for **option 4**; plan **option 5** with authentication.

## Decisions needed

1. Which interim option: 1, 2 or 3?
2. May the customer approve customer sign-offs in the Customer app (part of option 3)?
3. Should a role that is both responsible and approver be allowed to approve its own work? The workbook has 30 such tasks.
4. Who approves for outside parties (government, lender, seller, registrar): the coordinator recording their decision, or someone else?

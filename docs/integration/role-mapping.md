# Workbook roles and the screens that show their tasks

> **Scope note, branch `integration/customer-frontend-backend` (Customer-only).**
> The `ROLE_MAP` table described below exists only on the checkpoint branch
> `integration/mobile-frontend-backend` (`5246b45`). On the Customer-only branch it is
> removed: the Customer app only tells `R_CUSTOMER` tasks from all others and labels the
> others with the workbook role id ("Seller", "Legal", "Sub registrar"). No workbook role
> is mapped to a Partner role, and the Partner app is not part of this branch. The role facts and
> the questions for the product owner below remain valid for any later Partner work.

Status: **provisional, for the product owner to confirm.** Source of the mapping: `ROLE_MAP` in `frontend/src/shared/backend/mapping.ts`. Source of the role facts: `tests/fixtures/common_schema_v3.xlsx` (sheets `roles`, `task_roles`, `workflow_role_map`, `hard_stop_waiver_roles`), read through the service's own loader.

## What this mapping is, and is not

- It decides **on which screen a task is listed**. Nothing else.
- It is **not a permission**. The service has no login and checks no role. Any client can post any action on any task. The apps never send `actor_role_id`.
- It is not sent to the service and not stored there.
- The apps know six roles: `customer` (Customer app) and `vendor`, `architect`, `labour`, `quality_checker`, `coordinator` (Partner app). The workbook has 27. Most workbook roles have no matching app role, so a faithful one-to-one mapping does not exist today.
- A task is placed by its **default role**: the service's `assigned_role_id`, which falls back to the first `task_roles` row. In this workbook that row is always the `RESPONSIBLE` one, and `is_primary` is never set.
- A role not listed in `ROLE_MAP` falls to `coordinator`. That is a catch-all so the task is visible somewhere. It does not mean the coordinator is that role.

## The 27 roles

Columns: *Default* = tasks where the role is the default (responsible) role, NEWRES / PURCHASE. *Listed* = tasks that name the role in any capacity. *Approver* = `task_roles` rows with `assignment_type = APPROVER`. *Waiver* = rows in `hard_stop_waiver_roles`.

Confidence: **Direct** = the workbook role and the app role are the same thing. **Assumed** = a judgement of mine by similarity; plausible, not confirmed. **Catch-all** = no app role fits; shown to the coordinator only so it is not lost. **No tasks** = the role never is a default role, so the mapping is never used today.

| Workbook role | Name in workbook | Category | Default | Listed | Approver | Waiver | Shown to | Confidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R_CUSTOMER | Customer / buyer / property owner | CUSTOMER | 19 / 30 | 52 / 54 | 18 / 10 | 7 / 4 | customer | Direct |
| R_PROJECT_MANAGER | INIHOME Project Manager | INIHOME | 12 / 0 | 36 / 9 | 7 / 1 | 2 / 0 | coordinator | Assumed. The app's "coordinator" is the closest role, but nobody has confirmed they are the same job |
| R_OPERATIONS_HEAD | INIHOME Operations Head (escalation) | INIHOME | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | coordinator | No tasks. Escalation role; appears in no task |
| R_LEGAL | INIHOME legal panel / Property Advocate | INIHOME | 3 / 19 | 5 / 39 | 1 / 6 | 0 / 2 | coordinator | **Catch-all.** No legal role in the apps. Carries 19 of 71 purchase tasks |
| R_ESTIMATOR | INIHOME Estimation (system + estimator) | INIHOME | 3 / 0 | 4 / 0 | 0 / 0 | 0 / 0 | coordinator | **Catch-all.** Partly a system role |
| R_QA_ENGINEER | INIHOME QA engineer | INIHOME | 12 / 0 | 21 / 0 | 8 / 0 | 5 / 0 | quality_checker | Assumed, close match |
| R_SITE_ENGINEER | Site engineer / supervisor | INIHOME | 0 / 0 | 4 / 0 | 1 / 0 | 0 / 0 | labour | **Uncertain.** No tasks by default. The workbook files it under INIHOME staff, the map puts it with labour; coordinator may be more correct |
| R_ARCHITECT | Architect (incl. INIHOME 2D / 3D design modules) | PROFESSIONAL | 16 / 0 | 22 / 0 | 1 / 0 | 0 / 0 | architect | Direct |
| R_STRUCTURAL_ENGINEER | Structural Engineer | PROFESSIONAL | 2 / 2 | 13 / 5 | 5 / 0 | 1 / 0 | architect | **Uncertain.** A different profession, grouped with the architect because the apps have one design role |
| R_MEP_DESIGNER | MEP designer | PROFESSIONAL | 1 / 0 | 2 / 0 | 0 / 0 | 0 / 0 | architect | **Uncertain.** Same reason |
| R_SURVEYOR | Licensed surveyor | PROFESSIONAL | 1 / 1 | 1 / 3 | 0 / 0 | 0 / 0 | architect | **Uncertain.** Same reason |
| R_CONTRACTOR | Contractor (incl. licensed electrician, plumber) | VENDOR | 27 / 0 | 34 / 0 | 1 / 0 | 1 / 0 | labour | Assumed. The app's "labour" is a worker; the workbook's contractor is a firm that also covers trades. Largest partner group: 27 tasks |
| R_VENDOR | Material / service vendor | VENDOR | 0 / 0 | 4 / 0 | 0 / 0 | 0 / 0 | vendor | Direct, but no tasks by default. A vendor's queue is empty in integrated mode |
| R_TEST_LAB | Testing laboratory | VENDOR | 0 / 0 | 2 / 0 | 0 / 0 | 0 / 0 | quality_checker | **Uncertain.** No tasks by default. An outside lab is not an INIHOME quality checker |
| R_SELLER | Seller / builder-developer (counterparty) | COUNTERPARTY | 0 / 11 | 0 / 32 | 0 / 4 | 0 / 1 | coordinator | **Catch-all.** The other side of the sale. Neither app is meant for them |
| R_ASSOCIATION | Owners' association / society | COUNTERPARTY | 0 / 3 | 0 / 6 | 0 / 1 | 0 / 0 | coordinator | **Catch-all.** Outside party |
| R_LENDER | Bank / lender | FINANCIAL | 0 / 2 | 7 / 17 | 3 / 5 | 1 / 0 | coordinator | **Catch-all.** Outside party |
| R_BANK_VALUER | Bank technical valuer (empanelled engineer) | FINANCIAL | 0 / 1 | 0 / 1 | 0 / 0 | 0 / 0 | quality_checker | **Uncertain, likely wrong.** Works for the bank, not INIHOME. Coordinator catch-all would be safer |
| R_INSURER | Insurer | FINANCIAL | 0 / 0 | 1 / 0 | 0 / 0 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_GOVT_AUTHORITY | Government authority (CMDA / DTCP / local body / line agency) | GOVERNMENT | 1 / 0 | 10 / 13 | 8 / 3 | 0 / 0 | coordinator | **Catch-all.** Outside party |
| R_SUB_REGISTRAR | Sub-Registrar Office (Registration Department, TNREGINET) | GOVERNMENT | 0 / 2 | 0 / 16 | 0 / 3 | 0 / 0 | coordinator | **Catch-all.** Outside party |
| R_REVENUE_DEPT | Revenue Department (Tahsildar / VAO / Taluk survey) | GOVERNMENT | 0 / 0 | 0 / 8 | 0 / 2 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_RERA | TNRERA | GOVERNMENT | 0 / 0 | 0 / 1 | 0 / 0 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_FIRE_SERVICES | Tamil Nadu Fire & Rescue Services | GOVERNMENT | 0 / 0 | 0 / 2 | 0 / 0 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_ELECTRICAL_INSPECTORATE | Electrical Inspectorate, Government of Tamil Nadu | GOVERNMENT | 0 / 0 | 0 / 2 | 0 / 0 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_INCOME_TAX | Income Tax Department | GOVERNMENT | 0 / 0 | 0 / 6 | 0 / 1 | 0 / 0 | coordinator | No tasks by default. Outside party |
| R_UTILITY | Utility provider (TNPDCL / CMWSSB / local water body) | GOVERNMENT | 0 / 0 | 2 / 6 | 2 / 2 | 0 / 0 | coordinator | No tasks by default. Outside party |

Totals: 97 default tasks in NEWRES, 71 in PURCHASE; every task has exactly one `RESPONSIBLE` role.

## What follows from the table

1. **Where the tasks land today.**

   | Screen | NEWRES | PURCHASE |
   | --- | --- | --- |
   | customer | 19 | 30 |
   | coordinator | 19 | 37 |
   | architect | 20 | 3 |
   | labour | 27 | 0 |
   | quality_checker | 12 | 1 |
   | vendor | 0 | 0 |

   For a home purchase the Partner app is in effect a coordinator tool: 37 of 41 non-customer tasks fall to the coordinator, and all 37 belong to roles the apps do not have (legal panel 19, seller 11, association 3, lender 2, registrar 2).

2. **Outside parties.** 13 of the 27 roles are counterparties, banks or government bodies. Their tasks are things a person at INIHOME or the customer records on their behalf. Who records them is a product decision. The catch-all assumes the coordinator; the workbook does not say so.

3. **Only the default role is used.** A task with one `RESPONSIBLE`, several `SUPPORTING` and an `APPROVER` role appears on one screen only. The service's `/todo` returns all role ids of a task (`role_ids`) but not their assignment type, so the apps cannot tell a supporter from an approver.

4. **The workbook has its own per-workflow role names** (`workflow_role_map`: 18 codes for NEWRES such as CUS, PM, ARC, CTR; 17 for PURCHASE). They are not used by the apps and are a better base for real roles than the six app roles.

## Questions for the product owner

1. Is the app's "coordinator" the workbook's INIHOME Project Manager?
2. Who records tasks of outside parties (seller, bank, registrar, government)? Coordinator, customer, or legal?
3. Does legal get its own role in the Partner app? It carries 19 purchase tasks.
4. Should structural engineer, MEP designer and surveyor be separate partner roles rather than "architect"?
5. Is "labour" the contractor, or a worker under a contractor?
6. Bank valuer and test lab under `quality_checker`: keep, or move to the coordinator?
7. Should supporting roles also see a task (read-only)?

## What I would change now if asked, and what I would not

- Low-risk and reversible, on request: move `R_BANK_VALUER`, `R_TEST_LAB` and `R_SITE_ENGINEER` to the coordinator catch-all, since those three are the least defensible. None has changed yet.
- Not without a decision: adding roles to the apps, showing tasks to supporting roles, or treating any of this as access control.

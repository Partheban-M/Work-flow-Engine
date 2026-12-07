# Backend fix proposal: WAIVE on hard-stop gates, and version sorting

Status: **proposal only. No backend file in this repository was changed.**
For: the backend owner. Prepared from the integration branch (`integration/mobile-frontend-backend`, backend at `c024a98`).

Everything below was checked on a copy of the backend exported with `git archive HEAD` into a temporary folder outside the repository, using Python 3.11 (the project asks for 3.13, which is not installed on this machine). `ruff` and `mypy` are not installed here, so lint and type checks were **not** run.

Files in `proposed-backend-fixes/`:

| File | What it is |
| --- | --- |
| `waive-option-b-narrow.patch` | WAIVE fix, recommended variant |
| `waive-option-a-strict.patch` | WAIVE fix, stricter variant |
| `version-sort.patch` | version sorting fix |
| `test_proposed_fixes.py.txt` | 9 regression tests (rename to `tests/test_proposed_fixes.py` to use) |

All three patches apply cleanly to `c024a98` (`git apply --check`).

## 1. WAIVE on a hard-stop gate

### What happens today

`workflow_engine/core/state_machine.py`:

- `_do_skip` calls `_require_unlocked` and rejects ABSOLUTE hard-stop gates.
- `_do_waive` does neither. It only checks the status and that a waiver was granted.
- `allowed_actions` offers WAIVE on a locked task (`if can_waive:` has no `not locked`).

Result: a gate task whose own prerequisites are not done can be waived. It becomes `WAIVED`, which counts as done, so the tasks behind it unlock while the work before it is still open.

Reproduced in the core on the real workbook, right after `initialize_workflow`:

| Workflow | Gate | State | Waiver role | SKIP | WAIVE |
| --- | --- | --- | --- | --- | --- |
| WF_TN_NEWRES 1.1.0 | C03.09 | NOT_STARTED, locked | R_CUSTOMER | refused | **succeeds** |
| WF_TN_PURCHASE 1.0.0 | P03.04 | NOT_STARTED, locked | R_LEGAL | refused | **succeeds** |

### How far it reaches

- **Not reachable over HTTP today.** `POST /instances/{id}/actions` answers 403 `WAIVER_APPROVALS_NOT_ACCEPTED` for any request carrying `waiver_approvals`, and WAIVE needs them. The apps cannot trigger it. It becomes reachable the day waiver approvals are accepted (that is, when authentication lands), or for any code that calls `apply_action` directly.
- **ABSOLUTE gates:** `_do_waive` has no ABSOLUTE check. In the current workbook every ABSOLUTE stop has `waiver_allowed = False`, so this cannot happen with today's data. It would with one wrong workbook cell. Latent.
- 21 gates are waivable in the workbook (14 in NEWRES, 7 in PURCHASE). All are affected while locked.

### One thing the owner must decide first

Three existing tests assert that a locked task **can** be waived, with the comment "WITH_WAIVER: waiver may be pre-approved":

- `tests/test_core_state_machine.py::TestHelpers::test_allowed_actions`
- `tests/test_core_state_machine.py::TestSkipAndWaiveRunOutcomeRules::test_waive_runs_pass_rules`
- `tests/test_core_todo_projector.py::TestAllowedActions::test_actions_by_status_and_spec[C01.07-NOT_STARTED-LOCKED-...]`

All three use tasks with `skip_policy = WITH_WAIVER` in the synthetic test fixture. So pre-approving a waiver on a locked task looks **deliberate for the skip-policy path**. Whether it was also meant for hard-stop gates is not stated anywhere I could find. The real workbook has no `WITH_WAIVER` task at all; every waivable task there is a hard-stop gate.

### Option B, narrow (recommended)

Keep pre-approval for `skip_policy = WITH_WAIVER`. Require the task to be unlocked when the waiver rests on a hard stop. Reject ABSOLUTE gates always.

- `_do_waive`: reject ABSOLUTE gates (shared helper with `_do_skip`); if the skip policy does not already permit the waiver, call `_require_unlocked`.
- `allowed_actions`: offer WAIVE on a locked task only for `WITH_WAIVER`; never for an ABSOLUTE gate.
- Result on the scratch copy: **932 passed** (923 existing + 9 new). No existing test changes.
- Why I recommend it: it closes both reproduced cases and the latent ABSOLUTE case without overturning behaviour the existing tests pin.

### Option A, strict

WAIVE always requires an unlocked task, same as SKIP.

- Result on the scratch copy: **929 passed, 3 failed**. The 3 failures are the tests listed above; they would have to be rewritten, which means dropping "waiver may be pre-approved".
- Choose this if pre-approving a waiver on a locked task was never intended.

### Not proposed

- No change to who may waive (`hard_stop_waiver_roles`) and no change to the 403 on `waiver_approvals`. Those depend on authentication.
- Remediation tasks stay exempt from `_require_unlocked`, as they are for every other action.

## 2. Version sorting

### What happens today

`workflow_engine/api/service.py`, `_version_key`, splits the version on `.` and `-` and turns numeric parts into `int`, leaving the rest as `str`. Two versions that differ in kind at the same position cannot be compared.

| Versions loaded for one workflow | Today | Expected |
| --- | --- | --- |
| `1.2.0`, `1.2.beta` | `TypeError` | `1.2.0` |
| `draft`, `1.0.0` | `TypeError` | `1.0.0` |
| `1.2.0`, `1.2.0-rc1` | picks `1.2.0-rc1` (no error, wrong) | `1.2.0` |
| `1.9.0`, `1.10.0` | `1.10.0` | `1.10.0` |

The third row is a second defect found while testing: a pre-release silently wins over its own release, because the longer tuple sorts higher.

Reach: `definition(workflow_id)` without a version, so `POST /instances` without `workflow_version`. The `TypeError` is not mapped to an HTTP error, so it would surface as a 500. Today's workbook has one version per workflow, so nothing fails yet. It only needs equal `effective_from` dates and two such versions.

### Proposed fix

Each dotted part becomes a typed triple, `(1, number, "")` or `(0, 0, text)`, so a number and a word never meet in a comparison. The part before the first `-` is the core version; a version without a suffix sorts above the same core with one.

Order after the fix: `1.10.0 > 1.9.0 > 1.9.0-rc2 > 1.9.0-rc1`; `1.2.0 > 1.2.beta`; `2.0.1 > 2.0 > 1.99`; `1.0.0 > draft`. `effective_from` still decides first, unchanged.

Decisions for the owner:

- **Pre-release below release.** This follows semantic versioning but changes today's (accidental) result for `1.2.0` vs `1.2.0-rc1`.
- **Text parts compare as text**, so `rc10` sorts below `rc9`. Use `rc.10` if that matters, or say so and I will split digits out.
- Alternative: reject non-numeric versions when the workbook loads. Stricter, but it is a loader change and may refuse workbooks that load today.

The existing test `test_latest_version_selected_semantically` still passes.

## 3. Tests

`test_proposed_fixes.py.txt`, 9 cases:

- WAIVE refused on locked C03.09 and P03.04, and not offered by `allowed_actions` (2)
- WAIVE refused on an ABSOLUTE gate wrongly marked waivable (1)
- Latest version chosen for six version sets, including the four in the table above (6)

On the unpatched backend: 6 fail, 3 pass. With either WAIVE option plus the version patch: 9 pass.

## 4. To apply (backend owner, on a backend branch)

```
git apply docs/integration/proposed-backend-fixes/waive-option-b-narrow.patch
git apply docs/integration/proposed-backend-fixes/version-sort.patch
copy docs\integration\proposed-backend-fixes\test_proposed_fixes.py.txt tests\test_proposed_fixes.py
python -m pytest -q
ruff check . && ruff format --check . && mypy workflow_engine
```

The frontend needs no change for either fix: it never sends WAIVE and always reads the version from the service.

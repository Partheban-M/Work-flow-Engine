# Proposed backend fixes (NOT APPLIED)

These files are proposals for the backend owner. **None of them has been applied to `workflow_engine/` or `tests/`.** The backend on this branch is identical to `fix/backend-review-findings`.

Read `../backend-fix-proposal.md` first. Apply only after the backend owner has chosen an option.

| File | Purpose |
| --- | --- |
| `waive-option-b-narrow.patch` | WAIVE fix, recommended variant |
| `waive-option-a-strict.patch` | WAIVE fix, stricter variant (three existing tests must be rewritten) |
| `version-sort.patch` | version sorting fix |
| `test_proposed_fixes.py.txt` | regression tests; kept as `.txt` so pytest does not collect them here |

Use one WAIVE option, not both.

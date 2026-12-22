# Nightshift morning report

Generated: 2026-12-22T18:13:09.998706+00:00

## Counts

| Status | Count |
| --- | ---: |
| queued | 3 |
| attempted | 0 |
| tests_run | 0 |
| pr_opened | 0 |
| verified | 20 |
| merged | 0 |
| failed | 1 |
| rejected | 0 |

## Needs a human

| Status | Issue | Repo | File:line | Rule | Message | Reason | Next action |
| --- | --- | --- | --- | --- | --- | --- | --- |
| failed | AaKEAEwht2AyMdm2-5Qy | johnsonjr/requests | tests/test_utils.py:225 | python:S8992 | Remove the "params" argument or set "autouse" to False. | Failed verifier checks: tests_pass | Inspect the cause and preserved evidence. No automatic retry. |
| verified | AaKEAFKVghmwaT_p1Sz1 | johnsonjr/click | src/click/core.py:3942 | pythonbugs:S2583 | Fix this condition that always evaluates to false. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFKzghmwaT_p1Sz3 | johnsonjr/click | .github/workflows/nightly.yaml:64 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFKzghmwaT_p1Sz4 | johnsonjr/click | .github/workflows/nightly.yaml:64 | githubactions:S8544 | Using dependencies without locking resolved versions is security-sensitive. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFKzghmwaT_p1Sz5 | johnsonjr/click | .github/workflows/nightly.yaml:67 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFKzghmwaT_p1Sz6 | johnsonjr/click | .github/workflows/nightly.yaml:67 | githubactions:S8544 | Using dependencies without locking resolved versions is security-sensitive. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFKzghmwaT_p1Sz2 | johnsonjr/click | .github/workflows/nightly.yaml:41 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFK2ghmwaT_p1Sz9 | johnsonjr/click | .github/workflows/pre-commit.yaml:27 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFK1ghmwaT_p1Sz7 | johnsonjr/click | .github/workflows/tests.yaml:39 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFK1ghmwaT_p1Sz8 | johnsonjr/click | .github/workflows/tests.yaml:59 | githubactions:S8541 | Omitting "--no-build" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFK3ghmwaT_p1Sz- | johnsonjr/click | .devcontainer/on-create-command.sh:5 | shell:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFK3ghmwaT_p1Sz_ | johnsonjr/click | .devcontainer/on-create-command.sh:6 | shell:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAFJ-ghmwaT_p1Sz0 | johnsonjr/click | src/click/testing.py:100 | python:S9152 | Cleanup after this "yield" may be skipped on early exit. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEu5t2AyMdm2-5Qn | johnsonjr/requests | .github/workflows/lint.yml:23 | githubactions:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEwlt2AyMdm2-5Qz | johnsonjr/requests | pyproject.toml | text:S8565 | Dependency versions are not predictable if the lock file (uv.lock, poetry.lock, pdm.lock, pylock.toml or a fully pinned requirements.txt) is missing. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEu8t2AyMdm2-5Qp | johnsonjr/requests | .github/workflows/typecheck.yml:28 | githubactions:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEu8t2AyMdm2-5Qq | johnsonjr/requests | .github/workflows/typecheck.yml:29 | githubactions:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEu8t2AyMdm2-5Qr | johnsonjr/requests | .github/workflows/typecheck.yml:29 | githubactions:S8544 | Using dependencies without locking resolved versions is security-sensitive. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEu7t2AyMdm2-5Qo | johnsonjr/requests | .github/workflows/publish.yml:36 | githubactions:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEtkt2AyMdm2-5Ql | johnsonjr/requests | .github/workflows/run-tests.yml:80 | githubactions:S8541 | Omitting "--only-binary :all:" can lead to the execution of setup scripts. Make sure it is safe here. |  | Review local evidence and confirm PR/gate state. |
| verified | AaKEAEtkt2AyMdm2-5Qm | johnsonjr/requests | .github/workflows/run-tests.yml:80 | githubactions:S8544 | Using dependencies without locking resolved versions is security-sensitive. |  | Review local evidence and confirm PR/gate state. |

## Done

None

## Still queued

| Issue | Repo | File:line | Rule | Message |
| --- | --- | --- | --- | --- |
| AaKEAEwEt2AyMdm2-5Qw | johnsonjr/requests | tests/test_requests.py:1385 | python:S5863 | Replace this assertion to not have the same actual and expected expression. |
| AaKEAEwEt2AyMdm2-5Qx | johnsonjr/requests | tests/test_requests.py:1401 | python:S5863 | Replace this assertion to not have the same actual and expected expression. |
| AaKEAEwEt2AyMdm2-5Qv | johnsonjr/requests | tests/test_requests.py:1369 | python:S5863 | Replace this assertion to not have the same actual and expected expression. |

## Rejected

None

## Verifier evidence

| Issue | Repo | File | Passed | Baseline | Failed checks |
| --- | --- | --- | ---: | ---: | --- |
| AaKEAEtkt2AyMdm2-5Ql | johnsonjr/requests | .github/workflows/run-tests.yml | 619 | 619 | none |
| AaKEAEtkt2AyMdm2-5Qm | johnsonjr/requests | .github/workflows/run-tests.yml | 619 | 619 | none |
| AaKEAEu5t2AyMdm2-5Qn | johnsonjr/requests | .github/workflows/lint.yml | 619 | 619 | none |
| AaKEAEu7t2AyMdm2-5Qo | johnsonjr/requests | .github/workflows/publish.yml | 619 | 619 | none |
| AaKEAEu8t2AyMdm2-5Qp | johnsonjr/requests | .github/workflows/typecheck.yml | 619 | 619 | none |
| AaKEAEu8t2AyMdm2-5Qq | johnsonjr/requests | .github/workflows/typecheck.yml | 619 | 619 | none |
| AaKEAEu8t2AyMdm2-5Qr | johnsonjr/requests | .github/workflows/typecheck.yml | 619 | 619 | none |
| AaKEAEwht2AyMdm2-5Qy | johnsonjr/requests | tests/test_utils.py | 603 | 619 | tests_pass |
| AaKEAEwlt2AyMdm2-5Qz | johnsonjr/requests | pyproject.toml | 619 | 619 | none |
| AaKEAFJ-ghmwaT_p1Sz0 | johnsonjr/click | src/click/testing.py | 2681 | 2681 | none |
| AaKEAFK1ghmwaT_p1Sz7 | johnsonjr/click | .github/workflows/tests.yaml | 2681 | 2681 | none |
| AaKEAFK1ghmwaT_p1Sz8 | johnsonjr/click | .github/workflows/tests.yaml | 2681 | 2681 | none |
| AaKEAFK2ghmwaT_p1Sz9 | johnsonjr/click | .github/workflows/pre-commit.yaml | 2681 | 2681 | none |
| AaKEAFK3ghmwaT_p1Sz- | johnsonjr/click | .devcontainer/on-create-command.sh | 2681 | 2681 | none |
| AaKEAFK3ghmwaT_p1Sz_ | johnsonjr/click | .devcontainer/on-create-command.sh | 2681 | 2681 | none |
| AaKEAFKVghmwaT_p1Sz1 | johnsonjr/click | src/click/core.py | 2681 | 2681 | none |
| AaKEAFKzghmwaT_p1Sz2 | johnsonjr/click | .github/workflows/nightly.yaml | 2681 | 2681 | none |
| AaKEAFKzghmwaT_p1Sz3 | johnsonjr/click | .github/workflows/nightly.yaml | 2681 | 2681 | none |
| AaKEAFKzghmwaT_p1Sz4 | johnsonjr/click | .github/workflows/nightly.yaml | 2681 | 2681 | none |
| AaKEAFKzghmwaT_p1Sz5 | johnsonjr/click | .github/workflows/nightly.yaml | 2681 | 2681 | none |
| AaKEAFKzghmwaT_p1Sz6 | johnsonjr/click | .github/workflows/nightly.yaml | 2681 | 2681 | none |

## Trust ledger and Verifier scorecard

Items: 24. Verifier accepted: 20. Not accepted (failed/rejected): 1. Acceptance rate: 95%. Verdict files: 21.

### Status counts

| Status | Count |
| --- | --- |
| queued | 3 |
| attempted | 0 |
| tests_run | 0 |
| pr_opened | 0 |
| verified | 20 |
| merged | 0 |
| failed | 1 |
| rejected | 0 |

### By project

| Project | Statuses |
| --- | --- |
| johnsonjr/click | verified 12 |
| johnsonjr/requests | queued 3, verified 8, failed 1 |

### By Fixer backend

| Backend | Items |
| --- | --- |
| not recorded | 21 |

### Failure and rejection reasons

| Issue | Status | Reason |
| --- | --- | --- |
| AaKEAEwht2AyMdm2-5Qy | failed | failed checks: tests_pass |

### Trust ledger

| Issue | Project | Status | Backend | Branch | Tests passed/baseline | Failed checks |
| --- | --- | --- | --- | --- | --- | --- |
| AaKEAEtkt2AyMdm2-5Ql | johnsonjr/requests | verified | not recorded | crew/AaKEAEtkt2AyMdm2-5Ql | 619 / 619 | none |
| AaKEAEtkt2AyMdm2-5Qm | johnsonjr/requests | verified | not recorded | crew/AaKEAEtkt2AyMdm2-5Qm | 619 / 619 | none |
| AaKEAEu5t2AyMdm2-5Qn | johnsonjr/requests | verified | not recorded | crew/AaKEAEu5t2AyMdm2-5Qn | 619 / 619 | none |
| AaKEAEu7t2AyMdm2-5Qo | johnsonjr/requests | verified | not recorded | crew/AaKEAEu7t2AyMdm2-5Qo | 619 / 619 | none |
| AaKEAEu8t2AyMdm2-5Qp | johnsonjr/requests | verified | not recorded | crew/AaKEAEu8t2AyMdm2-5Qp | 619 / 619 | none |
| AaKEAEu8t2AyMdm2-5Qq | johnsonjr/requests | verified | not recorded | crew/AaKEAEu8t2AyMdm2-5Qq | 619 / 619 | none |
| AaKEAEu8t2AyMdm2-5Qr | johnsonjr/requests | verified | not recorded | crew/AaKEAEu8t2AyMdm2-5Qr | 619 / 619 | none |
| AaKEAEwEt2AyMdm2-5Qv | johnsonjr/requests | queued | not recorded | crew/AaKEAEwEt2AyMdm2-5Qv | n/a | none |
| AaKEAEwEt2AyMdm2-5Qw | johnsonjr/requests | queued | not recorded | crew/AaKEAEwEt2AyMdm2-5Qw | n/a | none |
| AaKEAEwEt2AyMdm2-5Qx | johnsonjr/requests | queued | not recorded | crew/AaKEAEwEt2AyMdm2-5Qx | n/a | none |
| AaKEAEwht2AyMdm2-5Qy | johnsonjr/requests | failed | not recorded | crew/AaKEAEwht2AyMdm2-5Qy | 603 / 619 | tests_pass |
| AaKEAEwlt2AyMdm2-5Qz | johnsonjr/requests | verified | not recorded | crew/AaKEAEwlt2AyMdm2-5Qz | 619 / 619 | none |
| AaKEAFJ-ghmwaT_p1Sz0 | johnsonjr/click | verified | not recorded | crew/AaKEAFJ-ghmwaT_p1Sz0 | 2681 / 2681 | none |
| AaKEAFK1ghmwaT_p1Sz7 | johnsonjr/click | verified | not recorded | crew/AaKEAFK1ghmwaT_p1Sz7 | 2681 / 2681 | none |
| AaKEAFK1ghmwaT_p1Sz8 | johnsonjr/click | verified | not recorded | crew/AaKEAFK1ghmwaT_p1Sz8 | 2681 / 2681 | none |
| AaKEAFK2ghmwaT_p1Sz9 | johnsonjr/click | verified | not recorded | crew/AaKEAFK2ghmwaT_p1Sz9 | 2681 / 2681 | none |
| AaKEAFK3ghmwaT_p1Sz- | johnsonjr/click | verified | not recorded | crew/AaKEAFK3ghmwaT_p1Sz- | 2681 / 2681 | none |
| AaKEAFK3ghmwaT_p1Sz_ | johnsonjr/click | verified | not recorded | crew/AaKEAFK3ghmwaT_p1Sz_ | 2681 / 2681 | none |
| AaKEAFKVghmwaT_p1Sz1 | johnsonjr/click | verified | not recorded | crew/AaKEAFKVghmwaT_p1Sz1 | 2681 / 2681 | none |
| AaKEAFKzghmwaT_p1Sz2 | johnsonjr/click | verified | not recorded | crew/AaKEAFKzghmwaT_p1Sz2 | 2681 / 2681 | none |
| AaKEAFKzghmwaT_p1Sz3 | johnsonjr/click | verified | not recorded | crew/AaKEAFKzghmwaT_p1Sz3 | 2681 / 2681 | none |
| AaKEAFKzghmwaT_p1Sz4 | johnsonjr/click | verified | not recorded | crew/AaKEAFKzghmwaT_p1Sz4 | 2681 / 2681 | none |
| AaKEAFKzghmwaT_p1Sz5 | johnsonjr/click | verified | not recorded | crew/AaKEAFKzghmwaT_p1Sz5 | 2681 / 2681 | none |
| AaKEAFKzghmwaT_p1Sz6 | johnsonjr/click | verified | not recorded | crew/AaKEAFKzghmwaT_p1Sz6 | 2681 / 2681 | none |


---
date: 2026-12-10
task: Fix live GitHub Actions integration boundaries discovered during initial smoke test on Issue #7
status: completed
model: Gemini 4 Neon (High)
issue: "#7, #8"
commit: 86f1272, f0f3a8e, fd81004, d4a3994
context_files:
  - tools/issue_acceptance/config.py
  - tools/issue_acceptance/github_api.py
  - tools/issue_acceptance/cli.py
  - tests/test_issue_acceptance.py
  - docs/issue-acceptance.md
---

# Prompt Record: Live Smoke-Test Integration Boundary Fixes

## Reproducible Prompt

Diagnose the failure in GitHub Actions run `48649542170` triggered by smoke-test Issue #7 on `ZS912719/Synthetic-Population` and implement the user-approved fixes while preserving least-privilege `contents: read` permissions:

1. Ignore empty-string GitHub Actions env vars (`""` when repository `vars.*` are unset) so `ISSUE_REVIEW_PUBLISHER_USER_ID` and `ISSUE_REVIEW_PUBLISHER_APP_ID` fall back to `.github/issue-acceptance/config.json`, and default empty `EVENT_ACTOR_TYPE` to `"User"`.
2. Support `merge_commit_sha` alongside `head.sha` when resolving and freshness-checking merged Pull Requests.
3. Preserve `contents: read` on `collect`: try `GET /repos/{owner}/{repo}/collaborators/{actor}/permission`, and when a read-only `GITHUB_TOKEN` receives HTTP 403, fall back to trusted server-side `author_association` (`OWNER`, `MEMBER`, `COLLABORATOR`) and `workflow_dispatch` (while still rejecting unverified bots and external `CONTRIBUTOR`/`NONE` users).

## Key Actions

1. Created tracking Issue #8 without default assignees and branched `fix/live-actions-integration` from updated `main` (`47a0479`).
2. Updated `tools/issue_acceptance/config.py`, `tools/issue_acceptance/github_api.py`, and `tools/issue_acceptance/cli.py` in three atomic single-responsibility commits.
3. Added regression test `test_13_unset_env_vars_merged_pr_sha_and_403_auth_fallback` in `tests/test_issue_acceptance.py`.
4. Documented the read-only `GITHUB_TOKEN` `author_association` fallback trade-off and merged PR SHA support in `docs/issue-acceptance.md`.

## Verified Outcomes

- Offline `python -m unittest discover -s tests -v` passed all 68 tests (`OK`) with `NO_PROXY=127.0.0.1,localhost`.
- Live smoke re-test on Issue #7 awaits merge of the fix PR into `main`.

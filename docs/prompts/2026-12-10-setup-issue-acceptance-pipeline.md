---
date: 2026-12-10
task: Set up github-issue-acceptance v0.2.0 pipeline for Synthetic-Population
status: completed
model: Gemini 4 Neon (High)
issue: "#1, #2, #3, #4, #5"
commit: 4808ef9, 493b640, de59abf, 86bfbfe, 976aca4, 6d56d90
context_files:
  - .gitignore
  - .github/ISSUE_TEMPLATE/acceptance-issue.yml
  - .github/issue-acceptance/config.json
  - .github/issue-acceptance/review-report.md
  - .github/issue-acceptance/review-request.md
  - .github/workflows/issue-acceptance.yml
  - tools/issue_acceptance/cli.py
  - tools/issue_acceptance/config.py
  - tools/issue_acceptance/github_api.py
  - tools/issue_acceptance/guardrails.py
  - tools/issue_acceptance/parser.py
  - tools/issue_acceptance/provider.py
  - tools/issue_acceptance/sanitizer.py
  - tools/issue_acceptance/test_runner.py
  - tests/test_issue_acceptance.py
  - docs/issue-acceptance.md
  - README.md
---

# Prompt Record: Issue Acceptance Pipeline Setup

## Reproducible Prompt

Apply `ai-check-issue` (`github-issue-acceptance` v0.2.0) to `ZS912719/Synthetic-Population` to observe user experience under the following user-confirmed operating policy:

- Sync `ai-check-issue` locally with `origin/main` (v0.2.0) before setup.
- Enable GitHub Issues on `ZS912719/Synthetic-Population`, protect `main` (PRs + `unittest` status check, `enforce_admins: false`), and create unassigned single-responsibility Issues.
- Gate paid model calls and authorized test execution on collaborators with repository write permission (`admin`, `maintain`, `write`); external contributors wait silently without comments (`silent_wait`); coalesce rapid per-Issue updates (`cancel-in-progress: true`).
- Use DeepSeek `deepseek-v4.1-flash` (`DEEPSEEK_API_KEY`, `https://api.deepseek.com/chat/completions`) with <= 1 primary call + <= 1 retry, 60s timeout, <= 24k input / 4k output tokens, <= $0.10/review, and <= $1.00/UTC-day hard limit.
- Maintain one bot summary comment per Issue; enable `completed` auto-closure only with verified maintainer approval bound to both `criteria_digest` and `test_plan_digest`; never auto-close duplicates.
- Verify offline via `unittest` first, open a PR into `main`, and defer live smoke execution until `DEEPSEEK_API_KEY` is configured and the PR is merged.

## Key Actions

1. Enabled GitHub Issues, updated repository description, configured `main` branch protection, and created single-responsibility Issues #1-#5 without default assignees.
2. Added `.github/ISSUE_TEMPLATE/acceptance-issue.yml`, `.github/issue-acceptance/` templates and `config.json`, and updated `.gitignore` for `PROJECT_PROGRESS.local.md` and `.specstory/history/`.
3. Implemented pure-stdlib Python 3.12 engine under `tools/issue_acceptance/` enforcing randomized nonce isolation, verified publisher identity + marker checks, Open+Closed duplicate checks, dual-digest approvals, trusted test registry execution, DeepSeek endpoint/budget controls, and fail-closed output guardrails.
4. Added isolated 4-job workflow `.github/workflows/issue-acceptance.yml` with `cache-mode: none` and global `review` job concurrency serialization.
5. Added offline behavioral and security test suite `tests/test_issue_acceptance.py` and documented operation and trade-offs in `docs/issue-acceptance.md` and `README.md`.

## Verified Outcomes

- Offline `python -m unittest discover -s tests -v` passed all 67 tests (55 existing repository tests + 12 offline acceptance/security test cases) with `NO_PROXY=127.0.0.1,localhost`.
- Live GitHub Actions execution and live DeepSeek smoke check remain pending repository secret `DEEPSEEK_API_KEY` configuration and PR merge into `main`.

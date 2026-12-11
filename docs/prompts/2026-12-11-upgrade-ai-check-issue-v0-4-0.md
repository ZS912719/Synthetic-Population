---
date: 2026-12-11
task: Upgrade Synthetic-Population from ai-check-issue v0.2.0 to v0.4.0 reusable workflow and add fail-closed PR duplicate gate
status: completed
model: Gemini 4 Neon (High)
issue: "#14, #15, #16, #17"
commit: feat/upgrade-ai-check-issue-v0-4-0 (d85ee5a, 3d6c451, de985a6, plus doc commit)
context_files:
  - .github/workflows/issue-acceptance.yml
  - .github/workflows/pr-duplicate-gate.yml
  - .github/issue-acceptance/config.json
  - .github/issue-acceptance/test-registry.json
  - .github/issue-acceptance/review-report.md
  - .github/issue-acceptance/review-request.md
  - .github/issue-acceptance/pr-gate-report.md
  - tools/pr_duplicate_gate/cli.py
  - tests/test_issue_acceptance_config.py
  - tests/test_pr_duplicate_gate.py
  - README.md
  - docs/issue-acceptance.md
---

# Prompt Record: Upgrade to `ai-check-issue` v0.4.0 and Add PR Duplicate Gate

## Reproducible Prompt

Re-configure `ZS912719/Synthetic-Population` against `ZS912719/ai-check-issue` `v0.4.0` (`0e687a2d96760048a808282201f6d43e8cc58c34`) under the maintainer's confirmed operating boundaries:

1. Verify repository `admin` permission and preserve existing `main` branch protection (`unittest`, 1 approving review, no force pushes, no deletions); wire `pr-duplicate-gate` additively onto `main` only after the bootstrap PR merges.
2. Migrate Issue acceptance to the SHA-pinned reusable workflow (`issue-acceptance-reusable.yml@0e687a2d96760048a808282201f6d43e8cc58c34`), move allowed test commands into `.github/issue-acceptance/test-registry.json`, upgrade `config.json` and templates to `0.4.0`, keep `auto_close_completed: true`, `auto_close_not_planned: false`, `auto_close_duplicates: false`, `deepseek-flash` Thinking Mode (`max_output_tokens: 8192`), and `$1.00`/UTC-day budget, and remove redundant `tools/issue_acceptance/` + `tests/test_issue_acceptance.py`.
3. Implement a pure Python 3.12 stdlib fail-closed PR duplicate-functionality merge gate (`tools/pr_duplicate_gate/` + `.github/workflows/pr-duplicate-gate.yml`) with a 90-day / 100-merged-PR window, Open PRs and Open/Closed Issues corpus, randomized nonce envelopes, paginated UTC-day budget ledger, same-repo non-self `head_sha`-bound citation verification, and Fork PR `maintainer_dispatch` isolation.
4. Add offline behavioral and configuration test suites (`tests/test_issue_acceptance_config.py`, `tests/test_pr_duplicate_gate.py`), update `README.md` and `docs/issue-acceptance.md` (relative paths only), open single-responsibility Issues assigned to `@ZS912719`, and open a reviewable PR with explicit pre-merge assumptions/trade-offs disclosure.

## Key Actions

1. Verified remote sync (`07a04a8` on `Synthetic-Population`, `0e687a2` on `ai-check-issue`), `admin` permission, and existing `main` branch protection.
2. Created single-responsibility GitHub Issues `#14`, `#15`, `#16`, and `#17` assigned to `@ZS912719`.
3. Migrated `.github/workflows/issue-acceptance.yml`, `.github/issue-acceptance/config.json`, `test-registry.json`, and templates, and removed legacy `tools/issue_acceptance/` and `tests/test_issue_acceptance.py` (`d85ee5a`).
4. Implemented `tools/pr_duplicate_gate/` (6 modules) and `.github/workflows/pr-duplicate-gate.yml` checking out `ref: main` only (`3d6c451`).
5. Added `tests/test_issue_acceptance_config.py` and `tests/test_pr_duplicate_gate.py` (`de985a6`), and verified all 70 offline unit tests pass.
6. Updated `README.md`, `docs/issue-acceptance.md`, this prompt record, and git-ignored `PROJECT_PROGRESS.local.md`.

## Verified Outcomes

- `python -m unittest discover -s tests -v` (with `NO_PROXY=127.0.0.1,localhost`): all 70 tests passed (`OK`), covering existing `Synthetic-Population` modules plus v0.4.0 config/pinning and 10 offline PR duplicate-gate behavioral/security regressions (zero network or paid calls).
- Post-merge activation (additive `main` branch protection wiring for `pr-duplicate-gate` and a live DeepSeek smoke test on a dedicated new Issue) remains pending PR review and merge into `main`.

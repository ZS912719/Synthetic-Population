# GitHub Issue Acceptance Review Pipeline

This repository uses an automated GitHub Actions pipeline based on `github-issue-acceptance` (`v0.2.0`) to review all Issues and non-bot follow-up comments, run Issue-authorized offline tests, detect Open+Closed duplicates, verify commits against numbered acceptance criteria (`AC-*`), and publish deterministic summary reviews.

## Architecture

```mermaid
flowchart LR
    E[Issue / Comment / Dispatch] --> C[collect: Gate actor, load history, wrap nonces]
    C -->|External non-write actor| SW[Silent wait: zero comments, zero tests, zero paid calls]
    C -->|Resolved SHA + approved test plan| T[run_authorized_tests: isolated, cache-mode none]
    C -->|Commitless or clarification| R[review: DeepSeek deepseek-flash JSON only]
    T --> R
    R --> P[publish: Freshness check, guardrails, template render]
    P -->|Guarded out_of_scope| SK[Silent skip on GitHub - Actions log only]
    P -->|Guardrail fail| RO[Fail closed: static rejected_output alert]
    P -->|Duplicate found| DC[Comment canonical URL and leave open]
    P -->|Pass + paired digest approvals + green tests| CL[Upsert summary comment and close as completed]
    P -->|Otherwise| OP[Upsert summary comment and leave open]
```

## Technology Choices and Rationale

- **Pure Python 3.12 stdlib (`tools/issue_acceptance/`):** Matches `pyproject.toml` (`dependencies = []`), avoiding third-party runtime packages in trusted collector/publisher jobs.
- **Four-job GitHub Actions isolation (`.github/workflows/issue-acceptance.yml`):** Separates `collect`, `run_authorized_tests`, `review`, and `publish` at the job boundary so candidate code never receives `DEEPSEEK_API_KEY` or `issues: write`, and the workflow never grants `contents: write` or `pull-requests: write`.
- **Platform cache isolation (`cache-mode: none`):** Declared at workflow top level and on `run_authorized_tests`, alongside disabled setup-action caching and `PIP_NO_CACHE_DIR=1` / `UV_NO_CACHE=1`, so candidate code cannot write shared Actions caches.
- **Deterministic policy gate over model JSON:** The model emits schema-validated JSON; deterministic Python code enforces endpoint allowlisting, budget caps, grounding, HTML/image/URL/slash-command/closing-keyword rejection, template escaping, duplicate comment-only handling, and `completed` auto-closure.

## Operating Policy Summary

- **Event scope:** All `issues` (`opened`, `edited`, `reopened`), all non-PR `issue_comment` (`created`, `edited`), and `workflow_dispatch` (`issue_number`, optional `force_rereview`).
- **Actor gate & external contributors:** Collaborators with `admin`, `maintain`, or `write` permission (plus any allowlisted implementation bots in `.github/issue-acceptance/config.json`) trigger reviews. External contributors without write permission trigger `silent_wait` (zero GitHub comments, zero model calls, zero test runs). Because `collect` keeps least-privilege `contents: read` (without `contents: write`), `/repos/{owner}/{repo}/collaborators/{actor}/permission` may return HTTP 403 for the default `GITHUB_TOKEN`; in that case the engine falls back to GitHub's trusted `author_association` (`OWNER`, `MEMBER`, `COLLABORATOR`) and `workflow_dispatch` (which GitHub gates on write access).
- **Merged PR SHA support:** Delivery resolution and freshness checks accept either a PR's `head.sha` or (when merged) its `merge_commit_sha`.
- **Concurrency & coalescing:** Rapid updates on the same Issue coalesce to the latest state (`cancel-in-progress: true`). Paid `review` jobs serialize globally under `issue-acceptance-review-budget` (`cancel-in-progress: false`).
- **Comment mode:** Single bot summary comment updated in place (`comment_mode: single_summary`), recognized only when **both** the `<!-- issue-acceptance-review:key=... -->` marker and verified GitHub bot identity metadata (`github-actions[bot]`, user ID `41898282`, actor type `Bot`, or configured App ID) match.
- **Duplicate handling:** Checks up to 200 Open+Closed Issues across 4 pages, verifies any cited canonical Issue exists in `ZS912719/Synthetic-Population` (non-self, non-circular), comments the original Issue URL(s), and **never auto-closes duplicates**.

## Untrusted Data Isolation and Guardrails

- Every untrusted field (Issue title/body, comments, Open+Closed history, PR body, commit messages, diffs, and test logs) is stripped of HTML comments/control characters and wrapped in per-run randomized nonce delimiters (`<<<UNTRUSTED_DATA_<nonce>:<field>>>>`).
- `out_of_scope` silent skipping on GitHub (logging only to Actions) is allowed **only** when deterministic checks confirm no linked commits/PRs, no `AC-*` criteria, and no test-plan/delivery artifacts exist; otherwise `out_of_scope` fails closed as `rejected_output`.
- Publisher guardrails validate schema, field lengths (scanning full prose against all prohibited security patterns before soft-clamping benign prose to 800/500/300 chars and failing closed above 2x flood ceilings), grounded `AC-*`/SHA/file paths, flatten/escape table cells (`\n`, `|`, `#`, ```` ``` ````), and reject raw HTML, Markdown images, unverified URLs, forged bot markers, `@mentions`, line-leading `/slash` commands, and `Closes/Fixes/Resolves #N` keywords. Any failure discards all model text and posts a static `rejected_output` notice with the Actions run link.

## DeepSeek Configuration, Budget, and Kill Switch

- **Provider & model:** `deepseek` / `deepseek-flash` (official API model ID for DeepSeek-V4.1-Flash) via `https://api.deepseek.com/chat/completions` (`allowed_hosts: ["api.deepseek.com"]`, cross-host redirects blocked). Sending repository diffs, Issue bodies, and comments to DeepSeek is approved for authorized runs; secret values are never logged or sent to candidate tests. Non-2xx HTTP error details are secret-redacted before logging.
- **Required GitHub Secret:** Configure `DEEPSEEK_API_KEY` in Repository Settings -> Secrets and variables -> Actions.
- **Per-review & daily ceilings:** Max 1 primary call + max 1 transient retry, 60s timeout, <= 24,000 input tokens, <= 8,192 output tokens (shared with `deepseek-flash` default thinking/reasoning tokens), conservative `$0.10`/review, and `$1.00`/UTC-day hard ceiling (max 10 started `review` jobs per UTC day). Configure a hard account spending limit in the DeepSeek console as defense in depth.
- **Optional non-secret repo variables:** `ISSUE_REVIEW_MODEL`, `ISSUE_REVIEW_API_ENDPOINT`, `ISSUE_REVIEW_ALLOWED_HOSTS`, `ISSUE_REVIEW_AUTO_CLOSE_COMPLETED`, `ISSUE_REVIEW_PUBLISHER_APP_ID`, `ISSUE_REVIEW_PUBLISHER_USER_ID`, `ISSUE_REVIEW_PUBLISHER_LOGIN`.
- **Disable switch:** Set repository variable `ISSUE_REVIEW_DISABLED=true` to halt all automated collection, test runs, model calls, and comments immediately.

## Dual-Digest Maintainer Approval (`completed` Auto-Closure)

Automatic `completed` closure is enabled **only** when all required approved tests pass, all `AC-*` criteria have fresh evidence, the Issue is not a duplicate, the snapshot has not drifted, and a collaborator with write permission has posted a comment containing:

```text
approve-acceptance: criteria_digest=<64-hex-sha256> test_plan_digest=<64-hex-sha256>
```

Editing any acceptance criterion changes `criteria_digest` and immediately invalidates prior closure approval (even when `test_plan_digest` is unchanged), keeping the Issue open until renewed maintainer approval is posted. Self-written approval text in the Issue body, ordinary comments, and model verdicts grant zero approval.

## Explicit Assumptions and Trade-offs

- **Conservative daily budget ledger:** GitHub Actions lacks a shared external billing database; serializing `review` jobs and counting started `review` jobs in the current UTC day at `$0.10`/run prevents overspend across runs without external infrastructure, at the cost of counting failed/cancelled started review jobs conservatively toward the 10-run/day ceiling.
- **Bounded historical duplicate corpus:** Duplicate lookup inspects at most 200 recently updated Open+Closed Issues (4 pages of 50) and reports truncation status explicitly when exceeded.
- **Per-Issue coalescing:** Rapid edits/comments cancel superseded runs for the same Issue to reflect the latest state, meaning intermediate revisions are not reviewed individually.
- **Freshness window:** Re-fetching Issue/PR state immediately before publishing narrows race windows under GitHub API eventual consistency, though GitHub does not provide cross-resource atomic transactions.
- **Cache isolation vs. OS isolation:** `cache-mode: none` blocks Actions cache reads/writes across jobs; it does not by itself provide full OS/VM escape resistance against arbitrary candidate code, which is why only commands registered in `TRUSTED_TEST_REGISTRY` inside `tools/issue_acceptance/test_runner.py` can run.
- **Read-only `GITHUB_TOKEN` collaborator fallback:** On personal repositories, all `COLLABORATOR` accounts hold write access, so falling back to `author_association` (`OWNER`/`MEMBER`/`COLLABORATOR`) on HTTP 403 preserves strict `contents: read` isolation on `collect`. On GitHub Organization repositories that assign `read` or `triage` collaborator roles without write access, configure a narrow read-only PAT or GitHub App token with collaborator-permission read scope if stricter role distinction is required.

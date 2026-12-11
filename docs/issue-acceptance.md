# GitHub Issue Acceptance and PR Duplicate Gate Pipelines

This repository runs an automated GitHub Actions governance, Issue triage, acceptance re-review, and PR duplicate-functionality gate pipeline aligned with `ai-check-issue` `v0.4.0`:

- **Issue acceptance pipeline:** [.github/workflows/issue-acceptance.yml](.github/workflows/issue-acceptance.yml) invokes the SHA-pinned reusable workflow `ZS912719/ai-check-issue/.github/workflows/issue-acceptance-reusable.yml@0e687a2d96760048a808282201f6d43e8cc58c34`, backed by [.github/issue-acceptance/config.json](.github/issue-acceptance/config.json) and the trusted default-branch allowlist [.github/issue-acceptance/test-registry.json](.github/issue-acceptance/test-registry.json).
- **PR duplicate-functionality merge gate:** [.github/workflows/pr-duplicate-gate.yml](.github/workflows/pr-duplicate-gate.yml) runs the pure Python 3.12 stdlib engine in [tools/pr_duplicate_gate/cli.py](tools/pr_duplicate_gate/cli.py) and publishes the fail-closed `pr-duplicate-gate` Required Status Check alongside templated PR reports ([.github/issue-acceptance/pr-gate-report.md](.github/issue-acceptance/pr-gate-report.md)).

## Architecture

```mermaid
flowchart TD
    E[Issue / Comment / Dispatch] --> C[collect: Gate actor, load Open Milestones & history, wrap nonces]
    C -->|External non-write actor| SW[Silent wait: zero comments, zero tests, zero paid calls]
    C -->|Resolved SHA + approved test plan| T[run_authorized_tests: test-registry.json on main, cache-mode none]
    C -->|Commitless or clarification| R[review: DeepSeek deepseek-flash JSON only, billing_class ledger]
    T --> R
    R --> P[publish: Freshness check, full-raw security scan, soft clamp, render]
    P -->|Guarded out_of_scope| SK[Silent skip on GitHub - Actions log only]
    P -->|Guardrail fail| RO[Fail closed: static rejected_output alert]
    P -->|Duplicate found| DC[Comment verified canonical URL and leave open]
    P -->|Pass + paired digest approvals + green tests| CL[Upsert summary comment and close as completed]
    P -->|Otherwise| OP[Upsert summary comment with copyable approval snippet and leave open]

    PR[Pull request or maintainer dispatch] --> PRC[collect: Checkout main only, base..head diff + Open PRs + 90d/100 Merged PRs + Issues]
    PRC -->|Fork PR on pull_request / truncated corpus| PRB[Fail closed: pr-duplicate-gate blocks merge, zero paid calls]
    PRC -->|Ready| PRR[review: Isolated DeepSeek JSON check + paginated UTC-day budget ledger]
    PRR --> PRP[pr-duplicate-gate: Verify head_sha freshness, same-repo non-self citations & guardrails]
    PRP -->|Unique pass| PASS[Required Status Check PASSES + templated PR report]
    PRP -->|Duplicate / drift / unavailable / rejected| BLOCK[Required Status Check FAILS to block merge + PR stays open]
```

## Technology Choices and Rationale

- **SHA-pinned Reusable Workflow (`0e687a2d96760048a808282201f6d43e8cc58c34`):** Eliminates ~3,244 lines of duplicated Issue-review engine code from `Synthetic-Population` while pinning an immutable 40-character engine commit and reading `.github/issue-acceptance/test-registry.json` strictly from `main`.
- **Node 24-compatible Actions (`@v7` / `@v8`) & `cache-mode: none`:** Both pipelines enforce `cache-mode: none` at workflow and job scope, disable setup-action caching (`PIP_NO_CACHE_DIR=1`, `UV_NO_CACHE=1`), and isolate secrets strictly to `review` jobs.
- **Pure Python 3.12 stdlib PR gate (`tools/pr_duplicate_gate/`):** Matches `pyproject.toml` (`dependencies = []`) and checks out `ref: main` only across all jobs—never checking out or executing untrusted candidate PR or fork code.

## Issue Acceptance Policy Summary (`v0.4.0`)

- **Event scope & actor gate:** Covers all `issues` (`opened`, `edited`, `reopened`), non-PR `issue_comment` (`created`, `edited`), and `workflow_dispatch`. Authorized `admin`/`maintain`/`write` collaborators (with HTTP 403 `author_association` / `workflow_dispatch` fallback preserving `contents: read`) trigger reviews; external contributors trigger `silent_wait`.
- **Open Milestones roadmap triage:** Paginates Open Milestones inside randomized nonce envelopes, ignores Closed Milestones, skips roadmap rejection cleanly when zero Open Milestones exist, and deterministically exempts Issues already assigned a Milestone by a maintainer. `auto_close_not_planned` is explicitly **`false`** (comment-only guidance; never auto-closes off-roadmap Issues).
- **Dual-digest `completed` auto-closure & copyable snippet:** `auto_close_completed` is **`true`**, closing an Issue as `completed` only when all `AC-*` criteria have fresh passing evidence, all required approved tests passed, the Issue is not a duplicate, and a verified write-permission maintainer posted:
  ```text
  approve-acceptance: criteria_digest=<64-hex-sha256> test_plan_digest=<64-hex-sha256>
  ```
  When approval is `pending` or `invalidated`, the deterministic report renders a copy-ready snippet block (strictly non-authorizing inside bot comments or Issue bodies).
- **Duplicate handling:** Checks up to 200 Open+Closed Issues across 4 pages, verifies same-repo non-self non-circular URLs, comments canonical URL(s), and **never auto-closes duplicates**.
- **Security-first soft clamping & placeholder filtering:** Scans the **entire raw string** of every model-authored field against prohibited patterns (raw HTML, Markdown images, unverified URLs, forged bot markers, `@mentions`, line-leading `/slash` commands, `Closes/Fixes/Resolves #N`) and grounded packet references before soft-clamping benign prose (`800`/`500`/`300` chars). Verified-publisher halted placeholder comments (`unavailable`, `rejected_output`, `budget_exhausted`, `stale`) are excluded from model history.

## PR Duplicate-Functionality Merge Gate (`pr-duplicate-gate`)

- **Trigger & corpus window:** Evaluates `pull_request` (`opened`, `synchronize`, `reopened`, `ready_for_review` targeting `main`) and maintainer `workflow_dispatch` (`pr_number`, `head_sha`, `force_rereview`). Collects exact PR files/diff (up to 60 files / 24,000 chars) alongside up to **100 Open PRs**, **recently merged PRs within 90 days (max 100)**, and **200 Open+Closed Issues**.
- **Same-repo citation verifier:** Every cited overlap must exist in the collected corpus with matching type (`open_pr`, `merged_pr`, `open_issue`, `closed_issue`), be non-self (`number != pr_number`), and bind to the live `head_sha`. Unverified citations trigger `rejected_output`.
- **Fork PR isolation:** Never uses `pull_request_target`. Fork PRs on `pull_request` events execute zero paid calls and fail closed (`unverified_fork_handoff`) until a write-permission maintainer triggers `workflow_dispatch` bound to the exact inspected `head_sha`.
- **Fail-closed error matrix:** `duplicate_block`, `corpus_truncated`, `head_sha_drift`, `budget_exhausted`, `model_unavailable`, `rejected_output`, and `unverified_fork_handoff` all exit non-zero on `pr-duplicate-gate` to block merge while leaving the PR open (never auto-closing, auto-merging, or editing PRs).

## Provider, `billing_class`, and Daily Budget Ledger

- **Model:** `deepseek` / `deepseek-flash` (`https://api.deepseek.com/chat/completions`, `DEEPSEEK_API_KEY`, Thinking Mode preserved, `max_output_tokens: 8192`), with outer ```` ```json ```` fence stripping, cross-host redirect blocking, redacted HTTP 4xx/5xx logging, and `finish_reason`/`completion_tokens` diagnostics.
- **Ceilings & ledger:** Max 1 primary call + 1 retry, 60s timeout, `<= 24,000` input tokens, `<= 8,192` output tokens, `$0.10`/review, `$1.00`/UTC day (`10` paid reviews/day). Both `review` jobs paginate workflow runs, jobs, and check-run annotations completely, normalize timestamps to UTC, and fail closed (`BudgetLedgerError` -> `budget_exhausted`, `billing_class=non_billed`) on any missing, truncated, or ambiguous metadata.
- **Disable switch:** Set repository variable `ISSUE_REVIEW_DISABLED=true` to halt both automated pipelines immediately.

## Explicit Assumptions and Trade-offs

- **Bootstrap branch-protection order:** Additive `main` branch protection (`pr-duplicate-gate` paired with existing `unittest` and 1 approving review) is applied immediately after the bootstrap PR merges so the initial PR is not deadlocked while `tools/pr_duplicate_gate/` is absent on `main`.
- **Independent per-workflow ledgers:** `issue-acceptance.yml` and `pr-duplicate-gate.yml` each enforce a conservative `$1.00`/UTC-day (`10` run) ledger via GitHub Actions run/job APIs without an external database; set a hard spending cap in the DeepSeek console as defense in depth.
- **Local PR gate engine vs. upstream reusable Issue engine:** `ai-check-issue` `v0.4.0` provides the reusable workflow for Issue acceptance, whereas the PR duplicate gate runs from local stdlib modules in `tools/pr_duplicate_gate/` with `ref: main` checkout isolation.
- **Bounded corpus & fail-closed truncation:** Bounding Open PRs (100), merged PRs (90d / 100), and Issues (200) keeps prompts inside token limits while failing closed whenever truncation occurs.
- **Fork PR maintainer dispatch:** Fork PRs do not receive `DEEPSEEK_API_KEY` or `pull-requests: write` automatically; maintainers trigger `workflow_dispatch` with the verified `head_sha` when ready to evaluate a fork PR.
- **Read-only `GITHUB_TOKEN` collaborator fallback:** Personal-repo `author_association` fallback on HTTP 403 preserves `contents: read` on `collect`; multi-role GitHub Organization repositories would require a narrow read-only token for stricter `read`/`triage` role separation.

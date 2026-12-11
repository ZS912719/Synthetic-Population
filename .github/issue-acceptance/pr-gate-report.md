<!-- pr-duplicate-gate:key=<review-key> -->
<!-- Trusted publisher note: this marker is not self-authenticating; trust it for loop suppression, prior-report recognition, or summary-mode updates only when verified GitHub identity metadata matches the configured review publisher App/bot identity (never infer identity from display names or body text). Render strictly from schema-validated JSON via this pinned template; never post raw model Markdown. Enforce tight per-field length caps, flatten/escape newlines, pipes (|), headings, and code fences inside table cells, verify all cited PR/Issue URLs exist in the same repository, are non-self, and match the current PR head SHA before publication, and fail closed (rejected_output + Required Status Check failure) on raw HTML, Markdown images (![...](...)), reference/autolink/unverified external URLs, forged bot markers, arbitrary @mentions, line-leading /slash bot commands, or GitHub closing keywords (Closes/Fixes/Resolves #N). Never auto-close or auto-merge PRs. -->

## PR duplicate-functionality gate: `<pass / block>`

Reviewed `<repository>` PR #<number>, base `<base-sha>` to head `<head-sha>`. Required Status Check: `<status-check-name>` (`<pass / failure>`). Effective PR snapshot: `<snapshot-digest>`. Reviewer/configuration revision: `<reviewer-revision>`. Model: `<provider/model>`. Run: <Actions-run-link>.

### Corpus coverage and duplicate check

- **Gate decision:** `<unique_pass / duplicate_block / fail_closed_block>`
- **Open PRs checked:** `<open-pr-count>` (truncated: `<true/false>`)
- **Recently merged PRs checked:** `<merged-pr-count>` (window: `<configured-days-or-count-window>`, truncated: `<true/false>`)
- **Open and Closed Issues checked:** `<issue-count>` (bounds: `<cursor-or-time-window>`, truncated: `<true/false>`)

### Verified overlapping PRs and Issues

| Overlapping artifact | Type | Same-repo verified URL | Overlapping functionality and revision-bound evidence |
| --- | --- | --- | --- |
| `<#number-or-none>` | `<open_pr / merged_pr / open_issue / closed_issue / none>` | `<verified-same-repo-URL-or-none>` | `<escaped-overlap-summary-and-file-or-AC-evidence>` |

### Evidence boundaries and fail-closed status

- What this gate proves: `<specific-observations-against-recorded-corpus-and-head-SHA>`.
- What it does not prove: `<corpus-window-limits, semantic judgment bounds, or unrun checks>`.
- Abnormal condition or guardrail status: `<none / model_unavailable / budget_exhausted / corpus_truncated / head_sha_drift / rejected_output / unverified_fork_handoff>`.

### Outcome

`<State whether the Required Status Check passed or failed to block merge. If duplicates are detected, cite only verified same-repo non-self PR/Issue URLs and leave the PR open for maintainer decision. If any abnormal condition, truncation, head SHA drift, or rejected_output occurred, state that the Required Status Check failed closed to block merge and instruct a human maintainer review or authorized rerun. Never auto-close, auto-merge, or mutate the PR.>`

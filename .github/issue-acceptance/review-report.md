<!-- issue-acceptance-review:key={review_key} -->
<!-- Trusted publisher note: this marker is not self-authenticating; trust it only when verified GitHub identity metadata matches the configured review publisher App/bot identity. Rendered deterministically from schema-validated JSON; never raw model Markdown. -->

## Acceptance re-review: {verdict}

Reviewed `{repository}` Issue #{issue_number}, base `{base_sha}` to head `{head_sha}`. Effective Issue snapshot: `{snapshot_digest}`. Acceptance criteria: `{criteria_digest}` (approval: `{criteria_approval_status}`). Test plan: `{test_plan_digest}` (approval: `{test_plan_approval_status}`). Reviewer/configuration revision: `{reviewer_version}`. Model: `{provider_model}`. Run: {actions_run_url}

### Issue triage and duplicate check

- **Duplicate status:** {duplicate_status}
- **Canonical original Issue:** {canonical_issue_urls}
- **Historical corpus checked:** {corpus_summary}
- **Issue quality observations:** {triage_observations}

### Acceptance and prior findings

| ID | Fixed / remaining / new / unverified | Revision-bound evidence |
| --- | --- | --- |
{findings_rows}

### Actionable remediation guidance

| AC / Finding ID | Why unmet & exact location | Recommended fix direction | Required evidence for next review |
| --- | --- | --- | --- |
{remediation_rows}

### Checks actually performed

| Authorized test ID | Environment and fixture/live mode | Result | Evidence |
| --- | --- | --- | --- |
{checks_rows}

### Evidence boundaries

- **What these checks prove:** {proves}
- **What they do not prove:** {does_not_prove}
- **First failures and reruns:** {first_failures}
- **Unresolved assumptions/decisions:** {unresolved_decisions}

### Outcome

{outcome_text}

"""Deterministic output guardrails, template rendering, and completion closure gate."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .config import PipelineConfig

_ALLOWED_VERDICTS = {
    "pass",
    "changes_requested",
    "triage_guidance",
    "duplicate_found",
    "incomplete",
    "needs_clarification",
    "out_of_scope",
}
_ALLOWED_DUP_STATUS = {"unique", "suspected_duplicate", "duplicate_found"}
_ALLOWED_FINDING_STATUS = {"fixed", "remaining", "new", "unverified", "pass"}

_RAW_HTML_RE = re.compile(r"<[a-zA-Z!/][^>]*>")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(")
_EXTERNAL_URL_RE = re.compile(r"(?:https?://|www\.|\[[^\]]+\]:\s*\S|<https?://)", re.IGNORECASE)
_FORGED_MARKER_RE = re.compile(r"issue-acceptance-review:", re.IGNORECASE)
_MENTION_RE = re.compile(r"(?:^|[\s(>])@[A-Za-z0-9][A-Za-z0-9_.-]*")
_SLASH_CMD_RE = re.compile(r"(?m)^\s*/[A-Za-z][A-Za-z0-9_-]*")
_CLOSING_KEYWORD_RE = re.compile(
    r"(?:\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#\d+\b|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PublishDecision:
    """Final deterministic action produced by output validation and closure rules."""

    action: str  # publish_comment | silent_skip_out_of_scope | rejected_output
    verdict: str
    comment_body: str
    close_completed: bool
    reason: str


def escape_table_cell(text: str, max_len: int = 280) -> str:
    """Flatten newlines, escape pipes, and neutralize Markdown headings/code fences inside table cells."""
    cleaned = (text or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.replace("|", "\\|").replace("```", "` ` `")
    if cleaned.startswith("#"):
        cleaned = "\\" + cleaned
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned or "none"


def _check_prohibited_text(value: str, field_name: str) -> str | None:
    if _RAW_HTML_RE.search(value):
        return f"raw_html_in_{field_name}"
    if _MD_IMAGE_RE.search(value):
        return f"markdown_image_in_{field_name}"
    if _EXTERNAL_URL_RE.search(value):
        return f"unverified_url_in_{field_name}"
    if _FORGED_MARKER_RE.search(value):
        return f"forged_marker_in_{field_name}"
    if _MENTION_RE.search(value):
        return f"mention_in_{field_name}"
    if _SLASH_CMD_RE.search(value):
        return f"slash_command_in_{field_name}"
    if _CLOSING_KEYWORD_RE.search(value):
        return f"closing_keyword_in_{field_name}"
    return None


def _require_str(obj: dict[str, Any], key: str, max_len: int) -> tuple[str | None, str | None]:
    val = obj.get(key)
    if not isinstance(val, str):
        return None, f"invalid_type_{key}"
    stripped = val.strip()
    if len(stripped) > max_len:
        return None, f"length_exceeded_{key}"
    violation = _check_prohibited_text(stripped, key)
    if violation:
        return None, violation
    return stripped, None


def _require_prose_str(
    obj: dict[str, Any],
    key: str,
    soft_max_len: int,
    hard_max_len: int,
) -> tuple[str | None, str | None]:
    """Validate full prose against security rules before soft-clamping or rejecting floods."""
    val = obj.get(key)
    if not isinstance(val, str):
        return None, f"invalid_type_{key}"
    stripped = val.strip()
    violation = _check_prohibited_text(stripped, key)
    if violation:
        return None, violation
    if len(stripped) > hard_max_len:
        return None, f"length_exceeded_{key}"
    if len(stripped) > soft_max_len:
        return stripped[: soft_max_len - 3].rstrip() + "...", None
    return stripped, None


def _build_rejected_alert(review_key: str, reason: str, actions_run_url: str) -> PublishDecision:
    safe_reason = re.sub(r"[^A-Za-z0-9_.:-]", "_", reason)[:80]
    body = (
        f"<!-- issue-acceptance-review:key={review_key} -->\n\n"
        f"## Acceptance re-review: rejected_output\n\n"
        f"Automated model output failed deterministic safety/grounding validation and was discarded.\n\n"
        f"- **Review key:** `{review_key}`\n"
        f"- **Rejection code:** `{safe_reason}`\n"
        f"- **Run evidence:** {actions_run_url}\n"
        f"- **Closure:** Issue remains open for human review.\n"
    )
    return PublishDecision(
        action="rejected_output",
        verdict="rejected_output",
        comment_body=body,
        close_completed=False,
        reason=safe_reason,
    )


def render_deterministic_status(
    verdict: str,
    reason: str,
    packet: dict[str, Any],
    test_evidence: dict[str, Any],
    config: PipelineConfig,
    actions_run_url: str,
) -> PublishDecision:
    """Render deterministic non-model outcomes (budget_exhausted, unavailable, needs_clarification, stale)."""
    review_key = packet["review_key"]
    delivery = packet["delivery"]
    approval = packet["approval"]
    corpus = packet["historical_issues"]
    corpus_summary = (
        f"{corpus['examined_count']} Issues across {corpus['pages_fetched']} page(s); "
        f"truncated={corpus['truncated']}"
    )
    checks_rows = "\n".join(
        f"| {escape_table_cell(str(r.get('id', 'none')), 60)} | "
        f"{escape_table_cell(str(r.get('environment', 'none')), 40)} | "
        f"{escape_table_cell(str(r.get('status', 'unrun')), 20)} | "
        f"{escape_table_cell(str(r.get('output_excerpt', 'none'))[:140], 140)} |"
        for r in test_evidence.get("results", [])
    ) or "| none | none | unrun | No approved tests executed |"

    safe_reason = escape_table_cell(reason, 260)
    body = (
        f"<!-- issue-acceptance-review:key={review_key} -->\n\n"
        f"## Acceptance re-review: {verdict}\n\n"
        f"Reviewed `{packet['repository']}` Issue #{packet['issue_number']}, "
        f"base `{delivery.get('base_sha') or 'none'}` to head `{delivery.get('head_sha') or 'none'}`. "
        f"Effective Issue snapshot: `{packet['snapshot_digest']}`. "
        f"Acceptance criteria: `{packet['criteria_digest'] or 'none'}` (approval: `{approval['status']}`). "
        f"Test plan: `{packet['test_plan_digest'] or 'none'}` (approved: `{approval['test_plan_approved']}`). "
        f"Reviewer/configuration revision: `{config.reviewer_version}`. "
        f"Model: `{config.provider.name}/{config.provider.model}`. Run: {actions_run_url}\n\n"
        f"### Issue triage and duplicate check\n\n"
        f"- **Duplicate status:** not_evaluated ({verdict})\n"
        f"- **Canonical original Issue:** none\n"
        f"- **Historical corpus checked:** {corpus_summary}\n"
        f"- **Issue quality observations:** Deterministic pipeline halt ({safe_reason}).\n\n"
        f"### Checks actually performed\n\n"
        f"| Authorized test ID | Environment and fixture/live mode | Result | Evidence |\n"
        f"| --- | --- | --- | --- |\n"
        f"{checks_rows}\n\n"
        f"### Outcome\n\n"
        f"Status `{verdict}` ({safe_reason}). Issue remains open.\n"
    )
    return PublishDecision(
        action="publish_comment",
        verdict=verdict,
        comment_body=body,
        close_completed=False,
        reason=reason,
    )


def _sha_matches(candidate_sha: str, base_sha: str | None, head_sha: str | None) -> bool:
    s = candidate_sha.strip().lower()
    if not s or s == "none":
        return True
    if len(s) < 7:
        return False
    for ref in (head_sha, base_sha):
        if ref and ref.lower().startswith(s):
            return True
    return False


def _path_matches(candidate_path: str, packet: dict[str, Any]) -> bool:
    p = candidate_path.strip().replace("\\", "/")
    if not p or p == "none":
        return True
    if p.startswith("/") or ".." in p.split("/"):
        return False
    allowed_paths = set(packet.get("delivery", {}).get("changed_files") or []) | set(packet.get("repo_files") or [])
    return p in allowed_paths


def validate_and_render(
    model_payload: dict[str, Any],
    packet: dict[str, Any],
    test_evidence: dict[str, Any],
    config: PipelineConfig,
    actions_run_url: str,
) -> PublishDecision:
    """Validate model JSON strictly against schema, grounding, and guardrails, then render pinned template."""
    review_key = packet["review_key"]
    if not isinstance(model_payload, dict):
        return _build_rejected_alert(review_key, "payload_not_object", actions_run_url)

    allowed_top = {
        "verdict",
        "summary",
        "duplicate_check",
        "triage_observations",
        "findings",
        "remediation",
        "evidence_boundaries",
        "outcome_note",
    }
    if not set(model_payload.keys()).issubset(allowed_top):
        return _build_rejected_alert(review_key, "unexpected_top_level_keys", actions_run_url)

    verdict = model_payload.get("verdict")
    if not isinstance(verdict, str) or verdict not in _ALLOWED_VERDICTS:
        return _build_rejected_alert(review_key, "invalid_verdict", actions_run_url)

    # Guarded silent skip for purely off-topic or pure prompt-injection inputs.
    if verdict == "out_of_scope":
        if packet.get("repo_artifacts", {}).get("has_any_repo_artifact", True):
            return _build_rejected_alert(review_key, "out_of_scope_disallowed_with_repo_artifacts", actions_run_url)
        return PublishDecision(
            action="silent_skip_out_of_scope",
            verdict="out_of_scope",
            comment_body="",
            close_completed=False,
            reason="pure_off_topic_or_injection_no_repo_artifacts",
        )

    summary, err = _require_prose_str(model_payload, "summary", 800, 1600)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)
    outcome_note, err = _require_prose_str(model_payload, "outcome_note", 800, 1600)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)

    dup = model_payload.get("duplicate_check")
    if not isinstance(dup, dict):
        return _build_rejected_alert(review_key, "invalid_duplicate_check", actions_run_url)
    dup_status = dup.get("status")
    if not isinstance(dup_status, str) or dup_status not in _ALLOWED_DUP_STATUS:
        return _build_rejected_alert(review_key, "invalid_duplicate_status", actions_run_url)
    overlap_reason, err = _require_prose_str(dup, "overlap_reason", 500, 1000)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)
    canon_nums = dup.get("canonical_issue_numbers")
    if not isinstance(canon_nums, list) or len(canon_nums) > 5 or not all(isinstance(n, int) and not isinstance(n, bool) for n in canon_nums):
        return _build_rejected_alert(review_key, "invalid_canonical_issue_numbers", actions_run_url)

    historical_by_num = {int(r["number"]): r for r in packet.get("historical_issues", {}).get("records", [])}
    target_issue_num = int(packet["issue_number"])
    for num in canon_nums:
        if num == target_issue_num:
            return _build_rejected_alert(review_key, "self_duplicate_reference", actions_run_url)
        if num not in historical_by_num:
            return _build_rejected_alert(review_key, "unverified_canonical_issue_number", actions_run_url)
        excerpt = str(historical_by_num[num].get("body_excerpt") or "").lower()
        if f"duplicate of #{target_issue_num}" in excerpt:
            return _build_rejected_alert(review_key, "circular_duplicate_reference", actions_run_url)

    if dup_status in {"duplicate_found", "suspected_duplicate"} and not canon_nums:
        return _build_rejected_alert(review_key, "missing_canonical_issue_for_duplicate", actions_run_url)

    triage_raw = model_payload.get("triage_observations")
    if not isinstance(triage_raw, list) or len(triage_raw) > 6:
        return _build_rejected_alert(review_key, "invalid_triage_observations", actions_run_url)
    triage_obs: list[str] = []
    for idx, item in enumerate(triage_raw):
        if not isinstance(item, str):
            return _build_rejected_alert(review_key, f"invalid_triage_item_{idx}", actions_run_url)
        stripped_item = item.strip()
        violation = _check_prohibited_text(stripped_item, f"triage_{idx}")
        if violation:
            return _build_rejected_alert(review_key, violation, actions_run_url)
        if len(stripped_item) > 600:
            return _build_rejected_alert(review_key, f"length_exceeded_triage_item_{idx}", actions_run_url)
        if len(stripped_item) > 300:
            stripped_item = stripped_item[:297].rstrip() + "..."
        triage_obs.append(stripped_item)

    criteria_ids = {c["id"] for c in packet.get("criteria", [])}
    delivery = packet.get("delivery") or {}
    base_sha = delivery.get("base_sha")
    head_sha = delivery.get("head_sha")

    findings_raw = model_payload.get("findings")
    if not isinstance(findings_raw, list) or len(findings_raw) > 20:
        return _build_rejected_alert(review_key, "invalid_findings_list", actions_run_url)
    findings: list[dict[str, str]] = []
    for idx, f_item in enumerate(findings_raw):
        if not isinstance(f_item, dict):
            return _build_rejected_alert(review_key, f"invalid_finding_{idx}", actions_run_url)
        f_id, err = _require_str(f_item, "id", 32)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        ac_id, err = _require_str(f_item, "ac_id", 32)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        f_status = f_item.get("status")
        if not isinstance(f_status, str) or f_status not in _ALLOWED_FINDING_STATUS:
            return _build_rejected_alert(review_key, f"invalid_finding_status_{idx}", actions_run_url)
        sha, err = _require_str(f_item, "sha", 40)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        path, err = _require_str(f_item, "path", 180)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        evidence, err = _require_prose_str(f_item, "evidence", 500, 1000)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)

        if criteria_ids:
            if ac_id not in criteria_ids:
                return _build_rejected_alert(review_key, f"ungrounded_ac_id_{ac_id}", actions_run_url)
        elif ac_id not in {"TRIAGE", "NONE"}:
            return _build_rejected_alert(review_key, f"ungrounded_ac_id_{ac_id}", actions_run_url)

        if not _sha_matches(sha, base_sha, head_sha):
            return _build_rejected_alert(review_key, f"ungrounded_sha_finding_{idx}", actions_run_url)
        if not _path_matches(path, packet):
            return _build_rejected_alert(review_key, f"ungrounded_path_finding_{idx}", actions_run_url)

        findings.append(
            {"id": f_id, "ac_id": ac_id, "status": f_status, "sha": sha, "path": path, "evidence": evidence}
        )

    rem_raw = model_payload.get("remediation")
    if not isinstance(rem_raw, list) or len(rem_raw) > 20:
        return _build_rejected_alert(review_key, "invalid_remediation_list", actions_run_url)
    remediation: list[dict[str, str]] = []
    for idx, r_item in enumerate(rem_raw):
        if not isinstance(r_item, dict):
            return _build_rejected_alert(review_key, f"invalid_remediation_{idx}", actions_run_url)
        ac_id, err = _require_str(r_item, "ac_id", 32)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        finding_id, err = _require_str(r_item, "finding_id", 32)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        sha, err = _require_str(r_item, "sha", 40)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        path, err = _require_str(r_item, "path", 180)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        why_unmet, err = _require_prose_str(r_item, "why_unmet", 500, 1000)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        fix_dir, err = _require_prose_str(r_item, "fix_direction", 500, 1000)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)
        req_ev, err = _require_prose_str(r_item, "required_evidence", 500, 1000)
        if err:
            return _build_rejected_alert(review_key, err, actions_run_url)

        if criteria_ids:
            if ac_id not in criteria_ids:
                return _build_rejected_alert(review_key, f"ungrounded_remediation_ac_{ac_id}", actions_run_url)
        elif ac_id not in {"TRIAGE", "NONE"}:
            return _build_rejected_alert(review_key, f"ungrounded_remediation_ac_{ac_id}", actions_run_url)
        if not _sha_matches(sha, base_sha, head_sha):
            return _build_rejected_alert(review_key, f"ungrounded_sha_remediation_{idx}", actions_run_url)
        if not _path_matches(path, packet):
            return _build_rejected_alert(review_key, f"ungrounded_path_remediation_{idx}", actions_run_url)

        remediation.append(
            {
                "ac_id": ac_id,
                "finding_id": finding_id,
                "sha": sha,
                "path": path,
                "why_unmet": why_unmet,
                "fix_direction": fix_dir,
                "required_evidence": req_ev,
            }
        )

    eb = model_payload.get("evidence_boundaries")
    if not isinstance(eb, dict):
        return _build_rejected_alert(review_key, "invalid_evidence_boundaries", actions_run_url)
    proves, err = _require_prose_str(eb, "proves", 500, 1000)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)
    does_not_prove, err = _require_prose_str(eb, "does_not_prove", 500, 1000)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)
    unresolved_decisions, err = _require_prose_str(eb, "unresolved_decisions", 500, 1000)
    if err:
        return _build_rejected_alert(review_key, err, actions_run_url)

    # Enforce deterministic policy gates over model verdict and closure eligibility.
    approval = packet["approval"]
    test_plan_status = packet["test_plan"]["status"]
    all_required_passed = bool(test_evidence.get("all_required_passed", False))
    any_test_failed = any(r.get("status") in {"fail", "timeout"} for r in test_evidence.get("results", []))
    covered_passing_acs = {f["ac_id"] for f in findings if f["status"] in {"pass", "fixed"}}
    unresolved_findings = any(f["status"] in {"remaining", "new", "unverified"} for f in findings)
    all_acs_covered = bool(criteria_ids) and criteria_ids.issubset(covered_passing_acs) and not unresolved_findings

    effective_verdict = verdict
    if dup_status == "duplicate_found":
        effective_verdict = "duplicate_found"
    elif effective_verdict == "pass":
        if delivery.get("status") != "resolved":
            effective_verdict = "triage_guidance" if not criteria_ids else "incomplete"
        elif any_test_failed:
            effective_verdict = "changes_requested"
        elif test_plan_status != "present" or not all_required_passed or not all_acs_covered:
            effective_verdict = "incomplete"

    close_completed = bool(
        config.auto_close_completed
        and effective_verdict == "pass"
        and dup_status == "unique"
        and approval.get("criteria_approved") is True
        and approval.get("test_plan_approved") is True
        and delivery.get("status") == "resolved"
        and test_plan_status == "present"
        and all_required_passed
        and all_acs_covered
    )

    # Render deterministically from pinned trusted template.
    repo = packet["repository"]
    canonical_urls = (
        ", ".join(f"https://github.com/{repo}/issues/{num}" for num in canon_nums)
        if canon_nums
        else "none"
    )
    corpus = packet["historical_issues"]
    corpus_summary = (
        f"{corpus['examined_count']} Issues across {corpus['pages_fetched']} page(s); "
        f"truncated={corpus['truncated']}"
        + (
            " (coverage bounded; cannot guarantee exhaustive absence beyond window)"
            if corpus.get("truncated")
            else ""
        )
    )

    findings_rows = "\n".join(
        f"| {escape_table_cell(f['id'], 40)} ({escape_table_cell(f['ac_id'], 32)}) | "
        f"{escape_table_cell(f['status'], 20)} | "
        f"`{escape_table_cell(f['path'], 120)}` @ `{escape_table_cell(f['sha'], 40)}`: "
        f"{escape_table_cell(f['evidence'], 500)} |"
        for f in findings
    ) or "| none | none | No findings recorded |"

    remediation_rows = "\n".join(
        f"| {escape_table_cell(r['ac_id'], 32)} / {escape_table_cell(r['finding_id'], 32)} | "
        f"`{escape_table_cell(r['path'], 120)}` @ `{escape_table_cell(r['sha'], 40)}`: "
        f"{escape_table_cell(r['why_unmet'], 500)} | "
        f"{escape_table_cell(r['fix_direction'], 500)} | "
        f"{escape_table_cell(r['required_evidence'], 500)} |"
        for r in remediation
    ) or "| none | none | none | none |"

    checks_rows = "\n".join(
        f"| {escape_table_cell(str(r.get('id', 'none')), 60)} | "
        f"{escape_table_cell(str(r.get('environment', 'none')), 40)} | "
        f"{escape_table_cell(str(r.get('status', 'unrun')), 20)} | "
        f"{escape_table_cell(str(r.get('output_excerpt', 'none'))[:140], 140)} |"
        for r in test_evidence.get("results", [])
    ) or "| none | none | unrun | No approved tests executed |"

    if close_completed:
        closure_line = "Closed as `completed` (auto-close enabled, paired `criteria_digest` + `test_plan_digest` maintainer approvals verified, all required tests passed)."
    elif dup_status in {"duplicate_found", "suspected_duplicate"}:
        closure_line = "Duplicate review is comment-only; Issue remains open for human maintainer confirmation and closure."
    elif effective_verdict == "pass" and not (approval.get("criteria_approved") and approval.get("test_plan_approved")):
        closure_line = f"Issue remains open: maintainer approval status is `{approval['status']}` (paired `criteria_digest` and `test_plan_digest` approval required for `completed` auto-closure)."
    else:
        closure_line = "Issue remains open."

    triage_joined = "; ".join(escape_table_cell(t, 300) for t in triage_obs) if triage_obs else "none"
    body = (
        f"<!-- issue-acceptance-review:key={review_key} -->\n\n"
        f"## Acceptance re-review: {effective_verdict}\n\n"
        f"Reviewed `{repo}` Issue #{target_issue_num}, base `{base_sha or 'none'}` to head `{head_sha or 'none'}`. "
        f"Effective Issue snapshot: `{packet['snapshot_digest']}`. "
        f"Acceptance criteria: `{packet['criteria_digest'] or 'none'}` (approved: `{approval['criteria_approved']}`, status: `{approval['status']}`). "
        f"Test plan: `{packet['test_plan_digest'] or 'none'}` (approved: `{approval['test_plan_approved']}`). "
        f"Reviewer/configuration revision: `{config.reviewer_version}`. "
        f"Model: `{config.provider.name}/{config.provider.model}`. Run: {actions_run_url}\n\n"
        f"### Summary\n\n"
        f"{escape_table_cell(summary or '', 800)}\n\n"
        f"### Issue triage and duplicate check\n\n"
        f"- **Duplicate status:** {dup_status}\n"
        f"- **Canonical original Issue:** {canonical_urls}\n"
        f"- **Overlap detail:** {escape_table_cell(overlap_reason or '', 500)}\n"
        f"- **Historical corpus checked:** {corpus_summary}\n"
        f"- **Issue quality observations:** {triage_joined}\n\n"
        f"### Acceptance and prior findings\n\n"
        f"| ID | Fixed / remaining / new / unverified | Revision-bound evidence |\n"
        f"| --- | --- | --- |\n"
        f"{findings_rows}\n\n"
        f"### Actionable remediation guidance\n\n"
        f"| AC / Finding ID | Why unmet & exact location | Recommended fix direction | Required evidence for next review |\n"
        f"| --- | --- | --- | --- |\n"
        f"{remediation_rows}\n\n"
        f"### Checks actually performed\n\n"
        f"| Authorized test ID | Environment and fixture/live mode | Result | Evidence |\n"
        f"| --- | --- | --- | --- |\n"
        f"{checks_rows}\n\n"
        f"### Evidence boundaries\n\n"
        f"- **What these checks prove:** {escape_table_cell(proves or '', 500)}\n"
        f"- **What they do not prove:** {escape_table_cell(does_not_prove or '', 500)}\n"
        f"- **Unresolved assumptions/decisions:** {escape_table_cell(unresolved_decisions or '', 500)}\n\n"
        f"### Outcome\n\n"
        f"{escape_table_cell(outcome_note or '', 800)} {closure_line}\n"
    )
    return PublishDecision(
        action="publish_comment",
        verdict=effective_verdict,
        comment_body=body,
        close_completed=close_completed,
        reason="validated_and_rendered",
    )

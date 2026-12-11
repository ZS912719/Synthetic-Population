"""Deterministic output guardrails, citation verification, and pinned PR gate template rendering."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .config import PrGateConfig

_ALLOWED_DECISIONS = {"unique_pass", "duplicate_block"}
_ALLOWED_ARTIFACT_TYPES = {"open_pr", "merged_pr", "open_issue", "closed_issue"}

_RAW_HTML_RE = re.compile(r"<[a-zA-Z!/][^>]*>")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(")
_EXTERNAL_URL_RE = re.compile(r"(?:https?://|www\.|\[[^\]]+\]:\s*\S|<https?://)", re.IGNORECASE)
_FORGED_MARKER_RE = re.compile(r"(?:pr-duplicate-gate|issue-acceptance-review):", re.IGNORECASE)
_MENTION_RE = re.compile(r"(?:^|[\s(>])@[A-Za-z0-9][A-Za-z0-9_.-]*")
_SLASH_CMD_RE = re.compile(r"(?m)^\s*/[A-Za-z][A-Za-z0-9_-]*")
_CLOSING_KEYWORD_RE = re.compile(
    r"(?:\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#\d+\b|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PrGatePublishDecision:
    """Final deterministic verdict and publication payload for the PR duplicate gate."""

    decision: str  # unique_pass | duplicate_block | fail_closed_block
    check_passed: bool
    comment_body: str
    reason: str
    abnormal_status: str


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


def _require_prose_str(
    obj: dict[str, Any],
    key: str,
    soft_max_len: int,
) -> tuple[str | None, str | None]:
    """Scan full raw prose for prohibited patterns before deterministically soft-clamping benign length."""
    val = obj.get(key)
    if not isinstance(val, str):
        return None, f"invalid_type_{key}"
    stripped = val.strip()
    violation = _check_prohibited_text(stripped, key)
    if violation:
        return None, violation
    if len(stripped) > soft_max_len:
        return stripped[: soft_max_len - 3].rstrip() + "...", None
    return stripped, None


def _corpus_lines(packet: dict[str, Any]) -> tuple[str, str, str]:
    open_prs = packet.get("open_prs") or {}
    merged_prs = packet.get("merged_prs") or {}
    issues = packet.get("historical_issues") or {}
    open_line = f"{open_prs.get('examined_count', 0)} (truncated: `{bool(open_prs.get('truncated', False))}`)"
    merged_line = (
        f"{merged_prs.get('examined_count', 0)} "
        f"(window: `{merged_prs.get('window_days', 90)}d / max {merged_prs.get('max_items', 100)}`, "
        f"truncated: `{bool(merged_prs.get('truncated', False))}`)"
    )
    issue_line = (
        f"{issues.get('examined_count', 0)} "
        f"(bounds: `{issues.get('pages_fetched', 0)} page(s) x {issues.get('per_page', 50)}`, "
        f"truncated: `{bool(issues.get('truncated', False))}`)"
    )
    return open_line, merged_line, issue_line


def render_fail_closed_notice(
    abnormal_status: str,
    detail: str,
    packet: dict[str, Any],
    config: PrGateConfig,
    actions_run_url: str,
) -> PrGatePublishDecision:
    """Render a deterministic static/bounded fail-closed notice with zero model-authored text."""
    review_key = str(packet.get("review_key") or "none")
    safe_status = re.sub(r"[^A-Za-z0-9_.:-]", "_", abnormal_status)[:60]
    safe_detail = escape_table_cell(detail, 240)
    open_line, merged_line, issue_line = _corpus_lines(packet)
    check_name = config.pr_gate.status_check_name

    body = (
        f"<!-- pr-duplicate-gate:key={review_key} -->\n\n"
        f"## PR duplicate-functionality gate: block\n\n"
        f"Reviewed `{packet['repository']}` PR #{packet['pr_number']}, "
        f"base `{packet.get('base_sha') or 'none'}` to head `{packet.get('head_sha') or 'none'}`. "
        f"Required Status Check: `{check_name}` (`failure`). "
        f"Effective PR snapshot: `{packet.get('snapshot_digest') or 'none'}`. "
        f"Reviewer/configuration revision: `{config.reviewer_version}`. "
        f"Model: `{config.provider.name}/{config.provider.model}`. Run: {actions_run_url}\n\n"
        f"### Corpus coverage and duplicate check\n\n"
        f"- **Gate decision:** `fail_closed_block`\n"
        f"- **Open PRs checked:** {open_line}\n"
        f"- **Recently merged PRs checked:** {merged_line}\n"
        f"- **Open and Closed Issues checked:** {issue_line}\n\n"
        f"### Verified overlapping PRs and Issues\n\n"
        f"| Overlapping artifact | Type | Same-repo verified URL | Overlapping functionality and revision-bound evidence |\n"
        f"| --- | --- | --- | --- |\n"
        f"| none | none | none | Evaluation halted fail-closed (`{safe_status}`) |\n\n"
        f"### Evidence boundaries and fail-closed status\n\n"
        f"- What this gate proves: No safe unique-PR determination could be verified under fail-closed gate rules.\n"
        f"- What it does not prove: Functional uniqueness or absence of overlap against incomplete/unverified inputs.\n"
        f"- Abnormal condition or guardrail status: `{safe_status}` (`{safe_detail}`)\n\n"
        f"### Outcome\n\n"
        f"Required Status Check `{check_name}` failed closed to block merge (`{safe_status}`). "
        f"A repository maintainer should review this PR or trigger an authorized rerun bound to head SHA `{packet.get('head_sha') or 'none'}`. "
        f"This gate never auto-closes, auto-merges, or edits the PR.\n"
    )
    return PrGatePublishDecision(
        decision="fail_closed_block",
        check_passed=False,
        comment_body=body,
        reason=safe_detail,
        abnormal_status=safe_status,
    )


def validate_and_render_pr_gate(
    model_payload: dict[str, Any],
    packet: dict[str, Any],
    config: PrGateConfig,
    actions_run_url: str,
) -> PrGatePublishDecision:
    """Validate PR gate JSON, verify same-repo non-self citations, scan raw strings, and render template."""
    review_key = str(packet["review_key"])

    def _reject(code: str) -> PrGatePublishDecision:
        return render_fail_closed_notice("rejected_output", code, packet, config, actions_run_url)

    if not isinstance(model_payload, dict):
        return _reject("payload_not_object")

    allowed_top = {"decision", "summary", "overlaps", "evidence_boundaries", "outcome_note"}
    if not set(model_payload.keys()).issubset(allowed_top):
        return _reject("unexpected_top_level_keys")

    decision = model_payload.get("decision")
    if not isinstance(decision, str) or decision not in _ALLOWED_DECISIONS:
        return _reject("invalid_decision")

    summary, err = _require_prose_str(model_payload, "summary", 800)
    if err:
        return _reject(err)
    outcome_note, err = _require_prose_str(model_payload, "outcome_note", 800)
    if err:
        return _reject(err)

    eb = model_payload.get("evidence_boundaries")
    if not isinstance(eb, dict):
        return _reject("invalid_evidence_boundaries")
    proves, err = _require_prose_str(eb, "proves", 500)
    if err:
        return _reject(err)
    does_not_prove, err = _require_prose_str(eb, "does_not_prove", 500)
    if err:
        return _reject(err)

    overlaps_raw = model_payload.get("overlaps")
    if not isinstance(overlaps_raw, list) or len(overlaps_raw) > 10:
        return _reject("invalid_overlaps_list")

    open_pr_nums = {int(r["number"]) for r in packet.get("open_prs", {}).get("records", [])}
    merged_pr_nums = {int(r["number"]) for r in packet.get("merged_prs", {}).get("records", [])}
    open_issue_nums = {
        int(r["number"])
        for r in packet.get("historical_issues", {}).get("records", [])
        if str(r.get("state") or "open").lower() == "open"
    }
    closed_issue_nums = {
        int(r["number"])
        for r in packet.get("historical_issues", {}).get("records", [])
        if str(r.get("state") or "").lower() == "closed"
    }

    target_pr_num = int(packet["pr_number"])
    repo = str(packet["repository"])
    verified_overlaps: list[dict[str, str]] = []

    for idx, item in enumerate(overlaps_raw):
        if not isinstance(item, dict):
            return _reject(f"invalid_overlap_item_{idx}")
        num = item.get("number")
        if not isinstance(num, int) or isinstance(num, bool) or num <= 0:
            return _reject(f"invalid_overlap_number_{idx}")
        atype = item.get("artifact_type")
        if not isinstance(atype, str) or atype not in _ALLOWED_ARTIFACT_TYPES:
            return _reject(f"invalid_overlap_type_{idx}")
        evidence, err = _require_prose_str(item, "evidence", 500)
        if err:
            return _reject(err)

        if atype in {"open_pr", "merged_pr"} and num == target_pr_num:
            return _reject("self_pr_citation")

        if atype == "open_pr":
            if num not in open_pr_nums:
                return _reject(f"unverified_open_pr_{num}")
            verified_url = f"https://github.com/{repo}/pull/{num}"
        elif atype == "merged_pr":
            if num not in merged_pr_nums:
                return _reject(f"unverified_merged_pr_{num}")
            verified_url = f"https://github.com/{repo}/pull/{num}"
        elif atype == "open_issue":
            if num not in open_issue_nums:
                return _reject(f"unverified_open_issue_{num}")
            verified_url = f"https://github.com/{repo}/issues/{num}"
        else:
            if num not in closed_issue_nums:
                return _reject(f"unverified_closed_issue_{num}")
            verified_url = f"https://github.com/{repo}/issues/{num}"

        verified_overlaps.append(
            {
                "number": f"#{num}",
                "artifact_type": atype,
                "url": verified_url,
                "evidence": evidence or "none",
            }
        )

    if decision == "duplicate_block" and not verified_overlaps:
        return _reject("duplicate_block_missing_overlaps")
    if decision == "unique_pass" and verified_overlaps:
        return _reject("unique_pass_with_overlaps")

    check_passed = decision == "unique_pass"
    header_status = "pass" if check_passed else "block"
    check_result = "pass" if check_passed else "failure"
    check_name = config.pr_gate.status_check_name
    open_line, merged_line, issue_line = _corpus_lines(packet)

    overlap_rows = "\n".join(
        f"| {row['number']} | `{row['artifact_type']}` | {row['url']} | {escape_table_cell(row['evidence'], 500)} |"
        for row in verified_overlaps
    ) or "| none | none | none | No functional overlaps detected |"

    body = (
        f"<!-- pr-duplicate-gate:key={review_key} -->\n\n"
        f"## PR duplicate-functionality gate: {header_status}\n\n"
        f"Reviewed `{repo}` PR #{target_pr_num}, base `{packet['base_sha']}` to head `{packet['head_sha']}`. "
        f"Required Status Check: `{check_name}` (`{check_result}`). "
        f"Effective PR snapshot: `{packet['snapshot_digest']}`. "
        f"Reviewer/configuration revision: `{config.reviewer_version}`. "
        f"Model: `{config.provider.name}/{config.provider.model}`. Run: {actions_run_url}\n\n"
        f"### Summary\n\n"
        f"{escape_table_cell(summary or '', 800)}\n\n"
        f"### Corpus coverage and duplicate check\n\n"
        f"- **Gate decision:** `{decision}`\n"
        f"- **Open PRs checked:** {open_line}\n"
        f"- **Recently merged PRs checked:** {merged_line}\n"
        f"- **Open and Closed Issues checked:** {issue_line}\n\n"
        f"### Verified overlapping PRs and Issues\n\n"
        f"| Overlapping artifact | Type | Same-repo verified URL | Overlapping functionality and revision-bound evidence |\n"
        f"| --- | --- | --- | --- |\n"
        f"{overlap_rows}\n\n"
        f"### Evidence boundaries and fail-closed status\n\n"
        f"- What this gate proves: {escape_table_cell(proves or '', 500)}\n"
        f"- What it does not prove: {escape_table_cell(does_not_prove or '', 500)}\n"
        f"- Abnormal condition or guardrail status: `none`\n\n"
        f"### Outcome\n\n"
        f"{escape_table_cell(outcome_note or '', 800)} "
        + (
            f"Required Status Check `{check_name}` passed. This gate never auto-merges."
            if check_passed
            else f"Required Status Check `{check_name}` failed to block merge. PR remains open for maintainer review."
        )
        + "\n"
    )
    return PrGatePublishDecision(
        decision=decision,
        check_passed=check_passed,
        comment_body=body,
        reason="validated_and_rendered",
        abnormal_status="none",
    )

"""Deterministic Issue, YAML subset, criteria, approval, and delivery-reference parser."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from .sanitizer import normalize_and_strip

_HEADING_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
_AC_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(AC-\d+)(?:\*\*)?\s*[:\-]\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_YAML_FENCE_RE = re.compile(r"```ya?ml\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_SHA40_RE = re.compile(r"\b([0-9a-f]{40})\b", re.IGNORECASE)
_SHORT_SHA_REF_RE = re.compile(
    r"(?:base_sha|head_sha|commit|sha)\s*[:=]\s*([0-9a-f]{7,39})\b",
    re.IGNORECASE,
)
_PR_REF_RE = re.compile(r"(?:pull_request\s*[:=]\s*|(?:#|pull/)(\d+))", re.IGNORECASE)
_PR_EXPLICIT_RE = re.compile(r"(?:\bPR\s*#?(\d+)\b|/pull/(\d+)\b|\bpull_request:\s*(\d+)\b)", re.IGNORECASE)
_APPROVE_DIRECTIVE_RE = re.compile(r"^\s*approve-acceptance\s*:(.*)$", re.IGNORECASE | re.MULTILINE)
_CRITERIA_DIGEST_KV_RE = re.compile(r"\bcriteria_digest\s*=\s*([0-9a-f]{64})\b", re.IGNORECASE)
_PLAN_DIGEST_KV_RE = re.compile(r"\btest_plan_digest\s*=\s*([0-9a-f]{64})\b", re.IGNORECASE)

_REQUIRED_TEST_FIELDS = (
    "id",
    "acceptance_ids",
    "argv",
    "working_directory",
    "environment",
    "setup_steps",
    "timeout_seconds",
    "network",
    "secret_names",
    "paid_calls",
    "proves",
    "does_not_prove",
    "required",
)


class ParseError(ValueError):
    """Raised when structured Issue YAML or metadata cannot be parsed safely."""


def sha256_canonical(data: Any) -> str:
    """Compute canonical SHA-256 hex digest of a JSON-serializable object."""
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_issue_sections(body: str) -> dict[str, str]:
    """Split a GitHub Issue body into normalized lowercase section headings."""
    normalized = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    matches = list(_HEADING_RE.finditer(normalized))
    sections: dict[str, str] = {}
    for idx, match in enumerate(matches):
        name = match.group(1).strip().lower()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(normalized)
        sections[name] = normalized[start:end].strip()
    return sections


def extract_acceptance_criteria(body: str) -> tuple[list[dict[str, str]], str]:
    """Extract numbered AC-* criteria and return (criteria_list, criteria_digest)."""
    sections = parse_issue_sections(body)
    target_text = sections.get("acceptance criteria", body or "")
    cleaned = normalize_and_strip(target_text)
    criteria: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in _AC_LINE_RE.finditer(cleaned):
        ac_id = match.group(1).upper()
        desc = re.sub(r"\s+", " ", match.group(2)).strip()
        if ac_id in seen:
            continue
        seen.add(ac_id)
        criteria.append({"id": ac_id, "text": desc})
    digest = sha256_canonical(criteria) if criteria else ""
    return criteria, digest


def _split_inline_list(raw: str) -> list[Any]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            items.append("".join(buf).strip())
            buf.clear()
        else:
            buf.append(ch)
    if quote is not None:
        raise ParseError(f"Unterminated quote in inline YAML list: {raw!r}")
    if buf:
        items.append("".join(buf).strip())
    return [_parse_scalar(item) for item in items]


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "":
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        if len(val) < 2:
            raise ParseError(f"Invalid quoted scalar: {raw!r}")
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        return _split_inline_list(val)
    lowered = val.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    return val


def parse_yaml_subset(yaml_text: str) -> dict[str, Any]:
    """Parse a strict, safe subset of YAML used by test plans and review requests."""
    lines = yaml_text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    root: dict[str, Any] = {}
    current_list_key: str | None = None
    current_item: dict[str, Any] | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if "\t" in raw_line[:indent]:
            raise ParseError("Tabs are not allowed for YAML indentation")

        if indent == 0:
            if ":" not in stripped:
                raise ParseError(f"Expected key: value at top level: {raw_line!r}")
            key, rest = stripped.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            current_item = None
            if rest == "":
                root[key] = []
                current_list_key = key
            else:
                root[key] = _parse_scalar(rest)
                current_list_key = None
            continue

        if current_list_key is None:
            raise ParseError(f"Unexpected indented line without parent list: {raw_line!r}")

        if stripped.startswith("- "):
            item_rest = stripped[2:].strip()
            if ":" not in item_rest:
                raise ParseError(f"List mapping item must contain key: value: {raw_line!r}")
            k, v = item_rest.split(":", 1)
            current_item = {k.strip(): _parse_scalar(v)}
            root[current_list_key].append(current_item)
        else:
            if current_item is None or ":" not in stripped:
                raise ParseError(f"Unexpected nested YAML line: {raw_line!r}")
            k, v = stripped.split(":", 1)
            current_item[k.strip()] = _parse_scalar(v)

    return root


@dataclass(frozen=True)
class TestPlanParseResult:
    """Result of parsing the Issue's Authorized test plan section."""

    status: str  # present | empty | missing | invalid
    tests: tuple[dict[str, Any], ...]
    test_plan_digest: str
    error: str | None = None


def extract_test_plan(body: str) -> TestPlanParseResult:
    """Extract and validate the structured YAML test plan from the Issue body."""
    sections = parse_issue_sections(body)
    plan_section = sections.get("authorized test plan")
    if plan_section is None:
        return TestPlanParseResult(status="missing", tests=(), test_plan_digest="", error="Missing Authorized test plan section")

    match = _YAML_FENCE_RE.search(plan_section)
    if not match:
        if "tests: []" in plan_section:
            normalized = {"schema_version": 1, "tests": []}
            return TestPlanParseResult(status="empty", tests=(), test_plan_digest=sha256_canonical(normalized))
        return TestPlanParseResult(status="missing", tests=(), test_plan_digest="", error="No ```yaml block in Authorized test plan")

    try:
        parsed = parse_yaml_subset(match.group(1))
    except ParseError as exc:
        return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=str(exc))

    tests_raw = parsed.get("tests")
    if not isinstance(tests_raw, list):
        return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error="YAML test plan must define 'tests' list")

    if len(tests_raw) == 0:
        normalized = {"schema_version": parsed.get("schema_version", 1), "tests": []}
        return TestPlanParseResult(status="empty", tests=(), test_plan_digest=sha256_canonical(normalized))

    validated: list[dict[str, Any]] = []
    for idx, entry in enumerate(tests_raw):
        if not isinstance(entry, dict):
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test entry #{idx} must be a mapping")
        missing = [f for f in _REQUIRED_TEST_FIELDS if f not in entry]
        if missing:
            return TestPlanParseResult(
                status="invalid",
                tests=(),
                test_plan_digest="",
                error=f"Test entry #{idx} missing required fields: {', '.join(missing)}",
            )
        if not isinstance(entry["argv"], list) or not all(isinstance(x, str) for x in entry["argv"]):
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test {entry['id']!r} argv must be a list of strings")
        if not isinstance(entry["acceptance_ids"], list):
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test {entry['id']!r} acceptance_ids must be a list")
        if not isinstance(entry["setup_steps"], list) or not isinstance(entry["secret_names"], list):
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test {entry['id']!r} setup_steps/secret_names must be lists")
        if not isinstance(entry["timeout_seconds"], int) or entry["timeout_seconds"] <= 0:
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test {entry['id']!r} timeout_seconds must be positive int")
        if not isinstance(entry["paid_calls"], bool) or not isinstance(entry["required"], bool):
            return TestPlanParseResult(status="invalid", tests=(), test_plan_digest="", error=f"Test {entry['id']!r} paid_calls/required must be booleans")
        validated.append(entry)

    digest = sha256_canonical({"schema_version": parsed.get("schema_version", 1), "tests": validated})
    return TestPlanParseResult(status="present", tests=tuple(validated), test_plan_digest=digest)


@dataclass(frozen=True)
class DeliveryRefs:
    """Extracted candidate delivery references prior to GitHub object verification."""

    requests: tuple[dict[str, Any], ...]
    pr_numbers: tuple[int, ...]
    short_shas: tuple[str, ...]
    has_conflict: bool
    conflict_reason: str | None


def extract_delivery_refs(body: str, non_publisher_comments: list[dict[str, Any]]) -> DeliveryRefs:
    """Parse structured review-request YAML blocks, PR references, and SHAs."""
    texts = [body or ""] + [str(c.get("body") or "") for c in non_publisher_comments]
    requests: list[dict[str, Any]] = []
    pr_numbers: list[int] = []
    short_shas: list[str] = []

    for text in texts:
        for match in _YAML_FENCE_RE.finditer(text):
            try:
                parsed = parse_yaml_subset(match.group(1))
            except ParseError:
                continue
            if "head_sha" in parsed or "base_sha" in parsed or "pull_request" in parsed:
                if "tests" not in parsed:
                    requests.append(parsed)
                    pr_val = parsed.get("pull_request")
                    if isinstance(pr_val, int) and pr_val > 0 and pr_val not in pr_numbers:
                        pr_numbers.append(pr_val)
        for m in _PR_EXPLICIT_RE.finditer(text):
            num_str = next((g for g in m.groups() if g), None)
            if num_str:
                num = int(num_str)
                if num not in pr_numbers:
                    pr_numbers.append(num)
        for m in _SHORT_SHA_REF_RE.finditer(text):
            short_shas.append(m.group(1).lower())

    # Check conflicts among structured requests that carry head_sha.
    head_shas: set[str] = set()
    base_shas: set[str] = set()
    for req in requests:
        head = req.get("head_sha")
        base = req.get("base_sha")
        if isinstance(head, str) and _SHA40_RE.fullmatch(head.strip()):
            head_shas.add(head.strip().lower())
        elif isinstance(head, str) and re.fullmatch(r"[0-9a-f]{7,39}", head.strip(), re.IGNORECASE):
            short_shas.append(head.strip().lower())
        if isinstance(base, str) and _SHA40_RE.fullmatch(base.strip()):
            base_shas.add(base.strip().lower())
        elif isinstance(base, str) and re.fullmatch(r"[0-9a-f]{7,39}", base.strip(), re.IGNORECASE):
            short_shas.append(base.strip().lower())

    # If multiple requests specify different heads in the same issue/comment thread, inspect whether later request
    # explicitly addresses prior findings or conflicts across requests.
    has_conflict = len(head_shas) > 1 and not any(req.get("addresses") for req in requests[1:])
    conflict_reason = None
    if has_conflict:
        conflict_reason = f"Multiple conflicting head_sha values found: {sorted(head_shas)}"
    elif len(pr_numbers) > 1 and not head_shas:
        has_conflict = True
        conflict_reason = f"Multiple PR numbers referenced without a single authoritative head_sha: {pr_numbers}"

    return DeliveryRefs(
        requests=tuple(requests),
        pr_numbers=tuple(pr_numbers),
        short_shas=tuple(dict.fromkeys(short_shas)),
        has_conflict=has_conflict,
        conflict_reason=conflict_reason,
    )


@dataclass(frozen=True)
class ApprovalStatus:
    """Verified maintainer approval state bound to criteria_digest and test_plan_digest."""

    criteria_approved: bool
    test_plan_approved: bool
    approving_actor: str | None
    approval_comment_id: int | None
    approved_criteria_digest: str | None
    approved_test_plan_digest: str | None
    status: str  # verified | pending | invalidated_by_criteria_edit | invalidated_by_plan_edit | invalidated_by_both


def extract_maintainer_approvals(
    comments: list[dict[str, Any]],
    authorized_actors: dict[str, bool],
    current_criteria_digest: str,
    current_test_plan_digest: str,
) -> ApprovalStatus:
    """Find the latest digest-bound approval posted by an authorized maintainer comment.

    Self-written approval text inside the Issue body, ordinary comments without
    digest-bound directives, and comments from unauthorized actors grant zero approval.
    """
    latest_criteria_approval: tuple[str, str, int] | None = None
    latest_plan_approval: tuple[str, str, int] | None = None

    for comment in comments:
        user = comment.get("user") or {}
        login = str(user.get("login") or "")
        if not authorized_actors.get(login, False):
            continue
        body = str(comment.get("body") or "")
        comment_id = int(comment.get("id") or 0)
        for directive in _APPROVE_DIRECTIVE_RE.finditer(body):
            # Capture the directive line and up to 4 following lines for multi-line digest pairs.
            start = directive.start()
            tail_lines = body[start:].splitlines()[:5]
            block = "\n".join(tail_lines)
            crit_m = _CRITERIA_DIGEST_KV_RE.search(block)
            plan_m = _PLAN_DIGEST_KV_RE.search(block)
            if crit_m:
                latest_criteria_approval = (crit_m.group(1).lower(), login, comment_id)
            if plan_m:
                latest_plan_approval = (plan_m.group(1).lower(), login, comment_id)

    crit_ok = bool(
        latest_criteria_approval
        and current_criteria_digest
        and latest_criteria_approval[0] == current_criteria_digest.lower()
    )
    plan_ok = bool(
        latest_plan_approval
        and current_test_plan_digest
        and latest_plan_approval[0] == current_test_plan_digest.lower()
    )

    if crit_ok and plan_ok:
        status = "verified"
    elif latest_criteria_approval and not crit_ok and latest_plan_approval and not plan_ok:
        status = "invalidated_by_both"
    elif latest_criteria_approval and not crit_ok:
        status = "invalidated_by_criteria_edit"
    elif latest_plan_approval and not plan_ok:
        status = "invalidated_by_plan_edit"
    else:
        status = "pending"

    approving_actor = None
    approval_comment_id = None
    if crit_ok and latest_criteria_approval:
        approving_actor = latest_criteria_approval[1]
        approval_comment_id = latest_criteria_approval[2]
    elif plan_ok and latest_plan_approval:
        approving_actor = latest_plan_approval[1]
        approval_comment_id = latest_plan_approval[2]

    return ApprovalStatus(
        criteria_approved=crit_ok,
        test_plan_approved=plan_ok,
        approving_actor=approving_actor,
        approval_comment_id=approval_comment_id,
        approved_criteria_digest=latest_criteria_approval[0] if latest_criteria_approval else None,
        approved_test_plan_digest=latest_plan_approval[0] if latest_plan_approval else None,
        status=status,
    )


def detect_repo_artifacts(
    body: str,
    non_publisher_comments: list[dict[str, Any]],
    delivery_refs: DeliveryRefs,
    criteria: list[dict[str, str]],
    test_plan: TestPlanParseResult,
) -> dict[str, bool]:
    """Deterministic guard checking whether any valid repository review artifacts exist."""
    all_text = "\n".join([body or ""] + [str(c.get("body") or "") for c in non_publisher_comments])
    has_commits_or_prs = bool(
        delivery_refs.requests
        or delivery_refs.pr_numbers
        or delivery_refs.short_shas
        or _SHA40_RE.search(all_text)
    )
    has_ac_criteria = len(criteria) > 0
    has_test_plan_or_delivery = test_plan.status in {"present", "empty"} or has_commits_or_prs
    return {
        "has_linked_commits_or_prs": has_commits_or_prs,
        "has_ac_criteria": has_ac_criteria,
        "has_test_plan_or_delivery": has_test_plan_or_delivery,
        "has_any_repo_artifact": has_commits_or_prs or has_ac_criteria or has_test_plan_or_delivery,
    }


def compute_review_key(packet_core: dict[str, Any]) -> str:
    """Compute a deterministic revision-bound review key from canonical packet inputs."""
    return sha256_canonical(packet_core)[:24]

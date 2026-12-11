"""CLI and stage orchestrators (collect, review, publish) for the fail-closed PR duplicate gate."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

from .config import ConfigError, PrGateConfig, load_config
from .github_api import BudgetLedgerError, GitHubAPIError, GitHubClient
from .guardrails import PrGatePublishDecision, render_fail_closed_notice, validate_and_render_pr_gate
from .provider import build_pr_gate_prompts, call_provider_pr_gate
from .sanitizer import generate_nonce, sha256_canonical

_DEFAULT_WORKFLOW_FILE = "pr-duplicate-gate.yml"


def _write_github_outputs(outputs: dict[str, str], output_path: str | None) -> None:
    if not output_path:
        return
    with Path(output_path).open("a", encoding="utf-8") as fh:
        for key, value in outputs.items():
            clean_val = str(value).replace("\r", " ").replace("\n", " ")
            fh.write(f"{key}={clean_val}\n")


def run_collect(
    config: PrGateConfig,
    github: GitHubClient,
    pr_number: int,
    event_name: str,
    expected_head_sha: str = "",
    force_rereview: bool = False,
    now_utc: dt.datetime | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Stage 1: Collect candidate PR diff, Open PRs, recently merged PRs, and Open/Closed Issues."""
    owner, repo = config.owner_repo
    if config.disabled:
        packet = {
            "status": "disabled",
            "repository": config.repository,
            "pr_number": pr_number,
            "base_sha": "",
            "head_sha": "",
            "snapshot_digest": "",
            "review_key": f"disabled-pr-{pr_number}",
            "open_prs": {"examined_count": 0, "truncated": False, "records": []},
            "merged_prs": {"examined_count": 0, "window_days": config.pr_gate.merged_pr_window_days, "max_items": config.pr_gate.merged_pr_max, "truncated": False, "records": []},
            "historical_issues": {"examined_count": 0, "pages_fetched": 0, "per_page": config.pr_gate.per_page, "truncated": False, "records": []},
        }
        return packet, {"should_review": "false", "head_sha": "", "skip_reason": "pipeline_disabled"}

    pr_data = github.get_pull_request(owner, repo, pr_number)
    base_sha = str(((pr_data.get("base") or {}).get("sha")) or "").lower()
    head_sha = str(((pr_data.get("head") or {}).get("sha")) or "").lower()
    head_repo_full = str((((pr_data.get("head") or {}).get("repo")) or {}).get("full_name") or "")
    is_fork = bool(head_repo_full) and head_repo_full.lower() != config.repository.lower()
    if not head_repo_full and (pr_data.get("head") or {}).get("repo") is None:
        is_fork = True

    pr_title = str(pr_data.get("title") or "")
    pr_body = str(pr_data.get("body") or "")

    empty_open = {"examined_count": 0, "pages_fetched": 0, "max_items": config.pr_gate.open_pr_max, "truncated": False, "records": []}
    empty_merged = {
        "examined_count": 0,
        "pages_fetched": 0,
        "window_days": config.pr_gate.merged_pr_window_days,
        "max_items": config.pr_gate.merged_pr_max,
        "truncated": False,
        "records": [],
    }
    empty_issues = {
        "examined_count": 0,
        "pages_fetched": 0,
        "per_page": config.pr_gate.per_page,
        "max_issues": config.pr_gate.max_historical_issues,
        "truncated": False,
        "records": [],
    }

    if event_name == "workflow_dispatch" and expected_head_sha.strip():
        if expected_head_sha.strip().lower() != head_sha:
            packet = {
                "status": "head_sha_drift",
                "reason": f"Expected head_sha {expected_head_sha.strip().lower()} does not match live PR head {head_sha}",
                "repository": config.repository,
                "pr_number": pr_number,
                "event_name": event_name,
                "is_fork": is_fork,
                "base_sha": base_sha,
                "head_sha": head_sha,
                "snapshot_digest": sha256_canonical({"pr": pr_number, "head_sha": head_sha}),
                "review_key": sha256_canonical({"pr": pr_number, "head_sha": head_sha, "ver": config.reviewer_version})[:16],
                "open_prs": empty_open,
                "merged_prs": empty_merged,
                "historical_issues": empty_issues,
            }
            return packet, {"should_review": "false", "head_sha": head_sha, "skip_reason": "head_sha_drift"}

    if is_fork and event_name != "workflow_dispatch":
        packet = {
            "status": "unverified_fork_handoff",
            "reason": "Fork PR cannot access model secrets on pull_request; maintainer workflow_dispatch bound to head_sha is required.",
            "repository": config.repository,
            "pr_number": pr_number,
            "event_name": event_name,
            "is_fork": True,
            "base_sha": base_sha,
            "head_sha": head_sha,
            "snapshot_digest": sha256_canonical({"pr": pr_number, "head_sha": head_sha, "fork": True}),
            "review_key": sha256_canonical({"pr": pr_number, "head_sha": head_sha, "fork": True})[:16],
            "open_prs": empty_open,
            "merged_prs": empty_merged,
            "historical_issues": empty_issues,
        }
        return packet, {"should_review": "false", "head_sha": head_sha, "skip_reason": "unverified_fork_handoff"}

    pr_files = github.fetch_pr_files(
        owner,
        repo,
        pr_number,
        max_files=config.pr_gate.max_diff_files,
        max_diff_chars=config.pr_gate.max_diff_chars,
    )
    open_prs = github.fetch_open_prs(
        owner,
        repo,
        exclude_pr_number=pr_number,
        max_items=config.pr_gate.open_pr_max,
        max_pages=config.pr_gate.open_pr_max_pages,
        per_page=config.pr_gate.per_page,
    )
    merged_prs = github.fetch_recently_merged_prs(
        owner,
        repo,
        exclude_pr_number=pr_number,
        window_days=config.pr_gate.merged_pr_window_days,
        max_items=config.pr_gate.merged_pr_max,
        max_pages=config.pr_gate.merged_pr_max_pages,
        per_page=config.pr_gate.per_page,
        now_utc=now_utc,
    )
    historical_issues = github.fetch_historical_issues(
        owner,
        repo,
        max_issues=config.pr_gate.max_historical_issues,
        max_pages=config.pr_gate.issue_max_pages,
        per_page=config.pr_gate.per_page,
    )

    truncated_parts: list[str] = []
    if pr_files["truncated"]:
        truncated_parts.append(f"pr_files(max={config.pr_gate.max_diff_files})")
    if open_prs["truncated"]:
        truncated_parts.append(f"open_prs(max={config.pr_gate.open_pr_max})")
    if merged_prs["truncated"]:
        truncated_parts.append(f"merged_prs(window={config.pr_gate.merged_pr_window_days}d,max={config.pr_gate.merged_pr_max})")
    if historical_issues["truncated"]:
        truncated_parts.append(f"historical_issues(max={config.pr_gate.max_historical_issues})")

    snapshot_digest = sha256_canonical(
        {
            "pr_number": pr_number,
            "base_sha": base_sha,
            "head_sha": head_sha,
            "changed_files": pr_files["changed_files"],
            "open_pr_numbers": [r["number"] for r in open_prs["records"]],
            "merged_pr_numbers": [r["number"] for r in merged_prs["records"]],
            "issue_numbers": [r["number"] for r in historical_issues["records"]],
        }
    )
    review_key = sha256_canonical(
        {
            "repository": config.repository,
            "pr_number": pr_number,
            "head_sha": head_sha,
            "snapshot_digest": snapshot_digest,
            "model": config.provider.model,
            "reviewer_version": config.reviewer_version,
            "force": force_rereview,
        }
    )[:16]

    status = "corpus_truncated" if truncated_parts else "ready"
    reason = f"Truncated corpus segments: {', '.join(truncated_parts)}" if truncated_parts else "corpus_ready"

    packet = {
        "status": status,
        "reason": reason,
        "repository": config.repository,
        "pr_number": pr_number,
        "event_name": event_name,
        "is_fork": is_fork,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "pr_title": pr_title,
        "pr_body": pr_body,
        "changed_files": pr_files["changed_files"],
        "diff_text": pr_files["diff_text"],
        "files_truncated": pr_files["truncated"],
        "open_prs": open_prs,
        "merged_prs": merged_prs,
        "historical_issues": historical_issues,
        "snapshot_digest": snapshot_digest,
        "review_key": review_key,
    }
    return packet, {
        "should_review": "true" if status == "ready" else "false",
        "head_sha": head_sha,
        "skip_reason": "" if status == "ready" else "corpus_truncated",
    }


def run_review(
    config: PrGateConfig,
    github: GitHubClient | None,
    packet: dict[str, Any],
    api_key: str,
    current_run_id: int | None = None,
    workflow_file: str = _DEFAULT_WORKFLOW_FILE,
    transport: Callable[[str, dict[str, str], bytes, int], tuple[int, bytes]] | None = None,
    billing_classifier: Callable[[dict[str, Any]], str | None] | None = None,
    now_utc: dt.datetime | None = None,
) -> dict[str, Any]:
    """Stage 2: Enforce conservative daily UTC budget ledger and invoke model provider."""
    if packet.get("status") != "ready":
        return {
            "status": str(packet.get("status") or "unavailable"),
            "reason": str(packet.get("reason") or "collect_not_ready"),
            "billing_class": "non_billed",
            "calls_made": 0,
            "payload": None,
        }

    owner, repo = config.owner_repo
    utc_date = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).date().isoformat()
    if github is not None:
        try:
            started_today = github.count_utc_day_paid_reviews(
                owner=owner,
                repo=repo,
                workflow_file=workflow_file,
                current_run_id=current_run_id,
                utc_date=utc_date,
                billing_classifier=billing_classifier,
            )
        except (BudgetLedgerError, GitHubAPIError) as exc:
            return {
                "status": "budget_exhausted",
                "reason": f"ledger_verification_failed:{exc}",
                "billing_class": "non_billed",
                "model": config.provider.model,
                "calls_made": 0,
                "usage": {},
                "payload": None,
            }
        max_runs = config.budget.conservative_max_paid_reviews_per_day
        projected_spend = (started_today + 1) * config.budget.max_cost_usd_per_review
        if started_today >= max_runs or projected_spend > config.budget.daily_budget_usd + 1e-9:
            return {
                "status": "budget_exhausted",
                "reason": f"daily_budget_cap_reached:started_today={started_today},max={max_runs}",
                "billing_class": "non_billed",
                "model": config.provider.model,
                "calls_made": 0,
                "usage": {},
                "payload": None,
            }

    nonce = generate_nonce()
    system_prompt, user_prompt, _prompt_truncated = build_pr_gate_prompts(
        packet=packet,
        nonce=nonce,
        max_input_tokens=config.budget.max_input_tokens,
    )
    return call_provider_pr_gate(
        config=config,
        api_key=api_key,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        transport=transport,
    )


def run_publish(
    config: PrGateConfig,
    github: GitHubClient,
    packet: dict[str, Any],
    review_result: dict[str, Any],
    actions_run_url: str,
) -> PrGatePublishDecision:
    """Stage 3: Recheck live PR head SHA, validate guardrails/citations, post comment, and return fail-closed decision."""
    owner, repo = config.owner_repo
    pr_number = int(packet["pr_number"])

    packet_status = str(packet.get("status") or "unavailable")
    if packet_status in {"disabled", "unverified_fork_handoff", "corpus_truncated", "head_sha_drift"}:
        decision = render_fail_closed_notice(
            abnormal_status=packet_status,
            detail=str(packet.get("reason") or packet_status),
            packet=packet,
            config=config,
            actions_run_url=actions_run_url,
        )
    else:
        live_pr = github.get_pull_request(owner, repo, pr_number)
        live_head = str(((live_pr.get("head") or {}).get("sha")) or "").lower()
        if live_head != str(packet.get("head_sha") or "").lower():
            decision = render_fail_closed_notice(
                abnormal_status="head_sha_drift",
                detail=f"PR head SHA drifted from {packet.get('head_sha')} to {live_head}",
                packet=packet,
                config=config,
                actions_run_url=actions_run_url,
            )
        elif review_result.get("status") != "ok" or not isinstance(review_result.get("payload"), dict):
            abnormal = "budget_exhausted" if review_result.get("status") == "budget_exhausted" else "model_unavailable"
            decision = render_fail_closed_notice(
                abnormal_status=abnormal,
                detail=str(review_result.get("reason") or abnormal),
                packet=packet,
                config=config,
                actions_run_url=actions_run_url,
            )
        else:
            decision = validate_and_render_pr_gate(
                model_payload=review_result["payload"],
                packet=packet,
                config=config,
                actions_run_url=actions_run_url,
            )

    try:
        github.upsert_pr_gate_comment(owner, repo, pr_number, decision.comment_body, config)
    except GitHubAPIError as exc:
        if exc.status in {403, 404} and packet.get("is_fork"):
            print(f"Skipping PR comment on fork PR due to token scope (HTTP {exc.status})", file=sys.stderr)
        else:
            print(f"Warning: failed to post PR gate comment: {exc}", file=sys.stderr)

    if packet.get("event_name") == "workflow_dispatch" and packet.get("head_sha"):
        state = "success" if decision.check_passed else "failure"
        desc = (
            "No functional duplicates found across PR/Issue corpus."
            if decision.check_passed
            else f"Blocked ({decision.abnormal_status if not decision.check_passed and decision.abnormal_status != 'none' else decision.decision})."
        )
        try:
            github.create_commit_status(
                owner=owner,
                repo=repo,
                sha=str(packet["head_sha"]),
                context=config.pr_gate.status_check_name,
                state=state,
                description=desc,
                target_url=actions_run_url,
            )
        except GitHubAPIError as exc:
            print(f"Warning: failed to post commit status: {exc}", file=sys.stderr)

    return decision


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fail-closed PR duplicate-functionality merge gate CLI")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("collect", "review", "publish"):
        sp = sub.add_parser(name)
        sp.add_argument("--config", default=".github/issue-acceptance/config.json")
        sp.add_argument("--work-dir", required=True)
        if name == "review":
            sp.add_argument("--workflow-file", default=_DEFAULT_WORKFLOW_FILE)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    gh_token = os.environ.get("GITHUB_TOKEN", "")
    run_id_raw = os.environ.get("GITHUB_RUN_ID", "")
    run_id = int(run_id_raw) if run_id_raw.isdigit() else None
    server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    actions_run_url = (
        f"{server_url}/{config.repository}/actions/runs/{run_id}"
        if run_id is not None
        else f"{server_url}/{config.repository}/actions"
    )

    if args.command == "collect":
        pr_number = int(os.environ.get("PR_NUMBER") or os.environ.get("INPUT_PR_NUMBER") or "0")
        event_name = os.environ.get("GITHUB_EVENT_NAME", "").strip()
        expected_head_sha = os.environ.get("INPUT_HEAD_SHA", "").strip()
        force_rereview = os.environ.get("INPUT_FORCE_REREVIEW", "").strip().lower() == "true"

        github = GitHubClient(token=gh_token)
        try:
            packet, outputs = run_collect(
                config=config,
                github=github,
                pr_number=pr_number,
                event_name=event_name,
                expected_head_sha=expected_head_sha,
                force_rereview=force_rereview,
            )
        except GitHubAPIError as exc:
            packet = {
                "status": "model_unavailable",
                "reason": f"collect_api_error:{exc}",
                "repository": config.repository,
                "pr_number": pr_number,
                "event_name": event_name,
                "is_fork": False,
                "base_sha": "",
                "head_sha": expected_head_sha,
                "snapshot_digest": "",
                "review_key": f"collect-error-pr-{pr_number}",
                "open_prs": {"examined_count": 0, "truncated": False, "records": []},
                "merged_prs": {"examined_count": 0, "window_days": config.pr_gate.merged_pr_window_days, "max_items": config.pr_gate.merged_pr_max, "truncated": False, "records": []},
                "historical_issues": {"examined_count": 0, "pages_fetched": 0, "per_page": config.pr_gate.per_page, "truncated": False, "records": []},
            }
            outputs = {"should_review": "false", "head_sha": expected_head_sha, "skip_reason": "collect_api_error"}
        (work_dir / "pr-collect-packet.json").write_text(json.dumps(packet, indent=2), encoding="utf-8")
        _write_github_outputs(outputs, os.environ.get("GITHUB_OUTPUT"))
        return 0

    packet = json.loads((work_dir / "pr-collect-packet.json").read_text(encoding="utf-8"))

    if args.command == "review":
        github = GitHubClient(token=gh_token) if gh_token else None
        api_key = os.environ.get(config.provider.api_key_secret_name, "") or os.environ.get("REVIEW_API_KEY", "")
        result = run_review(
            config=config,
            github=github,
            packet=packet,
            api_key=api_key,
            current_run_id=run_id,
            workflow_file=args.workflow_file,
        )
        billing_class = str(result.get("billing_class") or "potentially_billed")
        print(f"::notice title=pr-duplicate-gate-billing::billing_class={billing_class}")
        _write_github_outputs({"billing_class": billing_class}, os.environ.get("GITHUB_OUTPUT"))
        (work_dir / "pr-review-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return 0

    if args.command == "publish":
        review_path = work_dir / "pr-review-result.json"
        if review_path.is_file():
            review_result = json.loads(review_path.read_text(encoding="utf-8"))
        else:
            review_result = {"status": "unavailable", "reason": "missing_review_result_artifact"}

        github = GitHubClient(token=gh_token)
        try:
            decision = run_publish(
                config=config,
                github=github,
                packet=packet,
                review_result=review_result,
                actions_run_url=actions_run_url,
            )
            print(
                f"PR gate decision={decision.decision} check_passed={decision.check_passed} "
                f"abnormal_status={decision.abnormal_status}"
            )
            return 0 if decision.check_passed else 1
        except GitHubAPIError as exc:
            print(f"GitHub PR gate publish error: {exc}", file=sys.stderr)
            return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

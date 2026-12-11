"""Pure-stdlib GitHub REST API client, PR/Issue corpus collector, and fail-closed UTC-day budget ledger."""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import PrGateConfig

PR_GATE_MARKER_RE = re.compile(r"<!--\s*pr-duplicate-gate:key=([a-zA-Z0-9_-]+)\s*-->")
_ISO_TS_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
_TRANSIENT_CODES = {429, 500, 502, 503, 504}


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub API request fails unexpectedly."""

    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status


class BudgetLedgerError(RuntimeError):
    """Raised when daily UTC budget ledger history is incomplete, truncated, malformed, or unavailable."""


def _ledger_id(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise BudgetLedgerError(f"Invalid {label} ID")
    return value


def _parse_utc_timestamp(value: Any, label: str) -> dt.datetime:
    """Parse an explicit timezone-aware ISO-8601 timestamp into UTC."""
    if not isinstance(value, str) or not _ISO_TS_RE.fullmatch(value):
        raise BudgetLedgerError(f"Missing or invalid {label} timestamp")
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise BudgetLedgerError(f"Invalid {label} timestamp") from exc


class _StrictGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirects outside api.github.com and strip Authorization headers."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "api.github.com":
            raise GitHubAPIError(code, f"Blocked redirect to unapproved host: {parsed.hostname}")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and "Authorization" in new_req.headers:
            new_req.remove_header("Authorization")
        return new_req


def is_verified_publisher_pr_comment(comment: dict[str, Any], config: PrGateConfig) -> bool:
    """Verify BOTH trusted GitHub identity metadata and the PR gate marker."""
    body = str(comment.get("body") or "")
    if not PR_GATE_MARKER_RE.search(body):
        return False

    user = comment.get("user") or {}
    login = str(user.get("login") or "")
    actor_type = str(user.get("type") or "")
    user_id = user.get("id")
    pub = config.publisher_identity

    if actor_type != pub.expected_actor_type:
        return False
    if login != pub.expected_bot_login:
        return False
    if pub.expected_bot_user_id is not None:
        if user_id is None or int(user_id) != pub.expected_bot_user_id:
            return False
    if pub.expected_app_id is not None:
        app_id = (comment.get("performed_via_github_app") or {}).get("id")
        if app_id is None or int(app_id) != pub.expected_app_id:
            return False
    return True


class GitHubClient:
    """Minimal stdlib GitHub REST API client with pluggable transport for offline testing."""

    def __init__(
        self,
        token: str,
        api_base: str = "https://api.github.com",
        transport: Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes, dict[str, str]]] | None = None,
        timeout_seconds: int = 30,
    ) -> None:
        parsed = urllib.parse.urlparse(api_base)
        if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "api.github.com":
            raise ValueError(f"Unsupported GitHub API base: {api_base!r}")
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._transport = transport
        self._timeout = timeout_seconds
        self._opener = urllib.request.build_opener(_StrictGitHubRedirectHandler())

    def request_json(
        self,
        method: str,
        path_or_url: str,
        payload: dict[str, Any] | None = None,
        accept: str = "application/vnd.github+json",
    ) -> Any:
        status, raw_bytes, _headers = self._request_raw(method, path_or_url, payload, accept=accept)
        if not raw_bytes:
            return {}
        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise GitHubAPIError(status, f"Malformed JSON from GitHub API: {exc}") from exc

    def _request_raw(
        self,
        method: str,
        path_or_url: str,
        payload: dict[str, Any] | None = None,
        accept: str = "application/vnd.github+json",
    ) -> tuple[int, bytes, dict[str, str]]:
        if path_or_url.startswith("https://"):
            url = path_or_url
            parsed = urllib.parse.urlparse(url)
            if (parsed.hostname or "").lower() != "api.github.com":
                raise GitHubAPIError(None, f"Blocked non-GitHub API URL: {url}")
        else:
            url = f"{self._api_base}/{path_or_url.lstrip('/')}"

        headers = {
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "synthetic-population-pr-gate/0.4.0",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        body_bytes = None
        if payload is not None:
            body_bytes = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last_err: Exception | None = None
        for attempt in range(2):
            if self._transport is not None:
                status, data, resp_headers = self._transport(method, url, headers, body_bytes)
                if 200 <= status < 300:
                    return status, data, resp_headers
                if status in _TRANSIENT_CODES and attempt == 0:
                    continue
                raise GitHubAPIError(status, f"GitHub API {method} {url} failed with HTTP {status}")

            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
            try:
                with self._opener.open(req, timeout=self._timeout) as resp:
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    return resp.status, resp.read(), resp_headers
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
                if exc.code in _TRANSIENT_CODES and attempt == 0:
                    time.sleep(1.0)
                    last_err = exc
                    continue
                raise GitHubAPIError(exc.code, f"GitHub API {method} {url} HTTP {exc.code}: {err_body}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_err = exc
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                raise GitHubAPIError(None, f"GitHub API {method} {url} transport error: {exc}") from exc

        raise GitHubAPIError(None, f"GitHub API request failed: {last_err}")

    def get_pull_request(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        data = self.request_json("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
        if not isinstance(data, dict):
            raise GitHubAPIError(None, f"Malformed PR payload for #{pr_number}")
        return data

    def fetch_pr_files(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        max_files: int = 60,
        max_diff_chars: int = 24000,
        per_page: int = 100,
    ) -> dict[str, Any]:
        """Paginate changed files and bounded patch text for a PR, marking truncation explicitly."""
        changed_files: list[str] = []
        diff_chunks: list[str] = []
        pages_fetched = 0
        truncated = False
        used_chars = 0
        max_pages = max(1, (max_files + per_page - 1) // per_page)

        for page in range(1, max_pages + 1):
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/pulls/{pr_number}/files?per_page={per_page}&page={page}",
            )
            pages_fetched += 1
            if not isinstance(batch, list):
                raise GitHubAPIError(None, "Malformed PR files response")
            if not batch:
                break
            for idx, item in enumerate(batch):
                if len(changed_files) >= max_files:
                    truncated = True
                    break
                fname = str(item.get("filename") or "")
                status = str(item.get("status") or "modified")
                patch = str(item.get("patch") or "")
                if fname:
                    changed_files.append(fname)
                chunk = f"--- {fname} ({status}) ---\n{patch[:1500]}"
                if used_chars + len(chunk) <= max_diff_chars:
                    diff_chunks.append(chunk)
                    used_chars += len(chunk)
                else:
                    remaining = max_diff_chars - used_chars
                    if remaining > 40:
                        diff_chunks.append(chunk[:remaining] + "\n[DIFF_TRUNCATED]")
                    used_chars = max_diff_chars
            if truncated:
                break
            if len(batch) < per_page:
                break
            if page == max_pages:
                truncated = True
                break

        return {
            "changed_files": changed_files,
            "diff_text": "\n".join(diff_chunks),
            "file_count": len(changed_files),
            "pages_fetched": pages_fetched,
            "truncated": truncated,
        }

    def fetch_open_prs(
        self,
        owner: str,
        repo: str,
        exclude_pr_number: int,
        max_items: int = 100,
        max_pages: int = 2,
        per_page: int = 50,
    ) -> dict[str, Any]:
        """Collect bounded Open PRs excluding the candidate PR itself."""
        records: list[dict[str, Any]] = []
        pages_fetched = 0
        truncated = False

        for page in range(1, max_pages + 1):
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/pulls?state=open&sort=updated&direction=desc&per_page={per_page}&page={page}",
            )
            pages_fetched += 1
            if not isinstance(batch, list):
                raise GitHubAPIError(None, "Malformed Open PRs response")
            if not batch:
                break
            for idx, item in enumerate(batch):
                number = int(item.get("number") or 0)
                if number == exclude_pr_number:
                    continue
                if len(records) >= max_items:
                    truncated = True
                    break
                records.append(
                    {
                        "number": number,
                        "state": "open",
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("html_url") or f"https://github.com/{owner}/{repo}/pull/{number}"),
                        "body_excerpt": str(item.get("body") or "")[:600],
                        "updated_at": str(item.get("updated_at") or ""),
                    }
                )
            if truncated:
                break
            if len(batch) < per_page:
                break
            if page == max_pages:
                truncated = True
                break

        return {
            "records": records,
            "examined_count": len(records),
            "pages_fetched": pages_fetched,
            "max_items": max_items,
            "truncated": truncated,
        }

    def fetch_recently_merged_prs(
        self,
        owner: str,
        repo: str,
        exclude_pr_number: int,
        window_days: int = 90,
        max_items: int = 100,
        max_pages: int = 4,
        per_page: int = 50,
        now_utc: dt.datetime | None = None,
    ) -> dict[str, Any]:
        """Collect recently merged PRs within the configured day/count window."""
        now = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
        cutoff = now - dt.timedelta(days=window_days)
        records: list[dict[str, Any]] = []
        pages_fetched = 0
        truncated = False
        reached_window_boundary = False

        for page in range(1, max_pages + 1):
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={per_page}&page={page}",
            )
            pages_fetched += 1
            if not isinstance(batch, list):
                raise GitHubAPIError(None, "Malformed Closed PRs response")
            if not batch:
                break
            for item in batch:
                updated_raw = item.get("updated_at")
                if isinstance(updated_raw, str) and _ISO_TS_RE.fullmatch(updated_raw):
                    updated_dt = _parse_utc_timestamp(updated_raw, "closed PR updated_at")
                    if updated_dt < cutoff:
                        reached_window_boundary = True
                        break

                number = int(item.get("number") or 0)
                if number == exclude_pr_number:
                    continue
                merged_raw = item.get("merged_at")
                if not isinstance(merged_raw, str) or not merged_raw:
                    continue
                merged_dt = _parse_utc_timestamp(merged_raw, "PR merged_at")
                if merged_dt < cutoff:
                    continue
                if len(records) >= max_items:
                    truncated = True
                    break
                records.append(
                    {
                        "number": number,
                        "state": "merged",
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("html_url") or f"https://github.com/{owner}/{repo}/pull/{number}"),
                        "body_excerpt": str(item.get("body") or "")[:600],
                        "merged_at": merged_raw,
                    }
                )
            if truncated or reached_window_boundary:
                break
            if len(batch) < per_page:
                break
            if page == max_pages:
                truncated = True
                break

        return {
            "records": records,
            "examined_count": len(records),
            "pages_fetched": pages_fetched,
            "window_days": window_days,
            "max_items": max_items,
            "truncated": truncated,
        }

    def fetch_historical_issues(
        self,
        owner: str,
        repo: str,
        max_issues: int = 200,
        max_pages: int = 4,
        per_page: int = 50,
    ) -> dict[str, Any]:
        """Fetch bounded Open and Closed repository Issues (excluding PRs)."""
        records: list[dict[str, Any]] = []
        pages_fetched = 0
        truncated = False
        oldest_updated: str | None = None
        newest_updated: str | None = None

        for page in range(1, max_pages + 1):
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/issues?state=all&sort=updated&direction=desc&per_page={per_page}&page={page}",
            )
            pages_fetched += 1
            if not isinstance(batch, list):
                raise GitHubAPIError(None, "Malformed Issues response")
            if not batch:
                break
            for item in batch:
                if "pull_request" in item:
                    continue
                if len(records) >= max_issues:
                    truncated = True
                    break
                number = int(item.get("number") or 0)
                updated = str(item.get("updated_at") or "")
                if updated:
                    if newest_updated is None or updated > newest_updated:
                        newest_updated = updated
                    if oldest_updated is None or updated < oldest_updated:
                        oldest_updated = updated
                records.append(
                    {
                        "number": number,
                        "state": str(item.get("state") or "open"),
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("html_url") or f"https://github.com/{owner}/{repo}/issues/{number}"),
                        "body_excerpt": str(item.get("body") or "")[:600],
                        "updated_at": updated,
                    }
                )
            if truncated:
                break
            if len(batch) < per_page:
                break
            if page == max_pages:
                truncated = True
                break

        return {
            "records": records,
            "examined_count": len(records),
            "pages_fetched": pages_fetched,
            "per_page": per_page,
            "max_issues": max_issues,
            "truncated": truncated,
            "oldest_updated_at": oldest_updated,
            "newest_updated_at": newest_updated,
        }

    def _is_confirmed_non_billed_job(
        self,
        owner: str,
        repo: str,
        job: dict[str, Any],
        max_pages: int = 5,
        per_page: int = 50,
    ) -> bool:
        """Paginate check-run annotations for deterministic billing_class=non_billed."""
        job_id = job.get("id")
        if not job_id:
            return False
        found_classes: set[str] = set()
        for page in range(1, max_pages + 1):
            try:
                batch = self.request_json(
                    "GET",
                    f"/repos/{owner}/{repo}/check-runs/{int(job_id)}/annotations?per_page={per_page}&page={page}",
                )
            except GitHubAPIError:
                return False
            if not isinstance(batch, list):
                return False
            for ann in batch:
                if not isinstance(ann, dict):
                    continue
                if str(ann.get("title") or "").strip() == "pr-duplicate-gate-billing":
                    msg = str(ann.get("message") or "").strip()
                    if msg in {"billing_class=non_billed", "billing_class=potentially_billed"}:
                        found_classes.add(msg)
            if len(batch) < per_page:
                break
            if page == max_pages:
                return False
        return found_classes == {"billing_class=non_billed"}

    def _paginate_counted_collection(
        self,
        path_builder: Callable[[int], str],
        list_key: str,
        label: str,
        per_page: int,
        max_pages: int,
    ) -> list[dict[str, Any]]:
        """Paginate a GitHub Actions collection and fail closed on truncation or total_count mismatch."""
        items: list[dict[str, Any]] = []
        seen_keys: set[tuple[Any, ...]] = set()
        expected_total: int | None = None

        for page in range(1, max_pages + 1):
            resp = self.request_json("GET", path_builder(page))
            if not isinstance(resp, dict):
                raise BudgetLedgerError(f"Malformed {label} response on page {page}: expected JSON object")
            batch = resp.get(list_key)
            if not isinstance(batch, list):
                raise BudgetLedgerError(f"Malformed {label} response on page {page}: missing list '{list_key}'")
            if "total_count" in resp and resp.get("total_count") is not None:
                tc = resp["total_count"]
                if not isinstance(tc, int) or isinstance(tc, bool) or tc < 0:
                    raise BudgetLedgerError(f"Invalid total_count in {label} response on page {page}: {tc!r}")
                expected_total = tc if expected_total is None else max(expected_total, tc)

            added_this_page = 0
            for idx, item in enumerate(batch):
                if not isinstance(item, dict):
                    raise BudgetLedgerError(f"Malformed item in {label} page {page}: expected JSON object")
                item_id = item.get("id")
                dedup_key: tuple[Any, ...] = (
                    ("id", int(item_id))
                    if isinstance(item_id, int) and not isinstance(item_id, bool)
                    else ("pos", page, idx)
                )
                if dedup_key not in seen_keys:
                    seen_keys.add(dedup_key)
                    items.append(item)
                    added_this_page += 1

            if not batch or added_this_page == 0:
                break
            if expected_total is not None and len(items) >= expected_total:
                break
            if expected_total is None and len(batch) < per_page:
                break
            if page == max_pages:
                raise BudgetLedgerError(
                    f"{label} pagination reached max_pages={max_pages} with {len(items)} item(s)"
                    + (f" of expected total_count={expected_total}" if expected_total is not None else "")
                )

        if expected_total is not None and len(items) < expected_total:
            raise BudgetLedgerError(
                f"Incomplete {label} history: collected {len(items)} item(s) but total_count={expected_total}"
            )
        return items

    def count_utc_day_paid_reviews(
        self,
        owner: str,
        repo: str,
        workflow_file: str,
        current_run_id: int | None,
        utc_date: str,
        billing_classifier: Callable[[dict[str, Any]], str | None] | None = None,
        max_run_pages: int = 10,
        max_job_pages: int = 10,
    ) -> int:
        """Count all prior PR gate review jobs in the UTC day, failing closed on incomplete history."""
        encoded_wf = urllib.parse.quote(workflow_file)
        runs = self._paginate_counted_collection(
            path_builder=lambda page: (
                f"/repos/{owner}/{repo}/actions/workflows/{encoded_wf}/runs"
                f"?created=>={utc_date}T00:00:00Z&per_page=100&page={page}"
            ),
            list_key="workflow_runs",
            label="workflow_runs",
            per_page=100,
            max_pages=max_run_pages,
        )
        started_reviews = 0
        for run in runs:
            run_id = _ledger_id(run.get("id"), "workflow run")
            if current_run_id is not None and run_id == int(current_run_id):
                continue
            created_at = _parse_utc_timestamp(run.get("created_at"), "workflow run created_at")
            if created_at.date().isoformat() != utc_date:
                continue
            jobs = self._paginate_counted_collection(
                path_builder=lambda page, rid=run_id: f"/repos/{owner}/{repo}/actions/runs/{rid}/jobs?per_page=100&page={page}",
                list_key="jobs",
                label=f"run_{run_id}_jobs",
                per_page=100,
                max_pages=max_job_pages,
            )
            for job in jobs:
                _ledger_id(job.get("id"), "workflow job")
                job_name = job.get("name")
                if not isinstance(job_name, str) or not job_name.strip():
                    raise BudgetLedgerError("Missing or invalid workflow job name")
                if job_name != "review" and not job_name.endswith("/ review"):
                    continue
                status = job.get("status")
                if not isinstance(status, str) or status not in {
                    "queued", "waiting", "pending", "requested", "in_progress", "completed"
                }:
                    raise BudgetLedgerError("Missing or invalid review job status")
                conclusion = job.get("conclusion")
                if conclusion is not None and (not isinstance(conclusion, str) or not conclusion):
                    raise BudgetLedgerError("Invalid review job conclusion")
                if status != "completed" and conclusion is not None:
                    raise BudgetLedgerError("Conflicting review job status and conclusion")
                started_at = job.get("started_at")
                if started_at is not None:
                    _parse_utc_timestamp(started_at, "review job started_at")
                if status == "completed" and conclusion == "skipped":
                    continue
                if status in {"in_progress", "completed"} or started_at is not None:
                    if status == "completed":
                        if billing_classifier is not None:
                            if billing_classifier(job) == "non_billed":
                                continue
                        elif self._is_confirmed_non_billed_job(owner, repo, job):
                            continue
                    started_reviews += 1
        return started_reviews

    def fetch_all_pr_comments(self, owner: str, repo: str, pr_number: int, per_page: int = 100) -> list[dict[str, Any]]:
        comments: list[dict[str, Any]] = []
        page = 1
        while page <= 50:
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/issues/{pr_number}/comments?per_page={per_page}&page={page}",
            )
            if not isinstance(batch, list) or not batch:
                break
            comments.extend(batch)
            if len(batch) < per_page:
                break
            page += 1
        return comments

    def upsert_pr_gate_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        config: PrGateConfig,
    ) -> dict[str, Any]:
        """Create or update the single verified-publisher PR duplicate gate comment."""
        comments = self.fetch_all_pr_comments(owner, repo, pr_number)
        existing = [c for c in comments if is_verified_publisher_pr_comment(c, config)]
        target_comment_id = int(existing[-1]["id"]) if existing else None

        try:
            if target_comment_id is not None:
                return self.request_json(
                    "PATCH",
                    f"/repos/{owner}/{repo}/issues/comments/{target_comment_id}",
                    payload={"body": body},
                )
            return self.request_json(
                "POST",
                f"/repos/{owner}/{repo}/issues/{pr_number}/comments",
                payload={"body": body},
            )
        except GitHubAPIError as exc:
            if exc.status is None or exc.status >= 500:
                refreshed = self.fetch_all_pr_comments(owner, repo, pr_number)
                for c in reversed(refreshed):
                    if is_verified_publisher_pr_comment(c, config) and str(c.get("body") or "") == body:
                        return c
            raise

    def create_commit_status(
        self,
        owner: str,
        repo: str,
        sha: str,
        context: str,
        state: str,
        description: str,
        target_url: str,
    ) -> dict[str, Any]:
        """Publish a commit status check (used for maintainer workflow_dispatch reruns on fork PRs)."""
        return self.request_json(
            "POST",
            f"/repos/{owner}/{repo}/statuses/{sha}",
            payload={
                "state": state,
                "context": context,
                "description": description[:140],
                "target_url": target_url,
            },
        )

"""Pure-stdlib GitHub REST API client, identity verification, revision resolution, and budget ledger."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .config import PipelineConfig
from .parser import DeliveryRefs

REVIEW_MARKER_RE = re.compile(r"<!--\s*issue-acceptance-review:key=([a-zA-Z0-9_-]+)\s*-->")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
_TRANSIENT_CODES = {429, 500, 502, 503, 504}


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub API request fails unexpectedly."""

    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status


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


@dataclass(frozen=True)
class ActorAuthResult:
    """Authorization decision for an Issue or comment actor."""

    authorized: bool
    actor: str
    actor_type: str
    permission: str
    reason: str


def is_verified_publisher_comment(comment: dict[str, Any], config: PipelineConfig) -> bool:
    """Verify BOTH trusted GitHub identity metadata and the review marker.

    Markers copied into human or unrelated bot comments never match here.
    """
    body = str(comment.get("body") or "")
    if not REVIEW_MARKER_RE.search(body):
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


def extract_review_key_from_comment(comment: dict[str, Any], config: PipelineConfig) -> str | None:
    """Return the review key only if the comment passes verified publisher identity checks."""
    if not is_verified_publisher_comment(comment, config):
        return None
    match = REVIEW_MARKER_RE.search(str(comment.get("body") or ""))
    return match.group(1) if match else None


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
            "User-Agent": "synthetic-population-issue-acceptance/0.2.0",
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

    def get_issue(self, owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        return self.request_json("GET", f"/repos/{owner}/{repo}/issues/{issue_number}")

    def fetch_all_comments(self, owner: str, repo: str, issue_number: int, per_page: int = 100) -> list[dict[str, Any]]:
        comments: list[dict[str, Any]] = []
        page = 1
        while page <= 50:
            batch = self.request_json(
                "GET",
                f"/repos/{owner}/{repo}/issues/{issue_number}/comments?per_page={per_page}&page={page}",
            )
            if not isinstance(batch, list) or not batch:
                break
            comments.extend(batch)
            if len(batch) < per_page:
                break
            page += 1
        return comments

    def check_actor_authorized(
        self,
        owner: str,
        repo: str,
        actor: str,
        actor_id: int | None,
        actor_type: str | None,
        config: PipelineConfig,
        author_association: str | None = None,
        event_name: str | None = None,
    ) -> ActorAuthResult:
        """Check whether the event actor is an authorized collaborator/maintainer or allowlisted bot."""
        resolved_type = (actor_type or "User").strip()
        if resolved_type == "Bot":
            for bot in config.authorized_implementation_bots:
                if bot.login == actor and actor_id is not None and int(actor_id) == bot.user_id:
                    return ActorAuthResult(
                        authorized=True,
                        actor=actor,
                        actor_type="Bot",
                        permission="allowlisted_bot",
                        reason="authorized_implementation_bot",
                    )
            return ActorAuthResult(
                authorized=False,
                actor=actor,
                actor_type="Bot",
                permission="none",
                reason="unverified_or_non_allowlisted_bot",
            )

        try:
            perm_data = self.request_json("GET", f"/repos/{owner}/{repo}/collaborators/{urllib.parse.quote(actor)}/permission")
        except GitHubAPIError as exc:
            if exc.status == 403:
                if event_name == "workflow_dispatch":
                    return ActorAuthResult(
                        authorized=True,
                        actor=actor,
                        actor_type=resolved_type,
                        permission="workflow_dispatch_write",
                        reason="workflow_dispatch_requires_write_permission",
                    )
                assoc = (author_association or "").strip().upper()
                if assoc in {"OWNER", "MEMBER", "COLLABORATOR"}:
                    return ActorAuthResult(
                        authorized=True,
                        actor=actor,
                        actor_type=resolved_type,
                        permission=f"association_{assoc.lower()}",
                        reason="author_association_verified",
                    )
                return ActorAuthResult(
                    authorized=False,
                    actor=actor,
                    actor_type=resolved_type,
                    permission="none",
                    reason="author_association_unauthorized",
                )
            if exc.status == 404:
                return ActorAuthResult(
                    authorized=False,
                    actor=actor,
                    actor_type=resolved_type,
                    permission="none",
                    reason=f"permission_lookup_http_{exc.status}",
                )
            raise

        permission = str(perm_data.get("permission") or "none").lower()
        authorized = permission in set(config.authorized_permission_levels)
        return ActorAuthResult(
            authorized=authorized,
            actor=actor,
            actor_type=resolved_type,
            permission=permission,
            reason="write_permission_verified" if authorized else f"insufficient_permission_{permission}",
        )

    def fetch_historical_issues(
        self,
        owner: str,
        repo: str,
        exclude_issue_number: int,
        max_issues: int = 200,
        max_pages: int = 4,
        per_page: int = 50,
    ) -> dict[str, Any]:
        """Fetch bounded Open and Closed repository Issues for duplicate triage."""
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
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                if "pull_request" in item:
                    continue
                number = int(item.get("number") or 0)
                if number == exclude_issue_number:
                    continue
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
                if len(records) >= max_issues:
                    truncated = True
                    break
            if truncated or len(batch) < per_page:
                if len(batch) >= per_page and page == max_pages:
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

    def resolve_candidate_revisions(
        self,
        owner: str,
        repo: str,
        delivery_refs: DeliveryRefs,
        default_branch: str = "main",
    ) -> dict[str, Any]:
        """Resolve exact base/head SHAs and collect diff/commit facts, or return commitless/needs_clarification."""
        if delivery_refs.has_conflict:
            return {
                "status": "needs_clarification",
                "reason": delivery_refs.conflict_reason or "Conflicting delivery references",
                "base_sha": None,
                "head_sha": None,
                "pull_request": None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": "",
            }

        latest_req = delivery_refs.requests[-1] if delivery_refs.requests else {}
        req_head = str(latest_req.get("head_sha") or "").strip().lower()
        req_base = str(latest_req.get("base_sha") or "").strip().lower()
        pr_number = latest_req.get("pull_request")
        if not isinstance(pr_number, int) and delivery_refs.pr_numbers:
            pr_number = delivery_refs.pr_numbers[-1]

        if not req_head and not isinstance(pr_number, int):
            if delivery_refs.short_shas:
                return {
                    "status": "needs_clarification",
                    "reason": f"Ambiguous short SHA reference(s) without full 40-char SHA: {', '.join(delivery_refs.short_shas)}",
                    "base_sha": None,
                    "head_sha": None,
                    "pull_request": None,
                    "changed_files": [],
                    "commit_messages": [],
                    "diff_text": "",
                    "pr_body": "",
                }
            return {
                "status": "commitless",
                "reason": "No commits or PR linked yet; Issue-level triage only.",
                "base_sha": None,
                "head_sha": None,
                "pull_request": None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": "",
            }

        pr_body = ""
        if isinstance(pr_number, int) and pr_number > 0:
            try:
                pr_data = self.request_json("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
            except GitHubAPIError as exc:
                return {
                    "status": "needs_clarification",
                    "reason": f"Referenced PR #{pr_number} could not be loaded ({exc})",
                    "base_sha": None,
                    "head_sha": None,
                    "pull_request": pr_number,
                    "changed_files": [],
                    "commit_messages": [],
                    "diff_text": "",
                    "pr_body": "",
                }
            pr_head_sha = str(((pr_data.get("head") or {}).get("sha")) or "").lower()
            pr_base_sha = str(((pr_data.get("base") or {}).get("sha")) or "").lower()
            pr_merged = bool(pr_data.get("merged"))
            pr_merge_sha = str(pr_data.get("merge_commit_sha") or "").lower() if pr_merged else ""
            head_repo_full = str((((pr_data.get("head") or {}).get("repo")) or {}).get("full_name") or "")
            if head_repo_full and head_repo_full.lower() != f"{owner}/{repo}".lower():
                return {
                    "status": "needs_clarification",
                    "reason": f"Cross-repository fork PR #{pr_number} ({head_repo_full}) is not authorized for automated candidate checkout",
                    "base_sha": pr_base_sha or None,
                    "head_sha": None,
                    "pull_request": pr_number,
                    "changed_files": [],
                    "commit_messages": [],
                    "diff_text": "",
                    "pr_body": "",
                }
            allowed_pr_heads = {s for s in (pr_head_sha, pr_merge_sha) if s}
            if req_head and allowed_pr_heads and req_head not in allowed_pr_heads:
                return {
                    "status": "needs_clarification",
                    "reason": f"Requested head_sha {req_head} does not match PR #{pr_number} head {pr_head_sha}",
                    "base_sha": pr_base_sha or None,
                    "head_sha": None,
                    "pull_request": pr_number,
                    "changed_files": [],
                    "commit_messages": [],
                    "diff_text": "",
                    "pr_body": "",
                }
            req_head = req_head or pr_head_sha
            req_base = req_base or pr_base_sha
            pr_body = str(pr_data.get("body") or "")

        if not _SHA40_RE.fullmatch(req_head):
            return {
                "status": "needs_clarification",
                "reason": f"Candidate head_sha is not a valid 40-character SHA: {req_head!r}",
                "base_sha": req_base or None,
                "head_sha": None,
                "pull_request": pr_number if isinstance(pr_number, int) else None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": pr_body,
            }

        try:
            head_commit = self.request_json("GET", f"/repos/{owner}/{repo}/commits/{req_head}")
        except GitHubAPIError as exc:
            return {
                "status": "needs_clarification",
                "reason": f"Candidate commit {req_head} does not exist on {owner}/{repo}: {exc}",
                "base_sha": req_base or None,
                "head_sha": None,
                "pull_request": pr_number if isinstance(pr_number, int) else None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": pr_body,
            }

        if not req_base:
            parents = head_commit.get("parents") or []
            if parents and parents[0].get("sha"):
                req_base = str(parents[0]["sha"]).lower()
            else:
                branch_data = self.request_json("GET", f"/repos/{owner}/{repo}/branches/{default_branch}")
                req_base = str(((branch_data.get("commit") or {}).get("sha")) or "").lower()

        if not _SHA40_RE.fullmatch(req_base):
            return {
                "status": "needs_clarification",
                "reason": "Unable to resolve a valid 40-character base_sha",
                "base_sha": None,
                "head_sha": None,
                "pull_request": pr_number if isinstance(pr_number, int) else None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": pr_body,
            }

        try:
            compare = self.request_json("GET", f"/repos/{owner}/{repo}/compare/{req_base}...{req_head}")
        except GitHubAPIError as exc:
            return {
                "status": "needs_clarification",
                "reason": f"Could not compare {req_base}...{req_head}: {exc}",
                "base_sha": req_base,
                "head_sha": req_head,
                "pull_request": pr_number if isinstance(pr_number, int) else None,
                "changed_files": [],
                "commit_messages": [],
                "diff_text": "",
                "pr_body": pr_body,
            }

        files = compare.get("files") or []
        changed_files = [str(f.get("filename") or "") for f in files if f.get("filename")]
        diff_chunks = []
        for f in files[:30]:
            fname = str(f.get("filename") or "")
            patch = str(f.get("patch") or "")
            diff_chunks.append(f"--- {fname} ({f.get('status', 'modified')}) ---\n{patch[:1500]}")
        commit_messages = [
            f"{str(c.get('sha') or '')[:12]}: {str(((c.get('commit') or {}).get('message')) or '')[:300]}"
            for c in (compare.get("commits") or [])[:25]
        ]

        return {
            "status": "resolved",
            "reason": "exact_shas_verified",
            "base_sha": req_base,
            "head_sha": req_head,
            "pull_request": pr_number if isinstance(pr_number, int) else None,
            "changed_files": changed_files,
            "commit_messages": commit_messages,
            "diff_text": "\n".join(diff_chunks),
            "pr_body": pr_body,
        }

    def count_utc_day_paid_reviews(
        self,
        owner: str,
        repo: str,
        workflow_file: str,
        current_run_id: int | None,
        utc_date: str,
    ) -> int:
        """Count prior review jobs started in the given UTC day for conservative budget enforcement."""
        runs_resp = self.request_json(
            "GET",
            f"/repos/{owner}/{repo}/actions/workflows/{urllib.parse.quote(workflow_file)}/runs?created=>={utc_date}T00:00:00Z&per_page=100",
        )
        runs = runs_resp.get("workflow_runs") or []
        started_reviews = 0
        for run in runs:
            run_id = int(run.get("id") or 0)
            if current_run_id is not None and run_id == int(current_run_id):
                continue
            created_at = str(run.get("created_at") or "")
            if not created_at.startswith(utc_date):
                continue
            jobs_resp = self.request_json("GET", f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs?per_page=20")
            for job in jobs_resp.get("jobs") or []:
                if str(job.get("name") or "") != "review":
                    continue
                conclusion = str(job.get("conclusion") or "").lower()
                status = str(job.get("status") or "").lower()
                if conclusion == "skipped":
                    continue
                if status in {"in_progress", "completed"} or job.get("started_at"):
                    started_reviews += 1
        return started_reviews

    def upsert_summary_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        body: str,
        config: PipelineConfig,
    ) -> dict[str, Any]:
        """Create or update the single verified-publisher summary comment, reconciling timeouts."""
        comments = self.fetch_all_comments(owner, repo, issue_number)
        existing = [c for c in comments if is_verified_publisher_comment(c, config)]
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
                f"/repos/{owner}/{repo}/issues/{issue_number}/comments",
                payload={"body": body},
            )
        except GitHubAPIError as exc:
            # Reconcile ambiguous timeout/5xx outcomes against remote state before failing.
            if exc.status is None or exc.status >= 500:
                refreshed = self.fetch_all_comments(owner, repo, issue_number)
                for c in reversed(refreshed):
                    if is_verified_publisher_comment(c, config) and str(c.get("body") or "") == body:
                        return c
            raise

    def close_issue_as_completed(self, owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        """Close an Issue solely with state_reason='completed'."""
        return self.request_json(
            "PATCH",
            f"/repos/{owner}/{repo}/issues/{issue_number}",
            payload={"state": "closed", "state_reason": "completed"},
        )

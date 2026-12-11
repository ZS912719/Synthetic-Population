"""Configuration loading and validation for the PR duplicate-functionality merge gate."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_PROVIDER_NAME = "deepseek"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_ENDPOINT = "https://api.deepseek.com/chat/completions"
DEFAULT_ALLOWED_HOSTS = ("api.deepseek.com",)
DEFAULT_API_KEY_SECRET = "DEEPSEEK_API_KEY"
DEFAULT_THINKING_MAX_OUTPUT_TOKENS = 8192


class ConfigError(ValueError):
    """Raised when non-secret pipeline configuration is invalid."""


@dataclass(frozen=True)
class ProviderConfig:
    """Model provider connection settings (without secrets)."""

    name: str
    model: str
    endpoint: str
    allowed_hosts: tuple[str, ...]
    api_key_secret_name: str
    data_sharing_approved: bool
    thinking_mode: bool = True


@dataclass(frozen=True)
class BudgetConfig:
    """Per-review and UTC-day budget limits."""

    max_primary_calls_per_review: int
    max_retries_per_review: int
    timeout_seconds: int
    max_input_tokens: int
    max_output_tokens: int
    max_cost_usd_per_review: float
    daily_budget_usd: float
    accounting_period: str
    conservative_max_paid_reviews_per_day: int


@dataclass(frozen=True)
class PrGateCorpusConfig:
    """Corpus bounds for PR diff, Open PRs, recently merged PRs, and Open/Closed Issues."""

    status_check_name: str
    open_pr_max: int
    open_pr_max_pages: int
    merged_pr_window_days: int
    merged_pr_max: int
    merged_pr_max_pages: int
    max_historical_issues: int
    issue_max_pages: int
    per_page: int
    max_diff_files: int
    max_diff_chars: int
    fork_pr_mode: str


@dataclass(frozen=True)
class PublisherIdentityConfig:
    """Trusted GitHub identity metadata required to trust gate comment markers."""

    expected_bot_login: str
    expected_bot_user_id: int | None
    expected_actor_type: str
    expected_app_id: int | None


@dataclass(frozen=True)
class PrGateConfig:
    """Top-level validated configuration for the PR duplicate-functionality gate."""

    repository: str
    default_branch: str
    provider: ProviderConfig
    budget: BudgetConfig
    pr_gate: PrGateCorpusConfig
    publisher_identity: PublisherIdentityConfig
    reviewer_version: str
    disabled: bool = False

    @property
    def owner_repo(self) -> tuple[str, str]:
        owner, repo = self.repository.split("/", 1)
        return owner, repo


def validate_https_endpoint(endpoint: str, allowed_hosts: tuple[str, ...]) -> None:
    """Validate that an API endpoint uses HTTPS and targets an allowlisted host."""
    parsed = urlparse(endpoint.strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ConfigError(f"Endpoint must be a valid https:// URL: {endpoint!r}")
    host = (parsed.hostname or "").lower()
    allowed = {h.strip().lower() for h in allowed_hosts if h.strip()}
    if not host or host not in allowed:
        raise ConfigError(f"Endpoint host {host!r} is not in allowed_hosts {sorted(allowed)}")


def _non_empty_env(environ: dict[str, str], key: str) -> str:
    return str(environ.get(key) or "").strip()


def _parse_optional_int(value: str | int | None, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConfigError(f"{label} must be an integer, not bool")
    if isinstance(value, int):
        return value
    raw = str(value).strip()
    if not raw or raw.lower() == "null":
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"Invalid integer for {label}: {value!r}") from exc


def _parse_bool(value: str | bool) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_config(
    config_path: Path | str,
    env: dict[str, str] | None = None,
) -> PrGateConfig:
    """Load, apply non-empty env overrides, and validate PR duplicate gate configuration."""
    environ = dict(os.environ) if env is None else env
    path = Path(config_path)
    if not path.is_file():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in configuration file {path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError("Root configuration must be a JSON object")

    repository = str(raw.get("repository", "")).strip()
    if "/" not in repository:
        raise ConfigError(f"Invalid repository identifier: {repository!r}")

    prov_raw = raw.get("provider") or {}
    provider_name = str(prov_raw.get("name") or "").strip() or DEFAULT_PROVIDER_NAME
    model = _non_empty_env(environ, "ISSUE_REVIEW_MODEL") or str(prov_raw.get("model") or "").strip() or DEFAULT_MODEL
    endpoint = (
        _non_empty_env(environ, "ISSUE_REVIEW_API_ENDPOINT")
        or str(prov_raw.get("endpoint") or "").strip()
        or DEFAULT_ENDPOINT
    )
    hosts_override = _non_empty_env(environ, "ISSUE_REVIEW_ALLOWED_HOSTS")
    if hosts_override:
        allowed_hosts = tuple(h.strip().lower() for h in hosts_override.split(",") if h.strip())
    else:
        raw_hosts = [str(h).strip().lower() for h in prov_raw.get("allowed_hosts", []) if str(h).strip()]
        allowed_hosts = tuple(raw_hosts) if raw_hosts else DEFAULT_ALLOWED_HOSTS
    validate_https_endpoint(endpoint, allowed_hosts)

    thinking_mode = bool(prov_raw.get("thinking_mode", model == DEFAULT_MODEL))
    provider = ProviderConfig(
        name=provider_name,
        model=model,
        endpoint=endpoint,
        allowed_hosts=allowed_hosts,
        api_key_secret_name=str(prov_raw.get("api_key_secret_name") or "").strip() or DEFAULT_API_KEY_SECRET,
        data_sharing_approved=bool(prov_raw.get("data_sharing_approved", False)),
        thinking_mode=thinking_mode,
    )

    bud_raw = raw.get("budget") or {}
    default_out_tokens = DEFAULT_THINKING_MAX_OUTPUT_TOKENS if thinking_mode else 4096
    budget = BudgetConfig(
        max_primary_calls_per_review=int(bud_raw.get("max_primary_calls_per_review", 1)),
        max_retries_per_review=int(bud_raw.get("max_retries_per_review", 1)),
        timeout_seconds=int(bud_raw.get("timeout_seconds", 60)),
        max_input_tokens=int(bud_raw.get("max_input_tokens", 24000)),
        max_output_tokens=int(bud_raw.get("max_output_tokens", default_out_tokens)),
        max_cost_usd_per_review=float(bud_raw.get("max_cost_usd_per_review", 0.10)),
        daily_budget_usd=float(bud_raw.get("daily_budget_usd", 1.00)),
        accounting_period=str(bud_raw.get("accounting_period", "utc_day")),
        conservative_max_paid_reviews_per_day=int(bud_raw.get("conservative_max_paid_reviews_per_day", 10)),
    )
    if budget.max_primary_calls_per_review < 1 or budget.max_retries_per_review < 0:
        raise ConfigError("Invalid budget call/retry limits")
    if budget.daily_budget_usd <= 0 or budget.max_cost_usd_per_review <= 0:
        raise ConfigError("Budget dollar limits must be positive")
    if budget.max_output_tokens < 256:
        raise ConfigError("budget.max_output_tokens must be >= 256")

    gate_raw: dict[str, Any] = raw.get("pr_duplicate_gate") or {}
    pr_gate = PrGateCorpusConfig(
        status_check_name=str(gate_raw.get("status_check_name", "pr-duplicate-gate")).strip() or "pr-duplicate-gate",
        open_pr_max=int(gate_raw.get("open_pr_max", 100)),
        open_pr_max_pages=int(gate_raw.get("open_pr_max_pages", 2)),
        merged_pr_window_days=int(gate_raw.get("merged_pr_window_days", 90)),
        merged_pr_max=int(gate_raw.get("merged_pr_max", 100)),
        merged_pr_max_pages=int(gate_raw.get("merged_pr_max_pages", 4)),
        max_historical_issues=int(gate_raw.get("max_historical_issues", 200)),
        issue_max_pages=int(gate_raw.get("issue_max_pages", 4)),
        per_page=int(gate_raw.get("per_page", 50)),
        max_diff_files=int(gate_raw.get("max_diff_files", 60)),
        max_diff_chars=int(gate_raw.get("max_diff_chars", 24000)),
        fork_pr_mode=str(gate_raw.get("fork_pr_mode", "maintainer_dispatch")).strip() or "maintainer_dispatch",
    )
    if pr_gate.merged_pr_window_days < 1 or pr_gate.merged_pr_max < 1 or pr_gate.open_pr_max < 1:
        raise ConfigError("PR gate window/count bounds must be positive")

    pub_raw = raw.get("publisher_identity") or {}
    pub_login = _non_empty_env(environ, "ISSUE_REVIEW_PUBLISHER_LOGIN") or str(pub_raw.get("expected_bot_login", "")).strip()
    raw_user_id = _non_empty_env(environ, "ISSUE_REVIEW_PUBLISHER_USER_ID")
    raw_app_id = _non_empty_env(environ, "ISSUE_REVIEW_PUBLISHER_APP_ID")
    pub_user_id = _parse_optional_int(
        raw_user_id if raw_user_id else pub_raw.get("expected_bot_user_id"),
        "publisher_identity.expected_bot_user_id",
    )
    pub_app_id = _parse_optional_int(
        raw_app_id if raw_app_id else pub_raw.get("expected_app_id"),
        "publisher_identity.expected_app_id",
    )
    pub_actor_type = str(pub_raw.get("expected_actor_type", "Bot")).strip()
    if not pub_login or not pub_actor_type or (pub_user_id is None and pub_app_id is None):
        raise ConfigError(
            "publisher_identity must specify expected_bot_login, expected_actor_type, "
            "and at least one immutable ID (expected_bot_user_id or expected_app_id)"
        )
    publisher_identity = PublisherIdentityConfig(
        expected_bot_login=pub_login,
        expected_bot_user_id=pub_user_id,
        expected_actor_type=pub_actor_type,
        expected_app_id=pub_app_id,
    )

    disabled_raw = _non_empty_env(environ, "ISSUE_REVIEW_DISABLED")
    disabled = _parse_bool(disabled_raw) if disabled_raw else bool(raw.get("disabled", False))

    return PrGateConfig(
        repository=repository,
        default_branch=str(raw.get("default_branch", "main")).strip() or "main",
        provider=provider,
        budget=budget,
        pr_gate=pr_gate,
        publisher_identity=publisher_identity,
        reviewer_version=str(raw.get("reviewer_version", "0.4.0")),
        disabled=disabled,
    )

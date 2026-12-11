"""Untrusted text sanitization, randomized nonce envelopes, hashing, and secret redaction."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from typing import Any, Iterable

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_NONCE_PREFIX_RE = re.compile(r"<<<(?:END_)?UNTRUSTED_DATA_[A-Za-z0-9_:-]*>>>")


def generate_nonce() -> str:
    """Return a fresh per-run 128-bit cryptographic nonce hex string."""
    return secrets.token_hex(16)


def sha256_canonical(obj: Any) -> str:
    """Compute a deterministic SHA-256 hex digest for JSON-serializable metadata."""
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_and_strip(text: str, nonce: str | None = None) -> str:
    """Normalize line endings, strip HTML comments and control characters, and disarm nonce collisions."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = _NONCE_PREFIX_RE.sub("[SANITIZED_DELIMITER]", cleaned)
    if nonce:
        cleaned = cleaned.replace(nonce, "[SANITIZED_NONCE]")
    return cleaned.strip()


def wrap_untrusted(
    field_name: str,
    text: str,
    nonce: str,
    max_chars: int | None = None,
) -> str:
    """Sanitize untrusted text and wrap it inside randomized per-run nonce delimiters."""
    safe_field = re.sub(r"[^A-Za-z0-9_.-]", "_", field_name)
    cleaned = normalize_and_strip(text, nonce=nonce)
    truncated = False
    if max_chars is not None and max_chars >= 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
        truncated = True
    suffix = "\n[TRUNCATED_BY_BUDGET]" if truncated else ""
    return (
        f"<<<UNTRUSTED_DATA_{nonce}:{safe_field}>>>\n"
        f"{cleaned}{suffix}\n"
        f"<<<END_UNTRUSTED_DATA_{nonce}:{safe_field}>>>"
    )


def estimate_tokens(text: str) -> int:
    """Return a conservative upper-bound token estimate without external tokenizers."""
    if not text:
        return 0
    return (len(text) + 2) // 3


def truncate_to_token_budget(text: str, max_tokens: int) -> tuple[str, bool]:
    """Truncate text conservatively to stay within a token budget."""
    if max_tokens <= 0:
        return "", bool(text)
    max_chars = max_tokens * 3
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars].rstrip() + "\n[TRUNCATED_FOR_TOKEN_BUDGET]", True


def redact_secrets(text: str, secret_values: Iterable[str]) -> str:
    """Scrub any known secret strings before logging or returning diagnostics."""
    result = text
    for secret in secret_values:
        if secret and len(secret) >= 4:
            result = result.replace(secret, "[REDACTED_SECRET]")
    return result

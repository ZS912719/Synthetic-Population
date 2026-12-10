---
date: 2026-12-10
task: Calibrate prose guardrail length ceilings, sync default model to deepseek-flash, and log redacted HTTP errors
status: completed
model: Gemini 4 Neon (High)
issue: "#7, #10"
commit: 8219a02, a64fedf, 7823464
context_files:
  - .github/issue-acceptance/config.json
  - tools/issue_acceptance/guardrails.py
  - tools/issue_acceptance/provider.py
  - tests/test_issue_acceptance.py
  - docs/issue-acceptance.md
  - README.md
---

# Prompt Record: Guardrail Prose Calibration and `deepseek-flash` Sync

## Reproducible Prompt

Based on live smoke-test observations on Issue #7 (Run `48651471649` returning `provider_http_400` for `deepseek-v4.1-flash`, and Run `48651987009` with `ISSUE_REVIEW_MODEL=deepseek-flash` returning a clean grounded JSON review whose 462-char `summary` hit the 400-char hard limit):

1. Keep all security, injection, and reference-grounding guardrails strictly fail-closed (`rejected_output`), while calibrating benign prose field limits (`summary`/`outcome_note` 800 soft / 1600 hard, table/boundary prose 500 soft / 1000 hard, `triage_observations` 300 soft / 600 hard) and running security pattern scans on the full string prior to soft clamping.
2. Sync `.github/issue-acceptance/config.json` default `provider.model` to `deepseek-flash` (official API ID for DeepSeek-V4.1-Flash).
3. Extract and secret-redact non-2xx DeepSeek HTTP error diagnostics (`provider_http_<status>:<message>`) to `stderr` and `reason` in `provider.py`.

## Key Actions

1. Created tracking Issue #10 without default assignees and branched `fix/calibrate-guardrail-limits-and-model` from `main`.
2. Implemented `_require_prose_str` in `tools/issue_acceptance/guardrails.py` and updated `SYSTEM_PROMPT` schema hints in `tools/issue_acceptance/provider.py`.
3. Updated `.github/issue-acceptance/config.json` default model to `deepseek-flash` and added `_format_http_error_reason` in `tools/issue_acceptance/provider.py`.
4. Added `test_14_calibrated_prose_limits_flood_rejection_and_redacted_http_error` in `tests/test_issue_acceptance.py` and updated `docs/issue-acceptance.md` and `README.md`.

## Verified Outcomes

- Offline `python -m unittest discover -s tests -v` passed all 69 tests (`OK`) with `NO_PROXY=127.0.0.1,localhost`.
- Live re-smoke on Issue #7 awaits merge of this fix PR into `main`.

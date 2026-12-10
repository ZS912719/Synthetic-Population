"""Trusted Issue-authorized test runner with strict command registry and env isolation."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .parser import TestPlanParseResult

_PYTHON_BIN_RE = re.compile(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?")

# Only commands mapped in this trusted registry may execute during automated review.
TRUSTED_TEST_REGISTRY: dict[str, tuple[str, ...]] = {
    "agents-check": (sys.executable, "tools/build_agents.py", "constraint_cells.csv", "population.csv", "--check"),
    "test-agents": (sys.executable, "-m", "unittest", "tests/test_agents.py", "-v"),
    "test-eval-fidelity": (sys.executable, "-m", "unittest", "tests/test_eval_fidelity.py", "-v"),
    "test-survey": (sys.executable, "-m", "unittest", "tests/test_survey.py", "-v"),
    "test-gui": (sys.executable, "-m", "unittest", "tests/test_gui.py", "-v"),
    "test-issue-acceptance": (sys.executable, "-m", "unittest", "tests/test_issue_acceptance.py", "-v"),
    "unit-tests": (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"),
}

_STRIPPED_ENV_KEYS = {
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "ACTIONS_CACHE_URL",
    "ACTIONS_RUNTIME_TOKEN",
    "ACTIONS_RESULTS_URL",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_ID_TOKEN_REQUEST_URL",
}


def _normalize_argv_tail(argv: list[str]) -> tuple[str, ...]:
    if not argv:
        return ()
    head = Path(argv[0]).name.lower()
    if _PYTHON_BIN_RE.fullmatch(head):
        return ("python", *argv[1:])
    return tuple(argv)


def _sanitized_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in _STRIPPED_ENV_KEYS and not k.upper().startswith("ACTIONS_")
    }
    env["PIP_NO_CACHE_DIR"] = "1"
    env["UV_NO_CACHE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Ensure local GUI unittest servers bind/connect cleanly when proxy variables exist.
    existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    if "127.0.0.1" not in existing_no_proxy:
        merged = f"{existing_no_proxy},127.0.0.1,localhost".strip(",")
        env["NO_PROXY"] = merged
        env["no_proxy"] = merged
    return env


def run_authorized_tests(
    test_plan: TestPlanParseResult,
    test_plan_approved: bool,
    delivery_status: str,
    candidate_dir: Path,
) -> dict[str, Any]:
    """Execute only verified maintainer-approved tests mapped in TRUSTED_TEST_REGISTRY."""
    if delivery_status != "resolved":
        return {
            "overall_status": "skipped_no_commits",
            "all_required_passed": False,
            "results": [],
            "reason": f"Candidate revisions not resolved ({delivery_status})",
        }

    if not test_plan_approved:
        return {
            "overall_status": "unrun_unapproved_plan",
            "all_required_passed": False,
            "results": [
                {
                    "id": str(t.get("id", "unknown")),
                    "acceptance_ids": t.get("acceptance_ids", []),
                    "required": bool(t.get("required", True)),
                    "environment": str(t.get("environment", "unknown")),
                    "status": "unrun",
                    "exit_code": None,
                    "duration_seconds": 0.0,
                    "output_excerpt": "Test plan lacks verified maintainer approval for current test_plan_digest.",
                    "proves": str(t.get("proves", "")),
                    "does_not_prove": str(t.get("does_not_prove", "")),
                }
                for t in test_plan.tests
            ],
            "reason": "test_plan_not_approved",
        }

    if test_plan.status == "empty":
        return {
            "overall_status": "no_tests_authorized",
            "all_required_passed": False,
            "results": [],
            "reason": "Explicit tests: [] authorizes zero test commands.",
        }

    if test_plan.status != "present":
        return {
            "overall_status": "unrun_invalid_plan",
            "all_required_passed": False,
            "results": [],
            "reason": test_plan.error or f"Test plan status is {test_plan.status}",
        }

    results: list[dict[str, Any]] = []
    all_required_passed = True
    env = _sanitized_env()

    for entry in test_plan.tests:
        test_id = str(entry["id"])
        required = bool(entry["required"])
        environment = str(entry["environment"])
        expected_argv = TRUSTED_TEST_REGISTRY.get(test_id)

        rejection_reason: str | None = None
        if expected_argv is None:
            rejection_reason = f"Test ID {test_id!r} is not in trusted repository registry"
        elif _normalize_argv_tail(list(entry["argv"])) != _normalize_argv_tail(list(expected_argv)):
            rejection_reason = f"Test {test_id!r} argv does not match trusted registry command"
        elif environment != "linux-python":
            rejection_reason = f"Environment {environment!r} is unavailable in linux-python CI runner"
        elif entry["working_directory"] != ".":
            rejection_reason = f"Unsupported working_directory {entry['working_directory']!r}"
        elif entry["setup_steps"]:
            rejection_reason = "Non-empty setup_steps are not permitted in automated runner"
        elif entry["network"] != "none":
            rejection_reason = f"Network mode {entry['network']!r} is not permitted in isolated runner"
        elif entry["secret_names"] or entry["paid_calls"]:
            rejection_reason = "Secrets and paid calls are disallowed in isolated test runner"

        if rejection_reason is not None:
            if required:
                all_required_passed = False
            results.append(
                {
                    "id": test_id,
                    "acceptance_ids": list(entry["acceptance_ids"]),
                    "required": required,
                    "environment": environment,
                    "status": "unavailable",
                    "exit_code": None,
                    "duration_seconds": 0.0,
                    "output_excerpt": rejection_reason,
                    "proves": str(entry["proves"]),
                    "does_not_prove": str(entry["does_not_prove"]),
                }
            )
            continue

        timeout_s = min(int(entry["timeout_seconds"]), 300)
        start = time.monotonic()
        try:
            proc = subprocess.run(
                list(expected_argv),
                cwd=str(candidate_dir),
                env=env,
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
            )
            elapsed = round(time.monotonic() - start, 3)
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            excerpt = combined[-2500:] if len(combined) > 2500 else combined
            passed = proc.returncode == 0
            if required and not passed:
                all_required_passed = False
            results.append(
                {
                    "id": test_id,
                    "acceptance_ids": list(entry["acceptance_ids"]),
                    "required": required,
                    "environment": environment,
                    "status": "pass" if passed else "fail",
                    "exit_code": proc.returncode,
                    "duration_seconds": elapsed,
                    "output_excerpt": excerpt,
                    "proves": str(entry["proves"]),
                    "does_not_prove": str(entry["does_not_prove"]),
                }
            )
        except subprocess.TimeoutExpired:
            elapsed = round(time.monotonic() - start, 3)
            if required:
                all_required_passed = False
            results.append(
                {
                    "id": test_id,
                    "acceptance_ids": list(entry["acceptance_ids"]),
                    "required": required,
                    "environment": environment,
                    "status": "timeout",
                    "exit_code": None,
                    "duration_seconds": elapsed,
                    "output_excerpt": f"Timed out after {timeout_s}s",
                    "proves": str(entry["proves"]),
                    "does_not_prove": str(entry["does_not_prove"]),
                }
            )

    overall = "pass" if (results and all_required_passed) else "failed_or_incomplete"
    return {
        "overall_status": overall,
        "all_required_passed": bool(results) and all_required_passed,
        "results": results,
        "reason": "executed_approved_tests",
    }

"""Offline configuration, workflow pinning, and template integrity tests for ai-check-issue v0.4.0.

Proves:
- `.github/issue-acceptance/config.json` enforces v0.4.0 defaults, budget caps, closure settings, and PR gate bounds.
- `.github/issue-acceptance/test-registry.json` maps permitted `test_id` entries to existing repository files/modules.
- `.github/workflows/issue-acceptance.yml` pins the 40-char upstream SHA, declares `cache-mode: none`, and requests `checks: read`.
- `.github/workflows/pr-duplicate-gate.yml` enforces `cache-mode: none`, Node 24 actions, `ref: main` checkout only, and secret isolation.
- Legacy `tools/issue_acceptance/` and `tests/test_issue_acceptance.py` are removed.

Does NOT prove:
- Live GitHub Actions runner execution or live upstream reusable workflow checkout.
- Live Branch Protection API enforcement or live DeepSeek API behavior.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_ENGINE_SHA = "0e687a2d96760048a808282201f6d43e8cc58c34"


class IssueAcceptanceConfigTest(unittest.TestCase):
    def test_config_json_v040_settings(self) -> None:
        cfg_path = ROOT / ".github" / "issue-acceptance" / "config.json"
        self.assertTrue(cfg_path.is_file())
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

        self.assertEqual(cfg["repository"], "ZS912719/Synthetic-Population")
        self.assertEqual(cfg["default_branch"], "main")
        self.assertEqual(cfg["reviewer_version"], "0.4.0")
        self.assertTrue(cfg["auto_close_completed"])
        self.assertFalse(cfg["auto_close_not_planned"])
        self.assertFalse(cfg["auto_close_duplicates"])
        self.assertEqual(cfg["external_contributor_policy"], "silent_wait")
        self.assertEqual(cfg["comment_mode"], "single_summary")

        self.assertEqual(cfg["provider"]["name"], "deepseek")
        self.assertEqual(cfg["provider"]["model"], "deepseek-flash")
        self.assertTrue(cfg["provider"]["thinking_mode"])
        self.assertEqual(cfg["budget"]["max_output_tokens"], 8192)
        self.assertEqual(cfg["budget"]["daily_budget_usd"], 1.0)
        self.assertEqual(cfg["corpus"]["max_open_milestones"], 100)

        gate = cfg["pr_duplicate_gate"]
        self.assertEqual(gate["status_check_name"], "pr-duplicate-gate")
        self.assertEqual(gate["merged_pr_window_days"], 90)
        self.assertEqual(gate["merged_pr_max"], 100)
        self.assertEqual(gate["fork_pr_mode"], "maintainer_dispatch")

    def test_trusted_test_registry_entries_resolve_to_repo_files(self) -> None:
        reg_path = ROOT / ".github" / "issue-acceptance" / "test-registry.json"
        self.assertTrue(reg_path.is_file())
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertEqual(reg.get("schema_version"), 1)
        tests_map = reg.get("tests") or {}
        self.assertIn("unit-tests", tests_map)
        self.assertIn("test-pr-duplicate-gate", tests_map)
        self.assertIn("test-issue-acceptance-config", tests_map)

        for test_id, argv in tests_map.items():
            self.assertIsInstance(argv, list, msg=test_id)
            self.assertGreaterEqual(len(argv), 2, msg=test_id)
            self.assertEqual(argv[0], "python3", msg=test_id)
            joined = " ".join(argv)
            self.assertNotRegex(joined, r"[;&|`$<>]", msg=test_id)
            for token in argv[1:]:
                if token.endswith(".py") or token.endswith(".csv"):
                    self.assertTrue((ROOT / token).is_file(), msg=f"Missing target {token} for {test_id}")

    def test_reusable_caller_workflow_is_sha_pinned_and_scoped(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "issue-acceptance.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn(
            f"uses: ZS912719/ai-check-issue/.github/workflows/issue-acceptance-reusable.yml@{EXPECTED_ENGINE_SHA}",
            text,
        )
        self.assertIn(f"engine_ref: {EXPECTED_ENGINE_SHA}", text)
        self.assertIn("cache-mode: none", text)
        self.assertIn("checks: read", text)
        self.assertIn("issues: write", text)
        self.assertIn("auto_close_not_planned:", text)
        self.assertIn("provider_api_key: ${{ secrets.DEEPSEEK_API_KEY }}", text)
        self.assertNotIn("pull_request_target", text)

    def test_pr_duplicate_gate_workflow_isolation(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "pr-duplicate-gate.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn("cache-mode: none", text)
        self.assertIn("actions/checkout@v7", text)
        self.assertIn("actions/setup-python@v7", text)
        self.assertIn("actions/upload-artifact@v7", text)
        self.assertIn("actions/download-artifact@v8", text)
        self.assertIn("ref: main", text)
        self.assertIn("pr-duplicate-gate:", text)
        self.assertNotIn("pull_request_target", text)
        self.assertNotIn("github.event.pull_request.head.sha", text)
        # Secret appears only once (inside review job).
        self.assertEqual(len(re.findall(r"secrets\.DEEPSEEK_API_KEY", text)), 1)

    def test_templates_synced_and_legacy_local_engine_removed(self) -> None:
        self.assertFalse((ROOT / "tools" / "issue_acceptance").exists())
        self.assertFalse((ROOT / "tests" / "test_issue_acceptance.py").exists())

        review_report = (ROOT / ".github" / "issue-acceptance" / "review-report.md").read_text(encoding="utf-8")
        self.assertIn("Open Milestones", review_report)
        self.assertIn("approve-acceptance: criteria_digest=", review_report)

        pr_report = (ROOT / ".github" / "issue-acceptance" / "pr-gate-report.md").read_text(encoding="utf-8")
        self.assertIn("<!-- pr-duplicate-gate:key=<review-key> -->", pr_report)
        self.assertIn("Recently merged PRs checked:", pr_report)

        review_req = (ROOT / ".github" / "issue-acceptance" / "review-request.md").read_text(encoding="utf-8")
        self.assertIn("criteria_digest:", review_req)

        issue_form = (ROOT / ".github" / "ISSUE_TEMPLATE" / "acceptance-issue.yml").read_text(encoding="utf-8")
        self.assertIn("criteria_digest", issue_form)


if __name__ == "__main__":
    unittest.main()

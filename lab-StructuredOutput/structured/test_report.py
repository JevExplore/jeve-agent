"""Regression tests for scoring denominators and matched-question comparisons."""

import json
import tempfile
import unittest
from pathlib import Path

from structured import report


def gold_entry(tech, role=("R1",)):
    return {"client_id": "C1", "project_id": "P1", "pre_hire": False, "tech_ids": tech, "role_ids": role}


def row(row_id, tech, role, *, project_id="P1", tech_issues=(), role_issues=()):
    return {
        "row_id": row_id,
        "branches": {
            "client_project": {"client_id": "C1", "project_id": project_id, "pre_hire": False, "issues": []},
            "tech": {"confirmed": [{"id": item} for item in tech], "issues": tech_issues},
            "role": {"confirmed": [{"id": item} for item in role], "issues": role_issues},
        },
    }


def summary(provider="jev", rows=4):
    return {
        "mode": "live", "provider": provider, "phase2": {"rows": rows},
        "settings": {key: "consistent" for key in (*report.SHARED_SETTINGS, *report.REPEAT_SETTINGS)},
    }


class ReportTests(unittest.TestCase):
    def test_scores_pending_partial_confirmed_ids_and_includes_failed_rows_in_denominators(self):
        gold = {
            "A": gold_entry(("T1",)),
            "B": gold_entry(("T2", "T3")),
            "C": gold_entry(("T1",)),
            "D": gold_entry(("T1",)),
        }
        results = [
            row("A", ["T1"], ["R1"]),
            row("B", ["T2", "T9"], [], project_id="P9",
                tech_issues=[{"candidates": [{"id": "T3"}]}], role_issues=[{"picked": {"id": "R1"}}]),
            {"row_id": "C", "error": "mock"},
            row("D", ["T1"], []),
        ]
        scored = report.summarize_rows(results, gold)
        self.assertEqual(tuple(scored[key] for key in ("rows", "errors", "pending_rows", "cards")), (4, 1, 1, 2))
        self.assertEqual(tuple(scored[key] for key in ("wrong_contract", "wrong_tech", "wrong_role")), (1, 1, 0))
        self.assertEqual(scored["auto_rows"], 2)
        self.assertEqual(scored["auto_exact_precision"], .5)
        self.assertEqual(scored["exact_auto_rate"], .25)
        self.assertEqual(scored["contract_precision"], 2 / 3)
        self.assertEqual(scored["contract_recall"], .5)
        self.assertEqual(scored["tech_id_precision"], .75)
        self.assertEqual(scored["tech_id_recall"], .6)
        self.assertEqual(scored["role_id_recall"], .25)
        self.assertEqual(scored["tech_card_id_recall"], 1)
        self.assertEqual(scored["role_card_id_recall"], 1)

    def test_excludes_dry_run_and_requires_common_input_settings(self):
        dry = dict(summary(), mode="dry-run")
        self.assertIn("실제 API 실행 결과가 없습니다", report.comparison_markdown([dry]))
        opened = summary("openai")
        opened["settings"]["dataset_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "dataset_sha256"):
            report.comparison_markdown([summary(), opened])

    def test_report_uses_sample_deviation_and_only_shared_questions(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for repeat_id, choice, duration in (("1", "first", 2), ("2", "second", 4)):
                directory = root / repeat_id
                directory.mkdir()
                run = summary()
                run["phase2"]["seconds"] = duration
                (directory / "lab_summary.json").write_text(json.dumps(run))
                records = [
                    {"phase": "phase2", "row_id": "V0001-001", "request_sha256": "matched",
                     "answers": {"next": {"choice": choice}}},
                    {"phase": "phase2", "row_id": "V0001-001", "request_sha256": repeat_id,
                     "answers": {"next": {"choice": "first"}}},
                ]
                (directory / "requests.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in records))
                row = {"row_id": "V0001-001", "branches": {"role": {
                    "issues": [] if repeat_id == "1" else ["pending"],
                }}}
                (directory / "phase2_growth_rows.jsonl").write_text(json.dumps(row) + "\n")
            rendered = report.comparison_markdown(report.load_runs([root]))
            self.assertIn("3.00 ± 1.41", rendered)
            self.assertIn("반복에서 공통으로 관측한 질문 | 1 |", rendered)
            self.assertIn("반복에서 선택이 달라진 질문 | 1 (100.00%) |", rendered)
            self.assertIn("오류 상태가 달라진 행 | 1/1 |", rendered)


if __name__ == "__main__":
    unittest.main()

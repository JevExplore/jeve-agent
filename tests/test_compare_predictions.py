import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from compare import to_predictions


class ComparePredictionsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.original = Path(temp.name) / "original"
        self.retry = Path(temp.name) / "retry"
        self.original.mkdir()
        self.retry.mkdir()
        self.targets = {
            "agent": "http://agent.example.invalid/search/questions",
            "rag": "http://rag.example.invalid/rag/search",
        }
        self.write_meta(self.original, self.targets)

    def write_meta(self, folder, targets):
        (folder / "meta.json").write_text(json.dumps({"questions_by_id": {"R01": "테스트"}, "targets": targets}))

    def write_response(self, folder, target, status, response):
        record = {"id": "R01", "question": "테스트", "status": status, "response": response}
        (folder / f"{target}_responses.jsonl").write_text(json.dumps(record) + "\n")

    def convert(self, *folders):
        args = ["to_predictions.py", *map(str, folders)]
        with patch.object(sys, "argv", args), redirect_stdout(StringIO()):
            to_predictions.main()

    def test_failed_target_leaves_existing_predictions_intact(self):
        old = self.original / "agent_predictions.jsonl"
        old.write_text("previous agent predictions")
        self.write_response(self.original, "agent", 200, {"status": "end"})
        self.write_response(self.original, "rag", 503, {})

        with self.assertRaises(SystemExit):
            self.convert(self.original)
        self.assertEqual(old.read_text(), "previous agent predictions")
        self.assertFalse((self.original / "rag_predictions.jsonl").exists())

    def test_rag_responses_from_different_data_versions_stop_the_conversion(self):
        questions = {"R01": "테스트", "R02": "둘째"}
        (self.original / "meta.json").write_text(json.dumps({"questions_by_id": questions, "targets": {"rag": self.targets["rag"]}}))
        for version in ("v1", "v2"):
            lines = [json.dumps({"id": qid, "question": text, "status": 200,
                                 "response": {"people": [], "data_version": {"data_hash": version if qid == "R02" else "v1", "finished_at": qid}}})
                     for qid, text in questions.items()]
            (self.original / "rag_responses.jsonl").write_text("\n".join(lines) + "\n")
            if version == "v1":
                self.convert(self.original)   # 한 버전이면 변환됨
                self.assertTrue((self.original / "rag_predictions.jsonl").exists())
                (self.original / "rag_predictions.jsonl").unlink()
            else:
                with self.assertRaisesRegex(SystemExit, "데이터 버전"):
                    self.convert(self.original)
                self.assertFalse((self.original / "rag_predictions.jsonl").exists())

    def test_rag_version_must_match_the_one_recorded_when_the_run_started(self):
        def prepare(started):
            meta = {"questions_by_id": {"R01": "테스트"}, "targets": {"rag": self.targets["rag"]},
                    "services": {"rag": {"data": started}}}
            (self.original / "meta.json").write_text(json.dumps(meta))
            self.write_response(self.original, "rag", 200, {"people": [], "data_version": {
                "data_hash": "B", "as_of": "20261201", "embed_model": "m", "embed_dim": 3, "chunk_version": "1", "finished_at": "later"}})
            (self.original / "rag_predictions.jsonl").unlink(missing_ok=True)

        same = {"data_hash": "B", "as_of": "20261201", "embed_model": "m", "embed_dim": 3, "chunk_version": "1", "finished_at": "earlier"}
        prepare(same)   # 적재 시각만 다르면 같은 데이터
        self.convert(self.original)
        self.assertTrue((self.original / "rag_predictions.jsonl").exists())
        prepare(dict(same, data_hash="A"))   # 첫 질문 전에 적재가 바뀐 경우
        with self.assertRaisesRegex(SystemExit, "시작 때 기록한 버전"):
            self.convert(self.original)
        self.assertFalse((self.original / "rag_predictions.jsonl").exists())
        for legacy in (None, {"error": "URLError"}, {"status": "old"}):   # 버전을 못 남긴 예전 실행은 응답끼리만 비교
            prepare(legacy)
            self.convert(self.original)
            self.assertTrue((self.original / "rag_predictions.jsonl").exists())

    def test_different_retry_endpoint_cannot_replace_a_prediction(self):
        self.write_response(self.original, "agent", 200, {"status": "end"})
        self.write_response(self.original, "rag", 503, {})
        self.write_meta(self.retry, {"rag": "http://other.example.invalid/rag/search"})
        self.write_response(self.retry, "rag", 200, {"people": []})

        with self.assertRaisesRegex(SystemExit, "주소"):
            self.convert(self.original, self.retry)
        self.assertFalse((self.original / "agent_predictions.jsonl").exists())

    def test_retry_from_same_target_converts_both_predictions(self):
        self.write_response(self.original, "agent", 200, {"status": "end"})
        self.write_response(self.original, "rag", 503, {})
        self.write_meta(self.retry, {"rag": self.targets["rag"]})
        self.write_response(self.retry, "rag", 200, {"people": [{"person_id": "V0001"}]})

        self.convert(self.original, self.retry)
        self.assertTrue((self.original / "agent_predictions.jsonl").is_file())
        rag = json.loads((self.original / "rag_predictions.jsonl").read_text())
        self.assertEqual(rag["person_ids"], ["V0001"])

    def test_retry_keeps_first_valid_response_per_question(self):
        questions = {"R01": "첫 질문", "R02": "두 번째 질문", "R03": "세 번째 질문"}
        second_retry = self.retry.parent / "retry-2"
        second_retry.mkdir()
        targets = {"rag": self.targets["rag"]}
        for folder in (self.original, self.retry, second_retry):
            meta = {"questions_by_id": questions, "targets": targets}
            (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

        def write(folder, rows):
            with (folder / "rag_responses.jsonl").open("w", encoding="utf-8") as stream:
                for qid, status, pid in rows:
                    record = {"id": qid, "question": questions[qid], "status": status,
                              "response": {"people": [{"person_id": pid}]} if pid else {}}
                    stream.write(json.dumps(record) + "\n")

        write(self.original, [("R01", 200, "V0001"), ("R02", 503, None), ("R03", 503, None)])
        write(self.retry, [("R01", 200, "V0099"), ("R02", 200, "V0002"), ("R03", 503, None)])
        write(second_retry, [("R02", 503, None), ("R03", 200, "V0003")])
        self.convert(self.original, self.retry, second_retry)
        rows = (self.original / "rag_predictions.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(row)["person_ids"] for row in rows], [["V0001"], ["V0002"], ["V0003"]])

    def test_agent_person_table_reads_rows_when_people_empty(self):
        self.write_meta(self.original, {"agent": self.targets["agent"]})
        self.write_response(
            self.original,
            "agent",
            200,
            {
                "status": "ready",
                "shape": {"type": "table", "kind": "person"},
                "people": [],
                "rows": [{"person_id": "V0056", "person_name": "홍길동"}, {"person_id": "V0060", "person_name": "김철수"}],
                "total": 2,
            },
        )
        self.convert(self.original)
        agent = json.loads((self.original / "agent_predictions.jsonl").read_text())
        self.assertEqual(agent["person_ids"], ["V0056", "V0060"])
        self.assertEqual(agent["count"], 2)

    def test_agent_person_table_rejects_malformed_rows(self):
        self.write_meta(self.original, {"agent": self.targets["agent"]})
        self.write_response(
            self.original,
            "agent",
            200,
            {
                "status": "ready",
                "shape": {"type": "table", "kind": "person"},
                "people": [],
                "rows": [{"name": "missing_id"}],
                "total": 1,
            },
        )
        with self.assertRaises(SystemExit):
            self.convert(self.original)

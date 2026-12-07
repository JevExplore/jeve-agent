import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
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

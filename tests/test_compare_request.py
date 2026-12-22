import json
import sys
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from importlib import import_module
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "compare"), *sys.path]):
    runner = import_module("compare.run")


class CompareRequestTest(unittest.TestCase):
    def test_internal_token_is_only_set_as_unredirected_header(self):
        response = MagicMock(status=200)
        response.read.return_value = b'{"people":[]}'
        with patch.object(runner, "TOKEN", "example"), patch.object(runner.OPENER, "open") as urlopen:
            urlopen.return_value.__enter__.return_value = response
            status, _, payload = runner.call("http://example.invalid/rag/search", {"question": "테스트"}, 2)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-internal-token"), "example")
        self.assertNotIn("X-internal-token", request.headers)
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"people": []})

    def test_redirect_is_recorded_as_failure(self):
        self.assertTrue(any(isinstance(handler, runner.NoRedirects) for handler in runner.OPENER.handlers))
        self.assertIsNone(runner.NoRedirects().redirect_request(None, None, 302, "", {}, None))
        error = HTTPError("http://example.invalid/rag/search", 302, "", {}, BytesIO(b""))
        with patch.object(runner.OPENER, "open", side_effect=error) as urlopen:
            status, _, payload = runner.call("http://example.invalid/rag/search", {"question": "테스트"}, 2)

        self.assertEqual(status, 302)
        self.assertFalse(runner.valid("rag", {"status": status, "response": payload}))
        urlopen.assert_called_once()

    def test_existing_comparison_files_are_left_intact(self):
        with runner_test_output() as (questions, output):
            metadata = output / "meta.json"
            response = output / "rag_responses.jsonl"
            metadata.write_text("previous run", encoding="utf-8")
            response.write_text("previous response", encoding="utf-8")

            with patch.object(sys, "argv", ["run.py", str(questions), "--out", str(output)]):
                with patch.object(runner, "call") as call, redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    runner.main()

            call.assert_not_called()
            self.assertEqual(metadata.read_text(), "previous run")
            self.assertEqual(response.read_text(), "previous response")

    def test_duplicate_or_missing_question_ids_are_rejected(self):
        with runner_test_output() as (questions, _):
            with self.assertRaisesRegex(ValueError, "--only"):
                runner.load_questions(questions, "R99")
            line = questions.read_text(encoding="utf-8")
            questions.write_text(line + line, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "중복"):
                runner.load_questions(questions, None)

    def test_comparison_writes_expected_question_set_to_new_folder(self):
        with runner_test_output() as (questions, output):
            argv = ["run.py", str(questions), "--targets", "rag", "--only", "R01", "--out", str(output)]
            with patch.object(sys, "argv", argv), patch.object(runner, "call", return_value=(200, 0.5, {"people": []})):
                with redirect_stdout(StringIO()):
                    runner.main()
            self.assertEqual(json.loads((output / "meta.json").read_text())["questions_by_id"], {"R01": "테스트"})
            self.assertEqual(json.loads((output / "rag_responses.jsonl").read_text())["id"], "R01")


@contextmanager
def runner_test_output():
    with TemporaryDirectory() as folder:
        questions = Path(folder) / "questions.jsonl"
        line = json.dumps({"id": "R01", "question": "테스트"}, ensure_ascii=False)
        questions.write_text(line + "\n", encoding="utf-8")
        output = Path(folder) / "output"
        output.mkdir()
        yield questions, output

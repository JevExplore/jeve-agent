from io import BytesIO
import sys
from urllib.error import HTTPError
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock, patch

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

import importlib
import os
import sys
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient


class ApiHealthTest(unittest.TestCase):
    def setUp(self):
        store = Mock()
        store.load.return_value = []
        store.counts.return_value = {"people": 0, "chunks": 0}
        with patch.dict(sys.modules), patch.dict(os.environ, {"INTERNAL_API_TOKEN": "synthetic-test-token"}):
            sys.modules.pop("app.main", None)
            with patch("app.store.open_store", return_value=store), patch("app.config.RERANK", False):
                self.service = importlib.import_module("app.main")
        self.client = TestClient(self.service.app)
        self.addCleanup(self.client.close)

    def test_health_probe_does_not_initialize_model_or_require_token(self):
        with patch.object(self.service.rerank, "available", return_value=True), patch.object(self.service.rerank, "model") as model:
            response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        model.assert_not_called()

    def test_model_warmup_requires_the_internal_token(self):
        with patch.object(self.service.rerank, "available", return_value=True), patch.object(self.service.rerank, "model") as model:
            self.assertEqual(self.client.get("/health?warm=true").status_code, 401)
            model.assert_not_called()
            response = self.client.get("/health?warm=true", headers={"X-Internal-Token": "synthetic-test-token"})

        self.assertEqual(response.status_code, 200)
        model.assert_called_once()

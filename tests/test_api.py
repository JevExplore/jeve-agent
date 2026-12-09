import importlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import numpy as np

from app import ingest, search
from app.config import EMBED_DIM
from app.store import Store
from compare.to_predictions import rag, valid


class ApiHealthTest(unittest.TestCase):
    def setUp(self):
        store = Mock()
        store.load.return_value = []
        store.runs.return_value = (None, None)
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

    def test_ingest_search_and_compare_prediction(self):
        # 합성 원천과 임시 SQLite만 사용한다. 모델 호출은 결정적인 응답으로 대체한다.
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        raw = Path(temp.name)
        store = Store(raw / "pipeline.sqlite")
        self.addCleanup(store.db.close)
        people = (
            ("V0001", "테스트 인물", "응용팀", "20140410"),
            ("V0002", "테스트 인물", "데이터팀", "20090410"),
            ("V0003", "함께 일한 인물", "개발팀", "20180410"),
        )
        for person_id, name, team, hire_date in people:
            profile = {
                "person_id": person_id, "person_name": name, "ax_start_year": hire_date,
                "career_history": [{"team_name": team, "start_date": "20200101", "end_date": "현재"}],
                "project": [{"row_id": f"{person_id}-001", "project_name": "공통 사업",
                             "period": "20210101 - 20211231"}],
            }
            (raw / f"{person_id}.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")

        def embed(texts):
            vectors = np.zeros((len(texts), EMBED_DIM), dtype=np.float32)
            vectors[:, 0] = 1
            return vectors

        def structured(stage, schema, system, body, usage):
            if stage == "route":
                return {"answer_type": "people",
                        "anchor": {"kind": "person", "name": "테스트 인물", "team": "데이터팀"},
                        "search_queries": []}
            self.assertEqual(stage, "judge")
            self.assertIn("기준 인물(V0002)", body)
            if "판단할 사람(V0003)" in body:
                return {"fit": "yes", "reason": "공통 사업 참여", "evidence_rows": ["V0003-001", "V0003-099"]}
            return {"fit": "no", "reason": "일치 근거 없음", "evidence_rows": []}

        headers = {"X-Internal-Token": "synthetic-test-token"}
        question = "데이터팀 테스트 인물 님과 같이 일한 사람"
        with (
            patch.object(self.service, "store", store),
            patch.object(self.service, "searcher", search.Searcher(store)),
            patch.object(ingest, "RAW_DIR", raw),
            patch.object(ingest, "embed", side_effect=embed),
            patch.object(search, "embed", side_effect=embed),
            patch.object(search, "structured", side_effect=structured),
        ):
            ingested = self.client.post("/rag/ingest", headers=headers)
            retried = self.client.post("/rag/ingest", headers=headers)
            answer = self.client.post("/rag/search", headers=headers, json={"question": question, "rerank": False})

        self.assertEqual(ingested.status_code, 200)
        self.assertEqual(ingested.json()["people"], 3)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["skipped"], 3)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["anchor_person_id"], "V0002")
        # 검색 응답과 /health가 방금 적재한 원천·모델·기준일을 같이 알려 줌
        version = answer.json()["data_version"]
        self.assertEqual(version["source_hash"], ingested.json()["source_hash"])
        self.assertEqual((version["scope"], version["embed_model"], version["as_of"]),
                         ("full", ingest.EMBED_MODEL, ingest.AS_OF))
        record = {"id": "synthetic", "status": answer.status_code, "response": answer.json()}
        self.assertTrue(valid("rag", record))
        self.assertEqual(rag(record), {
            "id": "synthetic", "person_ids": ["V0003"], "evidence": {"V0003": ["V0003-001"]},
            "uncertain_person_ids": [], "count": 1,
        })

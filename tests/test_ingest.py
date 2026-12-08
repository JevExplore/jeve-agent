import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import ingest, openai_client
from app.config import EMBED_DIM
from app.store import PgStore, Store


class IngestTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.raw = Path(temp.name)

    def write_profile(self, file_id, person_id=None, row_ids=()):
        profile = {
            "person_id": person_id or file_id,
            "person_name": "테스트 인물",
            "project": [{"row_id": row_id} for row_id in row_ids],
        }
        (self.raw / f"{file_id}.json").write_text(json.dumps(profile), encoding="utf-8")

    def test_invalid_source_batch_is_rejected_before_embedding_or_writes(self):
        self.write_profile("V0001")
        for person_id, rows in [
            ("V0099", []),
            ("V0002", ["V0001-001"]),
            ("V0002", ["V0002-001", "V0002-001"]),
            ("V0002", ["V0002-000"]),
        ]:
            with self.subTest(person_id=person_id, rows=rows):
                self.write_profile("V0002", person_id, rows)
                store = Mock()
                with patch.object(ingest, "RAW_DIR", self.raw), patch.object(ingest, "embed") as embed:
                    with self.assertRaises(ValueError):
                        ingest.ingest(store)
                embed.assert_not_called()
                self.assertEqual(store.mock_calls, [])

    def test_unchanged_profile_is_reused_and_embedding_model_change_is_not(self):
        self.write_profile("V0001", row_ids=["V0001-001"])
        store = Store(self.raw / "test.sqlite")
        self.addCleanup(store.db.close)
        make_vectors = lambda texts: np.ones((len(texts), EMBED_DIM), dtype=np.float32)
        with patch.object(ingest, "RAW_DIR", self.raw), patch.object(ingest, "embed", side_effect=make_vectors) as embed:
            self.assertEqual(ingest.ingest(store, log=lambda _: None)["people"], 1)
            self.assertEqual(ingest.ingest(store, log=lambda _: None)["skipped"], 1)
            with patch.object(ingest, "EMBED_MODEL", "other-model"):
                self.assertEqual(ingest.ingest(store, log=lambda _: None)["people"], 1)
        self.assertEqual(embed.call_count, 2)

    def test_invalid_vectors_preserve_existing_person(self):
        self.write_profile("V0001", row_ids=["V0001-001"])
        chunks, fingerprint = ingest.prepare_profile(self.raw / "V0001.json")
        store = Store(self.raw / "test.sqlite")
        self.addCleanup(store.db.close)
        store.replace_person("V0001", "source.json", fingerprint, chunks, np.ones((len(chunks), EMBED_DIM)), "model")
        for vectors in [
            np.ones((len(chunks) - 1, EMBED_DIM)),
            np.ones((len(chunks), EMBED_DIM - 1)),
            np.full((len(chunks), EMBED_DIM), np.nan),
        ]:
            with self.subTest(shape=vectors.shape):
                with self.assertRaisesRegex(ValueError, "벡터가 하나씩"):
                    store.replace_person("V0001", "other.json", "bad", chunks, vectors, "model")
                with self.assertRaisesRegex(ValueError, "벡터가 하나씩"):
                    PgStore.__new__(PgStore).replace_person("V0001", "other.json", "bad", chunks, vectors, "model")
                self.assertEqual(store.content_hash("V0001"), fingerprint)
                self.assertEqual(store.counts()["chunks"], len(chunks))


    def test_sqlite_rejects_an_existing_store_with_another_embedding_dimension(self):
        self.write_profile("V0001")
        chunks, fingerprint = ingest.prepare_profile(self.raw / "V0001.json")
        database = self.raw / "previous.sqlite"
        store = Store(database)
        try:
            store.replace_person("V0001", "source.json", fingerprint, chunks, np.ones((len(chunks), EMBED_DIM)), "model")
        finally:
            store.db.close()
        with patch("app.store.EMBED_DIM", EMBED_DIM + 1):
            with self.assertRaisesRegex(ValueError, "새 SQLite"):
                Store(database)
        reopened = Store(database)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.content_hash("V0001"), fingerprint)
        self.assertEqual(reopened.counts()["chunks"], len(chunks))


class EmbeddingResponseTest(unittest.TestCase):
    def test_api_batch_is_reordered_by_response_index(self):
        response = SimpleNamespace(
            data=[SimpleNamespace(index=1, embedding=[0.0, 1.0]), SimpleNamespace(index=0, embedding=[1.0, 0.0])],
            usage=SimpleNamespace(total_tokens=2),
        )
        with patch.object(openai_client, "EMBED_DIM", 2), patch.object(openai_client, "client") as client:
            client.return_value.embeddings.create.return_value = response
            np.testing.assert_array_equal(openai_client.embed(["first", "second"]), [[1.0, 0.0], [0.0, 1.0]])

    def test_duplicate_response_indices_are_rejected(self):
        response = SimpleNamespace(
            data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])] * 2,
            usage=SimpleNamespace(total_tokens=2),
        )
        with patch.object(openai_client, "EMBED_DIM", 2), patch.object(openai_client, "client") as client:
            client.return_value.embeddings.create.return_value = response
            with self.assertRaisesRegex(ValueError, "응답 인덱스"):
                openai_client.embed(["first", "second"])

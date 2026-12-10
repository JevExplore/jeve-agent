import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import ingest, openai_client
from app.config import EMBED_DIM
from app.store import PgStore, Store, data_hash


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
                store.apply_ingest.assert_not_called()   # 데이터는 안 바꾸고 실패 기록만 남김
                store.record_run.assert_called_once()
                self.assertEqual(store.record_run.call_args.args[0]["status"], "failed")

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


    def make_store(self):
        store = Store(self.raw / "gen.sqlite")
        self.addCleanup(store.db.close)
        return store

    @staticmethod
    def make_vectors(texts):
        return np.ones((len(texts), EMBED_DIM), dtype=np.float32)

    def run_ingest(self, store, **kwargs):
        with patch.object(ingest, "RAW_DIR", self.raw), patch.object(ingest, "embed", side_effect=self.make_vectors):
            return ingest.ingest(store, log=lambda _: None, **kwargs)

    def test_failure_while_embedding_keeps_the_previous_generation_and_records_it(self):
        self.write_profile("V0001", row_ids=["V0001-001"])
        store = self.make_store()
        self.run_ingest(store)
        before = store.person_hashes()
        self.write_profile("V0001", row_ids=["V0001-001", "V0001-002"])
        self.write_profile("V0002", row_ids=["V0002-001"])
        calls = []

        def flaky(texts):
            calls.append(texts)
            if len(calls) == 2:
                raise RuntimeError("embedding unavailable")
            return self.make_vectors(texts)

        with patch.object(ingest, "RAW_DIR", self.raw), patch.object(ingest, "embed", side_effect=flaky):
            with self.assertRaises(RuntimeError):
                ingest.ingest(store, log=lambda _: None)
        self.assertEqual(store.person_hashes(), before)   # 첫 사람만 새 내용으로 바뀐 혼합 상태가 없음
        ok, failed = store.runs()
        self.assertEqual(ok["status"], "ok")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("embedding unavailable", failed["error"])

    def test_missing_people_are_kept_unless_prune_is_requested_on_a_full_ingest(self):
        for person in ("V0001", "V0002"):
            self.write_profile(person, row_ids=[f"{person}-001"])
        store = self.make_store()
        self.run_ingest(store)
        (self.raw / "V0002.json").unlink()   # S3 동기화가 불완전한 상황과 같음
        result = self.run_ingest(store)
        self.assertEqual((result["removed"], result["missing"]), (0, 1))
        self.assertEqual(set(store.person_hashes()), {"V0001", "V0002"})
        self.assertEqual(self.run_ingest(store, prune=True, dry_run=True)["removed"], 1)
        self.assertEqual(set(store.person_hashes()), {"V0001", "V0002"})
        with self.assertRaises(ingest.SourceError):
            self.run_ingest(store, only=["V0001"], prune=True)
        self.assertEqual(self.run_ingest(store, prune=True)["removed"], 1)
        self.assertEqual(set(store.person_hashes()), {"V0001"})
        self.assertEqual((store.counts()["people"], store.runs()[0]["people"]), (1, 1))

    def test_storage_failure_is_recorded_as_failed_and_not_as_the_latest_success(self):
        self.write_profile("V0001", row_ids=["V0001-001"])
        store = self.make_store()
        self.run_ingest(store)
        first = store.runs()[0]
        self.write_profile("V0001", row_ids=["V0001-001", "V0001-002"])
        real_insert = store._insert_run
        calls = []

        def fail_first(run):   # 데이터를 반영한 뒤 성공 기록을 쓰는 단계에서 실패 → 전부 롤백. 실패 기록은 정상으로 씀
            calls.append(run["status"])
            if len(calls) == 1:
                raise RuntimeError("disk full")
            return real_insert(run)

        with patch.object(store, "_insert_run", side_effect=fail_first):
            with self.assertRaises(RuntimeError):
                self.run_ingest(store)
        self.assertEqual(calls, ["ok", "failed"])
        ok, failed = store.runs()
        self.assertEqual(ok["run_id"], first["run_id"])
        self.assertEqual(ok["source_hash"], first["source_hash"])
        # 실패한 적재의 새 내용은 저장소에 반영되지 않음
        self.assertNotEqual(store.person_hashes()["V0001"], ingest.prepare_profile(self.raw / "V0001.json")[1])
        self.assertEqual((failed["status"], failed["data_hash"], failed["error"].split(":")[0]), ("failed", None, "RuntimeError"))
        self.assertEqual(store.latest_run_id(), first["run_id"])

    def test_partial_ingest_reports_the_stored_content_not_the_attempted_source(self):
        for person in ("V0001", "V0002"):
            self.write_profile(person, row_ids=[f"{person}-001"])
        store = self.make_store()
        self.run_ingest(store)
        applied = store.runs()[0]
        self.write_profile("V0002", row_ids=["V0002-001", "V0002-002"])   # 원천만 바뀌고 V0002는 적재하지 않음
        self.run_ingest(store, only=["V0001"])
        partial = store.runs()[0]
        self.assertNotEqual(partial["source_hash"], applied["source_hash"])   # 시도한 원천은 달라짐
        self.assertEqual(partial["data_hash"], applied["data_hash"])           # 저장된 내용은 그대로
        self.run_ingest(store, only=["V0002"])
        self.assertNotEqual(store.runs()[0]["data_hash"], applied["data_hash"])
        self.assertEqual(store.runs()[0]["data_hash"], data_hash(store.person_hashes()))

    def test_unreadable_source_json_is_a_source_error(self):
        (self.raw / "V0001.json").write_bytes(b"\xff not json")
        store = self.make_store()
        with self.assertRaises(ingest.SourceError):
            self.run_ingest(store)
        self.assertEqual(store.runs()[1]["status"], "failed")

    def test_dry_run_changes_nothing_and_reports_removals(self):
        self.write_profile("V0001")
        store = self.make_store()
        self.run_ingest(store)
        self.write_profile("V0001", row_ids=["V0001-001"])
        self.assertEqual(self.run_ingest(store, dry_run=True)["people"], 1)
        self.assertEqual(store.runs()[0]["updated"], 1)   # 처음 적재 기록 그대로
        self.assertEqual(self.run_ingest(store)["people"], 1)

    def test_empty_source_and_unknown_only_id_are_rejected_without_deleting(self):
        self.write_profile("V0001")
        store = self.make_store()
        self.run_ingest(store)
        with self.assertRaises(ValueError):
            self.run_ingest(store, only=["V0009"])
        (self.raw / "V0001.json").unlink()
        with self.assertRaises(ValueError):   # S3 동기화가 비면 전체 삭제로 이어지면 안 됨
            self.run_ingest(store)
        self.assertEqual(set(store.person_hashes()), {"V0001"})
        self.assertEqual(store.runs()[1]["status"], "failed")

    def test_run_records_source_hash_and_chunk_version_changes_reingest(self):
        self.write_profile("V0001", row_ids=["V0001-001"])
        store = self.make_store()
        self.run_ingest(store)
        first = store.runs()[0]
        self.assertEqual((first["scope"], first["as_of"], first["embed_dim"], first["chunk_version"]),
                         ("full", ingest.AS_OF, EMBED_DIM, ingest.CHUNK_VERSION))
        self.assertEqual(self.run_ingest(store)["skipped"], 1)
        self.assertEqual(store.runs()[0]["source_hash"], first["source_hash"])
        with patch.object(ingest, "CHUNK_VERSION", "next"):
            self.assertEqual(self.run_ingest(store)["people"], 1)
        self.write_profile("V0001", row_ids=["V0001-001", "V0001-002"])
        self.run_ingest(store)
        self.assertNotEqual(store.runs()[0]["source_hash"], first["source_hash"])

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

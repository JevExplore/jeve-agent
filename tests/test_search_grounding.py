import unittest
from unittest.mock import Mock, patch

from app.chunks import person_chunks
from app.search import GenerationChanged, Searcher, failure_summary


def profile(person_id):
    return {
        "person_id": person_id,
        "project": [
            {"row_id": f"{person_id}-001", "period": "20240101 - 20241231"},
            {"row_id": f"{person_id}-002", "period": "20060101 - 20061231"},
        ],
    }


def route(answer_type):
    return {"answer_type": answer_type, "anchor": {"kind": "none", "name": "", "team": ""}, "search_queries": []}


class SearchGroundingTest(unittest.TestCase):
    def setUp(self):
        store = Mock()
        store.runs.return_value = (None, None)
        store.latest_run_id.return_value = None
        store.load.return_value = person_chunks(profile("V0001")) + person_chunks(profile("V0002"))
        self.searcher = Searcher(store)
        self.project = next(i for i, c in enumerate(self.searcher.chunks) if "V0001-001" in c["row_ids"])
        self.old_project = next(i for i, c in enumerate(self.searcher.chunks) if "V0001-002" in c["row_ids"])

    @patch("app.search.structured")
    def test_judge_evidence_only_uses_rows_in_visible_chunks(self, structured):
        structured.side_effect = [
            route("people"),
            {"fit": "yes", "reason": "검토 완료",
             "evidence_rows": ["V0001-001", "V0001-001", "V0001-002", "V0001-099", "V0002-001"]},
        ]
        self.searcher.chunks[self.old_project]["text"] += "a" * 13000
        hits = [self.project, self.old_project]
        scores = {self.project: 2, self.old_project: 1}
        with patch.object(self.searcher, "retrieve", return_value=(hits, scores, [hits])):
            result = self.searcher.search("질문", use_rerank=False)

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["people"][0]["evidence_rows"], ["V0001-001"])
        prompt = structured.call_args.args[3]
        self.assertIn("V0001-001", prompt)
        self.assertNotIn("V0001-002", prompt)

    @patch("app.search.structured")
    def test_unverified_project_citations_only_defer_cited_positive_results(self, structured):
        for cited, count in ((["V0001-999"], 0), ([], 1)):
            structured.side_effect = [
                route("people"), {"fit": "yes", "reason": "근거 판단", "evidence_rows": cited},
            ]
            with self.subTest(cited=cited), patch.object(
                self.searcher, "retrieve", return_value=([self.project], {self.project: 1}, [[self.project]])
            ):
                result = self.searcher.search("질문", use_rerank=False)
                self.assertEqual(result["count"], count)
                self.assertEqual([item["person_id"] for item in result["uncertain"]], ["V0001"] if cited else [])

    @patch("app.search.structured")
    def test_list_answer_removes_rows_and_people_outside_visible_context(self, structured):
        structured.side_effect = [
            route("entities"),
            {"answer_text": "프로젝트", "person_ids": ["V0002", "V0001", "V0001", "V0099"],
             "items": [{"value": "프로젝트", "evidence_rows": ["V0001-099", "V0002-001", "V0001-001"]}]},
        ]
        with patch.object(self.searcher, "retrieve", return_value=([self.project], {self.project: 1}, [[self.project]])):
            result = self.searcher.search("프로젝트 목록", use_rerank=False)

        self.assertEqual(result["people"], [{"person_id": "V0001"}])
        self.assertEqual(result["items"][0]["evidence_rows"], ["V0001-001"])


class GenerationTest(unittest.TestCase):
    def searcher_for(self, chunks, runs=(None, None)):
        store = Mock()
        store.load.return_value = chunks
        store.runs.return_value = runs
        store.latest_run_id.return_value = None
        return Searcher(store)

    def test_chunk_with_foreign_ids_is_rejected_when_loading(self):
        own = person_chunks(profile("V0001"))
        foreign_chunk = [dict(c, chunk_id="V0002#1") if i == 0 else c for i, c in enumerate(own)]
        foreign_row = [dict(c, row_ids=["V0002-001"]) if c["row_ids"] else c for c in own]
        for chunks in (foreign_chunk, foreign_row):
            with self.assertRaisesRegex(ValueError, "ID가 서로 맞지 않습니다"):
                self.searcher_for(chunks)

    def test_data_version_comes_from_the_last_finished_run(self):
        run = dict(status="ok", scope="full", source_hash="abc", as_of="20261201", embed_model="m", embed_dim=3,
                   chunk_version="1", finished_at="2026-12-09T10:00:00+0900", people=1, error=None)
        failed = dict(run, status="failed", error="RuntimeError: x")
        searcher = self.searcher_for(person_chunks(profile("V0001")), (run, failed))
        self.assertEqual(searcher.data_version["source_hash"], "abc")
        self.assertNotIn("people", searcher.data_version)
        self.assertEqual(searcher.failed_run["error"], "RuntimeError: x")
        self.assertIsNone(self.searcher_for([]).data_version)   # 적재 기록이 없는 예전 데이터

    def test_search_keeps_its_generation_when_reload_happens_midway(self):
        old_run = dict(status="ok", scope="full", source_hash="s1", data_hash="old", as_of="20261201", embed_model="m",
                       embed_dim=3, chunk_version="1", finished_at="t1", run_id=5)
        store = Mock()
        store.load.return_value = person_chunks(profile("V0001"))
        store.runs.return_value = (old_run, None)
        store.latest_run_id.return_value = 5
        searcher = Searcher(store)
        old_hit = next(i for i, c in enumerate(searcher.chunks) if "V0001-001" in c["row_ids"])

        def retrieve_then_reload(*_args, **_kwargs):
            hits = [old_hit]
            store.load.return_value = person_chunks(profile("V0002"))   # 새 세대 (검색 도중 /rag/ingest가 끝남)
            store.runs.return_value = (dict(old_run, data_hash="new"), None)
            searcher.reload()
            return hits, {old_hit: 1}, [hits]

        with patch.object(searcher, "retrieve", side_effect=retrieve_then_reload), patch("app.search.structured") as structured:
            structured.side_effect = [route("people"),
                                      {"fit": "yes", "reason": "ok", "evidence_rows": ["V0001-001"]}]
            result = searcher.search("질문", use_rerank=False)

        self.assertEqual(result["data_version"]["data_hash"], "old")
        self.assertEqual(result["candidate_ids"], ["V0001"])
        self.assertEqual(result["people"][0]["evidence_rows"], ["V0001-001"])
        self.assertEqual(searcher.data_version["data_hash"], "new")   # 다음 요청부터 새 세대

    def test_load_reads_chunks_and_run_from_the_same_run(self):
        def run(number):
            return dict(status="ok", scope="full", source_hash="s", data_hash=f"d{number}", as_of="20261201", embed_model="m",
                        embed_dim=3, chunk_version="1", finished_at="t", run_id=number)
        store = Mock()
        committed = {"run": 5}   # 저장소에 마지막으로 끝난 적재 번호
        store.latest_run_id.side_effect = lambda: committed["run"]
        store.runs.side_effect = lambda: (run(committed["run"]), None)

        def load():
            chunks = person_chunks(profile(f"V000{committed['run'] - 4}"))   # 5 → V0001, 6 → V0002
            if committed["run"] == 5:
                committed["run"] = 6   # 글을 읽은 직후 다른 연결이 새 적재를 커밋
            return chunks
        store.load.side_effect = load
        searcher = Searcher(store)
        self.assertEqual(searcher.data_version["data_hash"], "d6")
        self.assertEqual({c["person_id"] for c in searcher.chunks}, {"V0002"})   # 옛 글에 새 번호가 붙지 않음
        self.assertEqual(store.load.call_count, 2)

        committed["run"] = 7   # 읽을 때마다 바뀌면 포기
        store.load.side_effect = lambda: (committed.update(run=committed["run"] + 1), person_chunks(profile("V0001")))[1]
        with self.assertRaises(GenerationChanged):
            searcher.reload()
        self.assertEqual(searcher.data_version["data_hash"], "d6")   # 실패해도 쓰던 세대는 그대로

    def test_search_fails_when_the_store_changed_after_the_generation_was_loaded(self):
        run = dict(status="ok", scope="full", source_hash="s", data_hash="d", as_of="20261201", embed_model="m",
                   embed_dim=3, chunk_version="1", finished_at="t", run_id=5)
        store = Mock()
        store.load.return_value = person_chunks(profile("V0001"))
        store.runs.return_value = (run, None)
        store.latest_run_id.return_value = 5
        searcher = Searcher(store)
        hit = 0

        def retrieve_while_ingest_commits(*_args, **_kwargs):
            store.latest_run_id.return_value = 6   # 저장소에 새 적재가 커밋됐지만 아직 reload 전
            return [hit], {hit: 1}, [[hit]]

        with patch.object(searcher, "retrieve", side_effect=retrieve_while_ingest_commits), patch("app.search.structured") as structured:
            structured.side_effect = [route("people"), route("people")]   # 재시도에서도 저장소가 계속 바뀌면 실패
            with self.assertRaises(GenerationChanged):
                searcher.search("질문", use_rerank=False)

    def test_search_reloads_once_when_another_process_ingested_and_retries(self):
        run = dict(status="ok", scope="full", source_hash="s", data_hash="d1", as_of="20261201", embed_model="m",
                   embed_dim=3, chunk_version="1", finished_at="t", run_id=5)
        store = Mock()
        store.load.return_value = person_chunks(profile("V0001"))
        store.runs.return_value = (run, None)
        store.latest_run_id.return_value = 5
        searcher = Searcher(store)
        calls = []

        def retrieve(*_args, **_kwargs):
            calls.append(searcher.data_version["data_hash"])
            if len(calls) == 1:   # 첫 시도 중에 CLI 적재가 커밋됨
                store.load.return_value = person_chunks(profile("V0002"))
                store.runs.return_value = (dict(run, run_id=6, data_hash="d2"), None)
                store.latest_run_id.return_value = 6
            hit = 0
            return [hit], {hit: 1}, [[hit]]

        with patch.object(searcher, "retrieve", side_effect=retrieve), patch("app.search.structured") as structured:
            structured.side_effect = [route("people"), route("people"),
                                      {"fit": "no", "reason": "x", "evidence_rows": []}]
            result = searcher.search("질문", use_rerank=False)

        self.assertEqual(result["data_version"]["data_hash"], "d2")   # 두 번째 시도는 새 세대
        self.assertEqual(result["candidate_ids"], ["V0002"])
        self.assertEqual(len(calls), 2)

    def test_search_reloads_before_starting_when_the_store_already_changed(self):
        run = dict(status="ok", scope="full", source_hash="s", data_hash="d1", as_of="a", embed_model="m",
                   embed_dim=3, chunk_version="1", finished_at="t", run_id=5)
        store = Mock()
        store.load.return_value = person_chunks(profile("V0001"))
        store.runs.return_value = (run, None)
        store.latest_run_id.return_value = 5
        searcher = Searcher(store)
        store.runs.return_value = (dict(run, run_id=7, data_hash="d3"), None)
        store.latest_run_id.return_value = 7
        with patch.object(searcher, "retrieve", return_value=([0], {0: 1}, [[0]])), patch("app.search.structured") as structured:
            structured.side_effect = [route("people"), {"fit": "no", "reason": "x", "evidence_rows": []}]
            result = searcher.search("질문", use_rerank=False)
        self.assertEqual(result["data_version"]["data_hash"], "d3")
        self.assertEqual(store.load.call_count, 2)

    def test_failure_summary_hides_the_error_message(self):
        failed = dict(status="failed", scope="full", finished_at="t", error="ValueError: V0001.json: 내용 노출 금지")
        self.assertEqual(failure_summary(failed), dict(status="failed", finished_at="t", scope="full", error_type="ValueError"))
        self.assertIsNone(failure_summary(None))


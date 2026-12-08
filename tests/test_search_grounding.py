import unittest
from unittest.mock import Mock, patch

from app.chunks import person_chunks
from app.search import Searcher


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

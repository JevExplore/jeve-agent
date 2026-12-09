import unittest
from unittest.mock import Mock, patch

from app.chunks import person_chunks
from app.search import Searcher


def profile(person_id, current_team, hire_year, past_team=None, name="테스트 인물"):
    history = [{"team_name": current_team, "end_date": "현재"}]
    if past_team:
        history.append({"team_name": past_team, "end_date": "20200101"})
    return {
        "person_id": person_id,
        "person_name": name,
        "career_history": history,
        "start_year": "20090302",
        "ax_start_year": hire_year,
    }


class SearchAnchorTest(unittest.TestCase):
    def setUp(self):
        self.first = profile("V0001", "서비스팀", "20140302", past_team="플랫폼팀")
        self.second = profile("V0002", "플랫폼팀", "20091130")
        self.store = Mock()
        self.store.runs.return_value = (None, None)
        self.store.latest_run_id.return_value = None
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher = Searcher(self.store)

    def test_team_uses_current_team_only(self):
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "플랫폼 팀", "플랫폼팀 테스트 인물 님과 같이 일한 사람"),
            ("V0002", False),
        )

    def test_past_team_in_summary_is_not_current_team_evidence(self):
        self.second["career_history"][0]["end_date"] = "20201130"
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher.reload()
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "플랫폼팀", "플랫폼팀 테스트 인물 님과 같이 일한 사람"),
            (None, True),
        )

    def test_conflicting_active_teams_are_not_current_team_evidence(self):
        self.second["career_history"].append({"team_name": "새 팀", "end_date": "현재"})
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher.reload()
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "플랫폼팀", "플랫폼팀 테스트 인물 님과 같이 일한 사람"),
            (None, True),
        )
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "", "09년에 입사한 테스트 인물 님과 같이 일한 사람"),
            ("V0002", False),
        )

    def test_company_hire_year_uses_company_field(self):
        for year in ("09", "2009"):
            with self.subTest(year=year):
                self.assertEqual(
                    self.searcher.resolve_person("테스트 인물", "", f"{year}년에 입사한 테스트 인물 님과 같이 일한 사람"),
                    ("V0002", False),
                )

    def test_insufficient_or_conflicting_evidence_stays_ambiguous(self):
        for team, question in [
            ("", "테스트 인물 님과 같이 일한 사람"),
            ("플랫폼팀", "테스트 인물 님과 같이 일한 사람"),
            ("다른 팀", "다른 팀 테스트 인물 님과 같이 일한 사람"),
            ("서비스팀", "서비스팀 09년에 입사한 테스트 인물 님과 같이 일한 사람"),
            ("", "09년 이후 테스트 인물 님과 같이 일한 사람"),
        ]:
            with self.subTest(question=question):
                self.assertEqual(self.searcher.resolve_person("테스트 인물", team, question), (None, True))

    @patch("app.search.structured")
    def test_explicit_team_and_company_hire_year_conflict_stops_search(self, structured):
        structured.return_value = {
            "answer_type": "people",
            "anchor": {"kind": "person", "name": "테스트 인물", "team": "서비스팀"},
            "search_queries": [],
        }
        for question in (
            "2009년 입사한 서비스팀 테스트 인물님과 같이 일한 사람",
            "서비스팀 테스트 인물님(2009년 입사)과 같이 일한 사람",
        ):
            with self.subTest(question=question), patch.object(self.searcher, "retrieve") as retrieve:
                result = self.searcher.search(question)
                self.assertEqual(result["narrow"], "unresolved_anchor")
                retrieve.assert_not_called()
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "플랫폼팀", "09년 입사한 플랫폼팀 테스트 인물님과 같이 일한 사람"),
            ("V0002", False),
        )

    def test_incomplete_competing_profile_cannot_be_ruled_out(self):
        self.first["ax_start_year"] = ""
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher.reload()
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "", "09년에 입사한 테스트 인물 님과 같이 일한 사람"),
            (None, True),
        )

    def test_invalid_hire_date_cannot_identify_a_candidate(self):
        self.second["ax_start_year"] = "20090230"
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher.reload()
        self.assertEqual(
            self.searcher.resolve_person("테스트 인물", "", "09년에 입사한 테스트 인물 님과 같이 일한 사람"),
            (None, True),
        )

    def test_unique_and_missing_name_paths_are_preserved(self):
        self.first["person_name"] = "다른 인물"
        self.store.load.return_value = person_chunks(self.first) + person_chunks(self.second)
        self.searcher.reload()
        self.assertEqual(self.searcher.resolve_person("테스트 인물", "", "테스트 인물 님의 이력"), ("V0002", False))
        self.assertEqual(self.searcher.resolve_person("없는 인물", "", "없는 인물 님의 이력"), (None, False))

    @patch("app.search.structured")
    def test_unresolved_anchor_stops_before_retrieval(self, structured):
        structured.return_value = {
            "answer_type": "people",
            "anchor": {"kind": "person", "name": "테스트 인물", "team": ""},
            "search_queries": [],
        }
        with patch.object(self.searcher, "retrieve") as retrieve:
            result = self.searcher.search("테스트 인물 님과 같이 일한 사람")
        self.assertIsNone(result["anchor_person_id"])
        self.assertEqual(result["people"], [])
        self.assertEqual(result["narrow"], "unresolved_anchor")
        self.assertIn("timings", result)
        retrieve.assert_not_called()
        structured.assert_called_once()


if __name__ == "__main__":
    unittest.main()

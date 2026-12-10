"""P(일반 프롬프팅) 판정기 오프라인 시험: 응답 파싱, 보기 이름 맞추기, 확정/사람 확인, 실패 처리."""

import json
import unittest
from types import SimpleNamespace

from structured import multi
from structured.rough import DECISION_RULE, RoughChoiceJudge, RoughMultiJudge, extract_json, match_label


def client_returning(text):
    sent = []

    def create(**request):
        sent.append(request)
        return SimpleNamespace(model="gpt-6-luna", usage=None, choices=[SimpleNamespace(
            finish_reason="stop", message=SimpleNamespace(content=text, refusal=None))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), sent


LABELS = ["S0053 TypeScript", "S0059 React", multi.NOT_APPLICABLE, multi.UNSURE]


class Parsing(unittest.TestCase):
    def test_fenced_json(self):
        self.assertEqual(extract_json('```json\n{"items": []}\n```'), {"items": []})
        self.assertEqual(extract_json('답은 다음과 같습니다. {"a": 1} 끝'), {"a": 1})
        self.assertIsNone(extract_json("{items: [}"))
        self.assertIsNone(extract_json("[1, 2]"))

    def test_label_matching(self):
        self.assertEqual(match_label("S0053 TypeScript", LABELS), "S0053 TypeScript")
        self.assertEqual(match_label("s0053  typescript", LABELS), "S0053 TypeScript")
        self.assertEqual(match_label("S0059", LABELS), "S0059 React")
        self.assertEqual(match_label("typescript", LABELS), "S0053 TypeScript")   # 코드 없이 이름만
        self.assertIsNone(match_label("S9999 Vue", LABELS))


class Judges(unittest.TestCase):
    def question(self):
        return {"items": {"type": "multi", "instructions": "고른다", "criteria": {label: None for label in LABELS}}}

    def test_multi_sends_no_schema_and_marks_invented(self):
        reply = json.dumps({"items": [{"text": "TS", "choice": "S0053 TypeScript", "decision": "확정"},
                                      {"text": "Vue", "choice": "S0100 Vue", "decision": "확정"},
                                      {"text": "리액", "choice": "S0059 React", "decision": "사람 확인"},
                                      {"text": "?", "choice": "S0059 React"}]})
        client, sent = client_returning("```json\n" + reply + "\n```")
        judge = RoughMultiJudge(client, "gpt-6-luna")
        answer = judge({"자유기술": "TS, Vue, 리액, ?"}, self.question())["items"]
        self.assertNotIn("response_format", sent[0])
        self.assertNotIn("logprobs", sent[0])
        self.assertEqual([s["choice"] for s in answer["selections"]],
                         ["S0053 TypeScript", multi.UNSURE, "S0059 React", "S0059 React"])
        self.assertEqual([s["self"] for s in answer["selections"]], [1.0, 0.0, 0.0, 0.0])
        self.assertEqual(judge.last_call["invented"], 1)
        system = sent[0]["messages"][0]["content"]
        self.assertIn(DECISION_RULE, system)
        self.assertNotIn("confidence", system)

    def test_multi_broken_json_is_whole_field_card(self):
        client, _ = client_returning('{"items": [{"text": "TS", "choice": ')
        judge = RoughMultiJudge(client, "gpt-6-luna")
        answer = judge({"자유기술": "TS"}, self.question())["items"]
        self.assertIsNone(answer["selections"])
        self.assertEqual(judge.last_call["error"], "invalid_json")

    def test_choice_maps_names_and_drops_invented(self):
        questions = {"pick": {"type": "choice", "instructions": "고른다", "criteria": {"C0001 SK텔레콤": None, "C0002 KT": None}},
                     "count": {"type": "choice", "instructions": "센다", "criteria": {"하나": None, "여러 개": None}}}
        client, _ = client_returning(json.dumps({"pick": {"choice": "C0009 LG", "decision": "확정"},
                                                 "count": {"choice": "하나", "decision": "확정"}}))
        judge = RoughChoiceJudge(client, "gpt-6-luna")
        result = judge({}, questions)
        self.assertEqual(result["count"], {"choice": "하나", "probabilities": {"하나": 1.0}})
        self.assertIsNone(result["pick"]["choice"])
        self.assertEqual(judge.last_call["invented"], 1)


class Decision(unittest.TestCase):
    def test_choice_decision(self):
        questions = {"pick": {"type": "choice", "instructions": "고른다", "criteria": {"C0001 SK텔레콤": None, "C0002 KT": None}}}
        client, _ = client_returning(json.dumps({"pick": {"choice": "C0002 KT", "decision": "사람 확인"}}))
        result = RoughChoiceJudge(client, "gpt-6-luna")({}, questions)
        self.assertEqual(result["pick"], {"choice": "C0002 KT", "probabilities": {"C0002 KT": 0.0}})

    def test_plain_instructions_are_short_and_use_names(self):
        text = multi.instructions_for("기술", "plain")
        self.assertIn("보기 이름", text)
        self.assertNotIn("보기 코드", text)
        self.assertNotIn("원문 표현이 두 보기", text)   # C의 맞춤 규칙은 없다


if __name__ == "__main__":
    unittest.main()

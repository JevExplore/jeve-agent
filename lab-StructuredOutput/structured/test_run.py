"""Offline contract tests for the model adapter and calibration runner."""

import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jev_loop.growth import write_jsonl
from jev_loop.project_row import normalize_project_row
from tests.test_jev_loop_project_row import PROFILE, RESOURCES, ROW

from structured.judge import OpenAIJudge
from structured.report import choose_threshold, comparison_markdown, confidence_bins
from structured.run import Replay, RequestLog, luna_cost


QUESTIONS = {
    "pick": {"type": "choice", "instructions": "Pick one", "criteria": {"S0001 Java": None, "S0002 SQL": "DB"}},
    "count": {"type": "choice", "instructions": "Count", "criteria": {"하나": None, "여러 개": None}},
}
VALID = {
    "pick": {"choice": "002", "confidence": 0.91, "alternatives": [{"label": "001", "confidence": 0.32}]},
    "count": {"choice": "001", "confidence": 0.99, "alternatives": []},
}


class Adapter(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("openai"), "OpenAI SDK 모의 HTTP 전송에 필요")
    def test_sdk_sends_both_questions_and_maps_codes_back(self):
        import httpx
        from openai import OpenAI

        seen = []

        def respond(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            data = json.loads(request.content)
            seen.append(data)
            return httpx.Response(200, json={
                "id": "unit-test", "object": "chat.completion", "created": 0, "model": "gpt-6-luna",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps(VALID),
                }}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                          "prompt_tokens_details": {"cached_tokens": 25, "cache_write_tokens": 10}},
            })

        with OpenAI(api_key="fake-unit-test-key", base_url="https://example.invalid/v1", max_retries=0,
                    http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
            judge = OpenAIJudge(client)
            result = judge({"조각": "SQL"}, QUESTIONS)

        self.assertEqual(result["pick"], {"choice": "S0002 SQL", "probabilities": {"S0001 Java": 0.32, "S0002 SQL": 0.91}})
        self.assertEqual(result["count"]["choice"], "하나")
        request, = seen
        schema = request["response_format"]["json_schema"]
        self.assertTrue(schema["strict"])
        self.assertEqual(schema["schema"]["required"], ["pick", "count"])
        self.assertEqual(schema["schema"]["properties"]["pick"]["properties"]["choice"]["enum"], ["001", "002"])
        self.assertEqual(judge.last_call["input_tokens"], 100)
        self.assertEqual(judge.last_call["cached_input_tokens"], 25)
        self.assertEqual(judge.last_call["attempts"], 1)

    def test_logprob_uses_exact_choice_span_without_other_scores(self):
        question = {"pick": QUESTIONS["pick"]}
        text = '{"pick":{"choice":"002","confidence":0.91,"alternatives":[]}}'
        prefix, suffix = text.split("002")
        tokens = [
            SimpleNamespace(bytes=list(piece.encode()), logprob=probability)
            for piece, probability in ((prefix, 0), ("002", -0.4), (suffix, 0))
        ]

        def response(current_tokens):
            return SimpleNamespace(model="gpt-6-luna", usage=None, choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=text),
                logprobs=SimpleNamespace(content=current_tokens),
            )])

        def create(**_):
            return reply

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        judge = OpenAIJudge(client, signal="logprob")
        reply = response(tokens)
        result = judge({}, question)
        self.assertAlmostEqual(result["pick"]["probabilities"]["S0002 SQL"], math.exp(-0.4))
        self.assertEqual(judge.last_call["question_scores"]["pick"]["self"], 0.91)

        reply = response([SimpleNamespace(bytes=list(text.encode()), logprob=-0.01)])
        self.assertIsNone(judge({}, question)["pick"]["choice"])
        self.assertEqual(judge.last_call["error"], "missing_logprob")


    def test_choice_only_asks_code_alone_and_keeps_code_distribution(self):
        """보기 코드만 받는 판: 스키마에 choice 하나, 확률은 코드 토큰 로그 확률, 그 자리 상위 후보가 보기별 확률."""
        question = {"pick": QUESTIONS["pick"]}
        text = '{"pick":{"choice":"002"}}'
        prefix, suffix = text.split("002")
        alt = lambda token, logprob: SimpleNamespace(token=token, logprob=logprob)
        tokens = [SimpleNamespace(bytes=list(prefix.encode()), logprob=0, top_logprobs=[]),
                  SimpleNamespace(bytes=list(b"002"), logprob=-0.1, top_logprobs=[alt("002", -0.1), alt("001", -2.4),
                                                                                   alt("0", -9.0)]),
                  SimpleNamespace(bytes=list(suffix.encode()), logprob=0, top_logprobs=[])]
        seen = []

        def create(**request):
            seen.append(request)
            return SimpleNamespace(model="gpt-6-luna", usage=None, choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=text), logprobs=SimpleNamespace(content=tokens))])

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        judge = OpenAIJudge(client, signal="logprob", choice_only=True, guidance="코드만")
        result = judge({}, question)
        schema = seen[0]["response_format"]["json_schema"]["schema"]["properties"]["pick"]
        self.assertEqual(list(schema["properties"]), ["choice"])
        self.assertEqual(result["pick"]["choice"], "S0002 SQL")
        self.assertAlmostEqual(result["pick"]["probabilities"]["S0002 SQL"], math.exp(-0.1))
        self.assertAlmostEqual(result["pick"]["probabilities"]["S0001 Java"], math.exp(-2.4))
        self.assertIsNone(judge.last_call["question_scores"]["pick"]["self"])
        with self.assertRaises(ValueError):
            OpenAIJudge(client, signal="self", choice_only=True)

    def test_choice_field_follows_engine_piece_rules_and_recount_matches(self):
        """B, C(v4): 보기 >= 기준 확정, 아래면 카드. 해당 없음 >= 기준 버림, 아래면 카드. 빠진 조각은 카드."""
        from structured.multi import make_choice_field
        from structured.thresholds import field_at
        catalog = {"S0001 Java": ("S0001", "언어", "Java"), "S0002 SQL": ("S0002", "DB", "SQL")}
        selections = [{"text": "Java", "choice": "S0001 Java", "logprob": 0.99, "self": None, "top": {}},
                      {"text": "SQL", "choice": "S0002 SQL", "logprob": 0.5, "self": None, "top": {}},
                      {"text": "3년", "choice": "해당 없음", "logprob": 0.95, "self": None, "top": {}}]
        asked = []

        def ask(state, questions):
            asked.append((state, questions))
            return {"items": {"type": "multi", "selections": selections}}

        normalize = make_choice_field("v4")
        out = normalize("Java, SQL, 3년, 무언가", catalog, ask, {}, "기술", threshold=0.9)
        criteria = asked[0][1]["items"]["criteria"]
        self.assertTrue({"해당 없음", "목록에 없음", "판단 불가"} <= set(criteria))
        self.assertEqual([c["id"] for c in out["confirmed"]], ["S0001"])
        self.assertEqual(out["dropped"], ["3년"])
        self.assertEqual(sorted((i["reason"], i["target"]) for i in out["issues"]),
                         [("LOW_PROB", "SQL"), ("UNSURE", "무언가")])
        branch = {"trace": {"steps": out["steps"]}}
        self.assertEqual(field_at(branch, 0.9), ({"S0001"}, True))
        selections[1]["logprob"] = 0.97
        out = normalize("Java, SQL, 3년", catalog, ask, {}, "기술", threshold=0.9)
        self.assertEqual(out["issues"], [])
        self.assertEqual(field_at({"trace": {"steps": out["steps"]}}, 0.9), ({"S0001", "S0002"}, False))
        self.assertEqual(field_at({"trace": {"steps": out["steps"]}}, 0.96), ({"S0001", "S0002"}, True))


class Calibration(unittest.TestCase):
    def test_new_project_request_is_reported_as_missing_during_replay(self):
        row = dict(ROW, client="사전에 없는 약칭", role="PM", tech="Java")

        def fake(_state, questions):
            selected = {"client": ("C1 SK텔레콤", 0.80)}
            return {question: {"choice": selected[question][0], "probabilities": {
                selected[question][0]: selected[question][1]}} for question in questions}

        log = RequestLog(fake)
        original = normalize_project_row(row, PROFILE, RESOURCES, log.for_row(row["row_id"], "phase1"),
                                         threshold=0.85, as_of="20261201")
        self.assertEqual([entry["question_ids"] for entry in log.entries], [["client"]])
        self.assertTrue(original["branches"]["client_project"]["issues"])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            write_jsonl(path / "requests.jsonl", log.entries)
            (path / "lab_summary.json").write_text("{}", encoding="utf-8")
            replay = RequestLog(None, Replay(path))
            normalize_project_row(row, PROFILE, RESOURCES, replay.for_row(row["row_id"], "phase1"),
                                  threshold=0.75, as_of="20261201")
        self.assertEqual([(entry["question_ids"], entry["error"]) for entry in replay.entries],
                         [(["client"], None), (["project"], "replay_missing")])

    def test_threshold_selection_caps_wrong_confirmations(self):
        def run(provider, threshold, wrong, pending):
            return {"provider": provider, "mode": "live", "settings": {
                "dataset_sha256": ["raw", "master", "gold"], "threshold": threshold,
                "signal": "self", "register": 0.95,
            }, "phase1": {"rows": 20, "errors": 0, "wrong": wrong, "pending_rows": pending}}

        jev = run("jev", 0.85, 1, 7)
        unsafe = run("openai", 0.80, 2, 1)
        selected = run("openai", 0.90, 1, 3)
        conservative = run("openai", 0.95, 0, 5)
        text = choose_threshold([jev, unsafe, selected, conservative])
        self.assertIn("--threshold 0.9`", text)
        self.assertIn("자동 확정", comparison_markdown([jev, selected], "phase1"))

    def test_cost_and_confidence_use_recorded_signals(self):
        price = luna_cost([{"model": "gpt-6-luna", "input_tokens": 100, "cached_input_tokens": 25,
                            "cache_write_tokens": 10, "output_tokens": 20}])
        self.assertAlmostEqual(price, (65 * 0.1 + 25 * 0.01 + 10 * 0.125 + 20 * 0.5) / 1_000_000)
        gold = {"V0001-001": {"project_id": "P0001", "tech_ids": ["S0001"], "role_ids": ["R0001"]}}
        bins = confidence_bins([{"row_id": "V0001-001", "answers": {"pick": {"choice": "S0001 Java"}},
                                 "question_scores": {"pick": {"self": 0.92, "logprob": 0.77}}}], gold, "openai")
        self.assertEqual(bins["self"][0]["accuracy"], 1)
        self.assertEqual(bins["logprob"][0]["min"], 0.7)


class MultiSelectCoverage(unittest.TestCase):
    """B는 조각마다 답이 있어야 한다: 답이 없거나 '해당 없음' 확신이 낮으면 카드."""

    def run_field(self, raw, answer, threshold=0.9):
        from structured.multi import make_normalize_field
        catalog = {"S0001 Java": ("S0001", "", "Java"), "S0002 Spring": ("S0002", "", "Spring")}
        ask = lambda state, questions: {"items": dict({"type": "multi", "unmatched": [], "excluded": []}, **answer)}
        return make_normalize_field("self")(raw, catalog, ask, {}, "기술", threshold)

    def test_silent_piece_becomes_card(self):
        out = self.run_field("Java, 방법론", {"selections": [
            {"choice": "S0001 Java", "text": "Java", "self": 0.99, "logprob": None}]})
        self.assertEqual([c["id"] for c in out["confirmed"]], ["S0001"])
        self.assertEqual([i["reason"] for i in out["issues"]], ["UNSURE"])

    def test_confident_exclusion_drops_and_unsure_exclusion_cards(self):
        sure = self.run_field("Java, 3년", {"selections": [
            {"choice": "S0001 Java", "text": "Java", "self": 0.99, "logprob": None}],
            "excluded": [{"text": "3년", "self": 0.95}]})
        self.assertEqual((sure["dropped"], sure["issues"]), (["3년"], []))
        unsure = self.run_field("방법론", {"selections": [], "excluded": [{"text": "방법론", "self": 0.6}]})
        self.assertEqual([i["reason"] for i in unsure["issues"]], ["UNSURE"])

"""P: 일반 프롬프팅 판정기. 스키마도 확률도 없이, 모델이 답과 함께 '확정' 또는 '사람 확인'을 직접 고른다 (12-08).

질문 구조는 B와 같다(기술, 역할은 칸 하나를 한 번에, 고객사와 프로젝트는 질문 묶음을 한 번에). 지시문은 흐름에 꼭 필요한 말만
쓴 러프판이다(multi.instructions_for(noun, "plain"), prompts_ko.apply_plain). 다른 점:

    - response_format 없음, logprobs 없음. "JSON만 출력하라"는 지시만 있다
    - 보기는 코드(001~) 대신 보기 이름 그대로 보여 주고, 답도 보기 이름으로 받는다
    - 모델이 고른 것마다 decision에 '확정' 또는 '사람 확인'을 적는다. '확정'은 1.0, 그 밖은 0.0으로 바꿔 기준 0.5로 돌린다
      (확정만 자동 확정, 나머지는 User2 카드). 사전 자동 등록은 끈다(--no-auto-register)

결과를 보기 전에 정한 규칙:

    1. 응답 전체가 JSON으로 읽히지 않거나 필요한 칸이 없으면 그 요청은 실패다. 칸 전체가 카드로 간다 (오류로 세지 않음).
       요청 기록의 error = "invalid_json" 또는 "invalid_shape"
    2. 답한 보기 이름은 다음 순서로 보기와 맞춘다: 보기 이름과 완전히 같음 → 공백과 대소문자를 무시하고 같음 →
       코드를 뺀 이름만 같은 보기가 하나뿐 → 앞의 코드(S0053 등)가 같은 보기가 하나뿐. 어느 것도 아니면 '지어낸 보기'로 세고 그 표현은 판단 불가 카드로 보낸다
    3. decision이 '확정'이 아니면(사람 확인, 빈 값, 다른 값) 카드로 간다
    4. 원문 표현을 빼먹으면 B, C와 같이 빠진 조각을 판단 불가 카드로 보낸다 (multi.make_choice_field 그대로)
"""
import json
import re
import threading
import time

from jev_loop.data import lookup_key

from .judge import MAX_ATTEMPTS, JudgeConfigurationError, _api_error, _backoff
from . import multi

CODE_PREFIX = re.compile(r"^([A-Z]\d{4})\b")
FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

DECISION_RULE = "고른 것마다 확실하면 '확정', 확실하지 않으면 '사람 확인'을 decision에 적는다. '사람 확인'은 담당자가 확인한다."
CONFIRM = "확정"
CHOICE_FORMAT = (
    "아래 형식의 JSON만 출력한다. 다른 설명은 쓰지 않는다.\n"
    '{"<질문 id>": {"choice": "<고른 보기의 이름 값 그대로>", "decision": "확정 또는 사람 확인"}, ...}\n'
    "질문 id는 questions에 있는 것을 모두 쓴다."
)
MULTI_FORMAT = (
    "아래 형식의 JSON만 출력한다. 다른 설명은 쓰지 않는다.\n"
    '{"items": [{"text": "<원문 표현 그대로>", "choice": "<고른 보기의 이름 값 그대로>", "decision": "확정 또는 사람 확인"}, ...]}'
)


def decision_score(value):
    """'확정'이면 1.0, 그 밖(사람 확인, 빈 값, 다른 값)은 0.0 → 기준 0.5로 돌리면 확정만 자동 확정된다."""
    return 1.0 if isinstance(value, str) and value.strip() == CONFIRM else 0.0


def extract_json(text):
    """``` 울타리를 벗기고 첫 { 부터 마지막 } 까지를 읽는다. 못 읽으면 None."""
    if not isinstance(text, str):
        return None
    body = FENCE.sub("", text.strip())
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(body[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def match_label(answer, labels):
    """답한 보기 이름 → 보기 이름. 못 맞추면 None (지어낸 보기)."""
    if not isinstance(answer, str) or not answer.strip():
        return None
    answer = answer.strip()
    if answer in labels:
        return answer
    key = lookup_key(answer)
    loose = [label for label in labels if lookup_key(label) == key]
    if len(loose) == 1:
        return loose[0]
    named = [label for label in labels if CODE_PREFIX.match(label) and lookup_key(label.split(" ", 1)[-1]) == key]
    if len(named) == 1:      # 코드 없이 이름만 답함
        return named[0]
    code = CODE_PREFIX.match(answer)
    if code:
        same = [label for label in labels if label.startswith(code[1] + " ") or label == code[1]]
        if len(same) == 1:
            return same[0]
    return None


def options_list(criteria):
    """보기를 [{이름, 설명}] 목록으로. 답의 choice에는 '이름'을 그대로 적게 한다 (설명의 분류명을 답하지 않게)."""
    return [{"이름": label, "설명": description} for label, description in criteria.items()]


class _RoughBase:
    def __init__(self, client, model):
        self.client, self.model = client, model
        self.served_model = None
        self._local = threading.local()

    @property
    def last_call(self):
        return getattr(self._local, "last_call", None)

    def _send(self, system, user, fallback):
        """요청을 보내고 (응답 글, 기록)을 돌려준다. 실패하면 (None, 기록)."""
        request = {"model": self.model, "store": False, "temperature": 0, "reasoning_effort": "none",
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        record = {"model": self.model, "input_tokens": None, "output_tokens": None, "cached_input_tokens": None,
                  "cache_write_tokens": None, "error": None, "attempts": 0, "question_scores": {}}
        self._local.last_call = record
        for attempt in range(1, MAX_ATTEMPTS + 1):
            record["attempts"] = attempt
            try:
                response = self.client.chat.completions.create(**request)
                break
            except Exception as error:
                reason, retryable = _api_error(error)
                if reason is None:
                    raise
                record["error"] = reason
                if not retryable:
                    raise JudgeConfigurationError(f"OpenAI 호출 설정을 확인하세요 ({reason}).") from None
                wait = _backoff(error, attempt)
                if attempt == MAX_ATTEMPTS or wait > 60:
                    return None, record
                time.sleep(wait)
        self.served_model = getattr(response, "model", None) or self.served_model
        usage = getattr(response, "usage", None)
        details = getattr(usage, "prompt_tokens_details", None)
        record.update(model=self.served_model or self.model, input_tokens=getattr(usage, "prompt_tokens", None),
                      output_tokens=getattr(usage, "completion_tokens", None),
                      cached_input_tokens=getattr(details, "cached_tokens", None),
                      cache_write_tokens=getattr(details, "cache_write_tokens", None), error=None)
        choice = (getattr(response, "choices", None) or [None])[0]
        if choice is None or getattr(choice.message, "refusal", None) or getattr(choice, "finish_reason", "stop") != "stop":
            record["error"] = "invalid_response"
            return None, record
        record["raw_text"] = choice.message.content
        return choice.message.content, record


class RoughChoiceJudge(_RoughBase):
    """고객사, 프로젝트 질문 묶음 (Jev Choice 꼴). 답: {질문 id: {choice: 보기 이름, decision}}."""

    def __call__(self, state, questions):
        if not questions:
            self._local.last_call = None
            return {}
        fallback = {question_id: {"choice": None, "probabilities": {}} for question_id in questions}
        instructions = "\n\n".join(f"[{question_id}]\n{question['instructions']}" for question_id, question in questions.items())
        rendered = {question_id: {"type": question["type"], "options": options_list(question["criteria"])}
                    for question_id, question in questions.items()}
        tail = DECISION_RULE + "\n\n" + CHOICE_FORMAT
        text, record = self._send(instructions + "\n\n" + tail,
                                  json.dumps({"state": state, "questions": rendered}, ensure_ascii=False), fallback)
        if text is None:
            return fallback
        parsed = extract_json(text)
        if parsed is None:
            record["error"] = "invalid_json"
            return fallback
        result, invented = {}, 0
        for question_id, question in questions.items():
            answer = parsed.get(question_id)
            if not isinstance(answer, dict):
                record["error"] = "invalid_shape"
                return fallback
            label = match_label(answer.get("choice"), list(question["criteria"]))
            score = decision_score(answer.get("decision"))
            record["question_scores"][question_id] = {"choice": label, "answered": answer.get("choice"), "self": score,
                                                      "logprob": None, "invented": label is None,
                                                      "decision": answer.get("decision")}
            if label is None:
                invented += 1
                continue      # 답 없음 → 엔진이 그 질문을 카드로 보낸다
            result[question_id] = {"choice": label, "probabilities": {label: score}}
        if invented:
            record["invented"] = invented
        if len(result) != len(questions):
            return {**fallback, **result}
        return result


class RoughMultiJudge(_RoughBase):
    """기술, 역할 칸 하나. 답: {items: [{text, choice: 보기 이름, decision}]}. 지어낸 보기는 판단 불가로 바꾼다."""

    def __call__(self, state, questions):
        (question_id, question), = questions.items()
        criteria = question["criteria"]
        fallback = {question_id: {"type": "multi", "selections": None, "unmatched": []}}
        tail = DECISION_RULE + "\n\n" + MULTI_FORMAT
        text, record = self._send(question["instructions"] + "\n\n" + tail,
                                  json.dumps({"state": state, "options": options_list(criteria)}, ensure_ascii=False), fallback)
        if text is None:
            return fallback
        parsed = extract_json(text)
        if parsed is None:
            record["error"] = "invalid_json"
            return fallback
        items = parsed.get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            record["error"] = "invalid_shape"
            return fallback
        selections, invented = [], 0
        for item in items:
            label = match_label(item.get("choice"), list(criteria))
            score = decision_score(item.get("decision"))
            if label is None:
                invented += 1
                label, score = multi.UNSURE, 0.0
            selections.append({"choice": label, "text": item.get("text") if isinstance(item.get("text"), str) else "",
                               "self": score, "logprob": None, "answered": item.get("choice"),
                               "decision": item.get("decision")})
        if invented:
            record["invented"] = invented
        record["question_scores"][question_id] = {"selections": selections, "unmatched": [], "excluded": []}
        return {question_id: {"type": "multi", "selections": selections, "unmatched": [], "excluded": []}}

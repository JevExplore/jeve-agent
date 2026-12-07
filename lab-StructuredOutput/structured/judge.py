"""OpenAI 판정 결과를 Jev Choice 인터페이스에 맞춘다."""

import json
import math
import os
import re
import threading
import time


DEFAULT_MODEL = "gpt-6-luna"
# 출력 형식 안내 (영어). 한국어 실행은 prompts_ko.SCHEMA_GUIDANCE
SCHEMA_GUIDANCE = (
    "For each question, return its selected criteria code in choice and a confidence "
    "from 0 to 1 that this choice is correct. List only plausible other criteria codes "
    "with their confidence under alternatives. Use an empty list if none."
)
# 보기 코드만 받는 판 (2026-11-28). 확률은 모델이 적는 값이 아니라 코드 토큰의 로그 확률로만 잰다.
# 코드 001~999는 토큰 하나라 그 자리의 상위 후보가 곧 보기들의 확률이다 (Jev Choice의 보기별 확률과 같은 꼴).
CHOICE_GUIDANCE = "For each question, return its selected criteria code in choice."
MAX_ALTERNATIVES = 5
MAX_ATTEMPTS = 3
_JSON_SPACE = re.compile(r"[ \t\n\r]*")
_JSON_DECODER = json.JSONDecoder()


class JudgeConfigurationError(RuntimeError):
    """실험 전체에 영향을 주는 API 설정 오류."""


def create_openai_client():
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise JudgeConfigurationError("로컬 .env에 OPENAI_API_KEY를 입력하세요.")
    try:
        from openai import OpenAI
    except ImportError:
        raise JudgeConfigurationError(
            "OpenAI Python SDK를 설치하세요. python -m pip install -r structured/requirements.txt"
        ) from None
    return OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=60.0, max_retries=0)


def _object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _question_payload(questions, choice_only=False):
    """동일한 보기 순서와 설명을 유지하고, 응답에만 짧은 보기 코드를 쓴다. choice_only면 질문마다 choice 하나만 받는다."""
    labels_by_id, rendered, schemas = {}, {}, {}
    score = {"type": "number", "minimum": 0, "maximum": 1}
    for question_id, question in questions.items():
        criteria = question["criteria"]
        labels = {f"{index:03d}": label for index, label in enumerate(criteria, 1)}
        labels_by_id[question_id] = labels
        option = {"type": "string", "enum": list(labels)}
        rendered[question_id] = {
            "type": question["type"],
            "criteria": {
                code: {"label": label, "description": criteria[label]}
                for code, label in labels.items()
            },
        }
        if choice_only:
            schemas[question_id] = _object_schema({"choice": option})
            continue
        schemas[question_id] = _object_schema({
            "choice": option,
            "confidence": score,
            "alternatives": {
                "type": "array",
                "maxItems": MAX_ALTERNATIVES,
                "items": _object_schema({"label": option, "confidence": score}),
            },
        })
    return labels_by_id, rendered, _object_schema(schemas)


def _member_spans(text, start=0):
    """유효한 JSON 객체의 직속 값과 문자 범위를 읽는다."""
    cursor = _JSON_SPACE.match(text, start).end() + 1
    while True:
        cursor = _JSON_SPACE.match(text, cursor).end()
        if text[cursor] == "}":
            return
        key, cursor = _JSON_DECODER.raw_decode(text, cursor)
        colon = _JSON_SPACE.match(text, cursor).end()
        value_start = _JSON_SPACE.match(text, colon + 1).end()
        value, end = _JSON_DECODER.raw_decode(text, value_start)
        yield key, value, value_start, end
        separator = _JSON_SPACE.match(text, end).end()
        if text[separator] != ",":
            return
        cursor = separator + 1


def _unambiguous_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON에 중복 키가 있습니다.")
        result[key] = value
    return result


def token_offsets(text, tokens):
    """바이트 위치 → 토큰 번호. 토큰을 이어 붙인 바이트가 응답과 다르면 None."""
    if not tokens or any(not getattr(token, "bytes", None) for token in tokens):
        return None
    chunks = [bytes(token.bytes) for token in tokens]
    if b"".join(chunks) != text.encode("utf-8"):
        return None
    offsets, offset = {0: 0}, 0
    for index, chunk in enumerate(chunks, 1):
        offset += len(chunk)
        offsets[offset] = index
    return offsets


def code_tokens(text, start, end, tokens, offsets):
    """JSON 문자열 값(start~end, 따옴표 포함) 안쪽에 정확히 맞는 토큰들. 경계가 안 맞으면 None."""
    begin_byte = len(text[:start + 1].encode("utf-8"))
    end_byte = len(text[:end - 1].encode("utf-8"))
    if begin_byte not in offsets or end_byte not in offsets:
        return None
    span = tokens[offsets[begin_byte]:offsets[end_byte]]
    if span and all(isinstance(t.logprob, (int, float)) and -9999 < t.logprob <= 0 for t in span):
        return span
    return None


def code_alternatives(span, labels):
    """코드가 토큰 하나일 때 그 자리 상위 후보 중 보기 코드인 것 → {보기 이름: 확률}. 고른 보기도 들어 있다."""
    if not span or len(span) != 1:
        return {}
    top = {}
    for alternative in getattr(span[0], "top_logprobs", None) or []:
        label = labels.get(alternative.token)
        if label is not None:
            top[label] = max(top.get(label, 0.0), math.exp(alternative.logprob))
    return top


def _logprob_scores(text, answers, tokens, labels_by_id=None, tops=None):
    """실제 응답과 바이트가 일치하고 선택값 안쪽과 경계가 맞는 토큰만 쓴다.
    tops에 dict를 넘기면 질문마다 코드 자리의 상위 후보 확률도 담는다 (labels_by_id 필요)."""
    offsets = token_offsets(text, tokens)
    if offsets is None:
        return {}

    scores = {}
    for question_id, _, answer_start, _ in _member_spans(text):
        for key, code, start, end in _member_spans(text, answer_start):
            if key != "choice" or code != answers[question_id]["choice"]:
                continue
            if text[start + 1:end - 1] != code:
                continue
            span = code_tokens(text, start, end, tokens, offsets)
            if span is None:
                continue
            scores[question_id] = math.exp(sum(token.logprob for token in span))
            if tops is not None and labels_by_id is not None:
                tops[question_id] = code_alternatives(span, labels_by_id[question_id])
    return scores


def _valid_score(value):
    return type(value) in (float, int) and 0 <= value <= 1


def _parse_answers(text, labels_by_id, choice_only=False):
    try:
        answers = json.loads(text, object_pairs_hook=_unambiguous_object)
    except (TypeError, ValueError):
        return None
    if not isinstance(answers, dict) or answers.keys() != labels_by_id.keys():
        return None
    for question_id, answer in answers.items():
        labels = labels_by_id[question_id]
        if choice_only:
            if not isinstance(answer, dict) or answer.keys() != {"choice"} or answer["choice"] not in labels:
                return None
            continue
        if not isinstance(answer, dict) or answer.keys() != {"choice", "confidence", "alternatives"}:
            return None
        choice = answer["choice"]
        if not isinstance(choice, str) or choice not in labels or not _valid_score(answer["confidence"]):
            return None
        if not isinstance(answer["alternatives"], list):
            return None
    return answers


def _self_alternatives(alternatives, labels, chosen):
    probabilities = {}
    for alternative in alternatives:
        if not isinstance(alternative, dict):
            continue
        code = alternative.get("label")
        value = alternative.get("confidence")
        if not isinstance(code, str) or code not in labels or code == chosen or not _valid_score(value):
            continue
        label = labels[code]
        probabilities[label] = max(probabilities.get(label, 0), value)
    ranked = sorted(probabilities.items(), key=lambda pair: -pair[1])
    return dict(ranked[:MAX_ALTERNATIVES])


def _api_error(error):
    status = getattr(error, "status_code", None)
    code = getattr(error, "code", None)
    if code in ("insufficient_quota", "billing_hard_limit_reached"):
        return "quota", False
    if status in (408, 409, 429) or isinstance(status, int) and status >= 500:
        return f"http_{status}", True
    if isinstance(status, int):
        return f"http_{status}", False
    if isinstance(error, (ConnectionError, TimeoutError)) or type(error).__name__ in (
        "APIConnectionError", "APITimeoutError"
    ):
        return "connection", True
    return None, False


def _backoff(error, attempt):
    headers = getattr(getattr(error, "response", None), "headers", {})
    raw = headers.get("retry-after")
    try:
        provider_wait = float(raw) if raw is not None else 0
    except (ValueError, TypeError):
        provider_wait = 0
    return max(2 ** (attempt - 1), provider_wait)


class OpenAIJudge:
    """동일한 질문 묶음을 한 번에 보내고 원래 Jev 보기 이름으로 복원한다."""

    def __init__(self, client, model=DEFAULT_MODEL, *, signal="self", logprobs=False, reasoning_effort="none",
                 guidance=None, choice_only=False):
        if signal not in ("self", "logprob"):
            raise ValueError("판정 신호는 self 또는 logprob이어야 합니다.")
        if choice_only and signal != "logprob":
            raise ValueError("보기 코드만 받는 판(choice_only)은 로그 확률로만 판정합니다.")
        self.choice_only = choice_only
        if (logprobs or signal == "logprob") and reasoning_effort not in (None, "none"):
            raise ValueError("로그 확률 실험에는 reasoning_effort=none이 필요합니다.")
        self.client = client
        self.model = model
        self.served_model = None
        self.signal = signal
        self.logprobs = logprobs or signal == "logprob"
        self.reasoning_effort = reasoning_effort
        self.guidance = guidance or SCHEMA_GUIDANCE
        self._local = threading.local()

    @property
    def last_call(self):
        return getattr(self._local, "last_call", None)

    def __call__(self, state, questions):
        if not questions:
            self._local.last_call = None
            return {}
        labels_by_id, rendered, schema = _question_payload(questions, self.choice_only)
        instructions = "\n\n".join(
            f"[{question_id}]\n{question['instructions']}" for question_id, question in questions.items()
        )
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": "jev_choice_answers", "strict": True, "schema": schema},
        }
        request = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions + "\n\n" + self.guidance},
                {"role": "user", "content": json.dumps({"state": state, "questions": rendered}, ensure_ascii=False)},
            ],
            "response_format": response_format,
            "store": False,
        }
        if self.reasoning_effort is not None:
            request["reasoning_effort"] = self.reasoning_effort
        if self.reasoning_effort in (None, "none"):
            request["temperature"] = 0
        if self.logprobs:
            request.update(logprobs=True, top_logprobs=5)

        record = {
            "model": self.model, "input_tokens": None, "output_tokens": None, "cached_input_tokens": None,
            "cache_write_tokens": None, "error": None, "attempts": 0, "question_scores": {},
        }
        self._local.last_call = record
        fallback = {question_id: {"choice": None, "probabilities": {}} for question_id in questions}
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
                    raise JudgeConfigurationError(
                        f"OpenAI 호출 설정을 확인하세요 ({reason}). 키, 사용량, 모델 접근 권한과 요청 옵션을 점검하세요."
                    ) from None
                wait = _backoff(error, attempt)
                if attempt == MAX_ATTEMPTS or wait > 60:
                    return fallback
                time.sleep(wait)

        served_model = getattr(response, "model", None)
        if served_model:
            self.served_model = served_model
            record["model"] = served_model
        usage = getattr(response, "usage", None)
        details = getattr(usage, "prompt_tokens_details", None)
        record.update(
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            cached_input_tokens=getattr(details, "cached_tokens", None),
            cache_write_tokens=getattr(details, "cache_write_tokens", None),
            error=None,
        )
        options = getattr(response, "choices", None) or []
        if not options:
            record["error"] = "missing_choice"
            return fallback
        option = options[0]
        message = option.message
        if getattr(message, "refusal", None):
            record["error"] = "refusal"
            return fallback
        finish = getattr(option, "finish_reason", "stop")
        if finish != "stop":
            record["error"] = "incomplete_response"
            return fallback

        text = getattr(message, "content", None)
        answers = _parse_answers(text, labels_by_id, self.choice_only)
        if answers is None:
            record["error"] = "invalid_response"
            return fallback
        token_data = getattr(getattr(option, "logprobs", None), "content", None)
        tops = {}
        logprobs = _logprob_scores(text, answers, token_data, labels_by_id, tops)
        result = {}
        for question_id, answer in answers.items():
            labels = labels_by_id[question_id]
            choice = labels[answer["choice"]]
            if self.choice_only:
                log_score = logprobs.get(question_id)
                top = tops.get(question_id) or {}
                record["question_scores"][question_id] = {"choice": choice, "self": None, "logprob": log_score,
                                                          "top": top}
                if log_score is not None:
                    probabilities = dict(top)
                    probabilities[choice] = log_score   # 보기별 확률 (Jev처럼). 판정은 고른 보기의 확률로만 한다
                    result[question_id] = {"choice": choice, "probabilities": probabilities}
                continue
            self_score = answer["confidence"]
            log_score = logprobs.get(question_id)
            alternatives = _self_alternatives(answer["alternatives"], labels, answer["choice"])
            record["question_scores"][question_id] = {
                "choice": choice, "self": self_score, "logprob": log_score, "self_alternatives": alternatives,
            }
            if self.signal == "logprob":
                score = log_score
                probabilities = {}
            else:
                score = self_score
                probabilities = dict(alternatives)
            if score is not None:
                probabilities[choice] = score
                result[question_id] = {"choice": choice, "probabilities": probabilities}
        if len(result) != len(questions):
            record["error"] = "missing_logprob"
            return fallback
        return result

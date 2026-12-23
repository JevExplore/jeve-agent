"""OpenAI 호출: 임베딩과 structured output. 계약된 API를 쓴다고 가정한다 (README 4장, store=False).

structured_output 비교 실험과 같은 설정: 온도 0, reasoning_effort none, 엄격한 json_schema.
"""
import json
import threading
import time

import numpy as np
from openai import OpenAI

from .config import EMBED_DIM, EMBED_MODEL, LLM_MODEL

_client = None
_lock = threading.Lock()
USAGE = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "embed_calls": 0, "embed_tokens": 0}


def client():
    global _client
    if _client is None:
        _client = OpenAI()
    return _client


def _retry(fn, tries=5):
    for attempt in range(tries):
        try:
            return fn()
        except Exception as error:   # 429, 5xx, 일시 오류는 기다렸다 다시
            if attempt == tries - 1:
                raise
            time.sleep(2 ** attempt)
            last = error
    raise last


def embed(texts, batch=64):
    """글 목록 → 정규화된 벡터 행렬 (코사인 = 내적)."""
    vectors = []
    for i in range(0, len(texts), batch):
        part = texts[i:i + batch]
        response = _retry(lambda part=part: client().embeddings.create(model=EMBED_MODEL, input=part, dimensions=EMBED_DIM))
        with _lock:
            USAGE["embed_calls"] += 1
            USAGE["embed_tokens"] += response.usage.total_tokens
        ordered = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in ordered] != list(range(len(part))):
            raise ValueError("임베딩 응답 인덱스가 요청과 일치하지 않습니다.")
        vectors.extend(item.embedding for item in ordered)
    matrix = np.asarray(vectors, dtype=np.float32) if vectors else np.empty((0, EMBED_DIM), dtype=np.float32)
    if matrix.shape != (len(texts), EMBED_DIM) or not np.isfinite(matrix).all():
        raise ValueError("임베딩 응답의 개수, 차원 또는 값이 유효하지 않습니다.")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms == 0):
        raise ValueError("정규화할 수 없는 임베딩 응답입니다.")
    return matrix / norms


def structured(name, schema, system, user, usage=None):
    """엄격한 JSON 스키마로 답을 받는다. usage가 있으면 그 요청의 토큰을 더한다."""
    request = dict(model=LLM_MODEL, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                   response_format={"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
                   temperature=0, reasoning_effort="none", store=False)
    response = _retry(lambda: client().chat.completions.create(**request))
    tokens = (response.usage.prompt_tokens, response.usage.completion_tokens)
    with _lock:
        USAGE["llm_calls"] += 1
        USAGE["input_tokens"] += tokens[0]
        USAGE["output_tokens"] += tokens[1]
    if usage is not None:
        usage["llm_calls"] = usage.get("llm_calls", 0) + 1
        usage["input_tokens"] = usage.get("input_tokens", 0) + tokens[0]
        usage["output_tokens"] = usage.get("output_tokens", 0) + tokens[1]
    return json.loads(response.choices[0].message.content)

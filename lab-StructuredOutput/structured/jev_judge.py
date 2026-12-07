"""Jev 판정기: 엔진의 jev_client와 같은 요청을 보내고, 응답의 usage(입력, 출력 토큰)를 요청 기록에 남긴다.

엔진의 jev_client는 answers만 돌려주고 usage를 버린다. 비용을 비교하려고 실험에서만 이 판정기를 쓴다.
요금 (docs.typesafe.ai/pricing, 2026-11-26 확인): 입력 100만 토큰당 $0.042, 출력은 무료.
"""
import json
import os
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from jev_loop.jev_client import DEFAULT_MODEL, MAXIMUM_ATTEMPTS, RETRY_STATUS_CODES, NoRedirect, endpoint

JEV_RATES = {"input_per_million": 0.042, "output_per_million": 0.0,
             "source": "https://docs.typesafe.ai/pricing", "date": "2026-11-26"}


def jev_cost(entries):
    tokens = [entry.get("input_tokens") for entry in entries]
    if not tokens or any(value is None for value in tokens):
        return None
    return sum(tokens) * JEV_RATES["input_per_million"] / 1_000_000


class JevJudge:
    def __init__(self, timeout=60):
        key = (os.getenv("TYPESAFE_API_KEY") or os.getenv("JEV_API_KEY") or "").strip()
        if not key:
            raise ValueError("TYPESAFE_API_KEY가 없습니다.")
        self.model = os.getenv("JEV_MODEL", "").strip() or DEFAULT_MODEL
        self.url = endpoint(os.getenv("JEV_BASE_URL", "").strip() or "https://api.typesafe.ai")
        self.key, self.timeout = key, timeout
        self.opener = build_opener(NoRedirect())
        self.served_model = None
        self._local = threading.local()

    @property
    def last_call(self):
        return getattr(self._local, "last_call", None)

    def __call__(self, state, questions):
        record = {"model": self.model, "input_tokens": None, "output_tokens": None, "cached_input_tokens": None,
                  "cache_write_tokens": None, "error": None, "attempts": 0, "question_scores": {}}
        self._local.last_call = record
        body = json.dumps({"model": self.model, "state": state, "questions": questions}, ensure_ascii=False).encode("utf-8")
        request = Request(self.url, data=body, headers={"Authorization": "Bearer " + self.key,
                                                        "Content-Type": "application/json"})
        for attempt in range(1, MAXIMUM_ATTEMPTS + 1):
            record["attempts"] = attempt
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    data = json.load(response)
                break
            except HTTPError as error:
                if error.code in RETRY_STATUS_CODES and attempt < MAXIMUM_ATTEMPTS:
                    time.sleep(2 ** (attempt - 1))
                    continue
                raise ValueError("Jev 요청 실패 (HTTP {}).".format(error.code)) from None
            except (URLError, TimeoutError):
                raise ValueError("Jev에 연결하지 못했습니다.") from None
        self.served_model = data.get("model") or self.served_model
        usage = data.get("usage") or {}
        record.update(model=self.served_model or self.model, input_tokens=usage.get("input_tokens"),
                      output_tokens=usage.get("output_tokens"))
        return data["answers"]

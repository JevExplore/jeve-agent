"""비교 실행기: 질문 파일의 질문마다 우리 검색 방식(검색 에이전트)과 현업 검색 방식(jeve-rag)을 차례로 부르고
응답과 걸린 시간을 저장한다. 채점은 하지 않는다 (정답은 클러스터에 올리지 않음, 로컬에서 to_predictions.py + score.py).

표준 라이브러리만 쓴다 (비교 pod limits 200m / 128Mi). 기본은 질문마다 두 서비스를 번갈아 한 번에 하나씩 부른다.
--parallel이면 질문마다 두 서비스를 같은 순간에 부르고 둘 다 끝나면 다음 질문으로 간다 (서로 다른 pod라 CPU는 안 겹치고,
같은 순간의 OpenAI 상태를 함께 겪어 시간 비교가 더 공정해진다. 한 서비스 안에서는 여전히 한 번에 한 질문).

    python3 run.py questions_only.jsonl --out results/1207
    환경 변수: INTERNAL_API_TOKEN (app-secrets), AGENT_URL, RAG_URL
"""
import argparse
import hashlib
import json
import os
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from to_predictions import valid  # 채점 변환과 같은 응답 검사 (같은 폴더)

AGENT_URL = os.getenv("AGENT_URL", "http://jeve-search-agent:8000")
RAG_URL = os.getenv("RAG_URL", "http://jeve-rag:8100")
TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
TARGETS = {
    # 검색 에이전트는 질문마다 세션을 Redis에 남긴다. 비교용 user_id로 따로 둠 (Spring을 거치지 않아 RDS search 기록은 안 남음)
    "agent": lambda q: (AGENT_URL + "/search/questions", {"question": q, "user_id": "compare-eval"}),
    "rag": lambda q: (RAG_URL + "/rag/search", {"question": q}),
}


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirects())


def call(url, body, timeout):
    data = json.dumps(body, ensure_ascii=False).encode()
    # X-Eval-Timings: 검색 에이전트가 단계별 시간(timings)을 응답에 붙임 (jeve-graphdb). RAG는 원래 timings를 줘서 헤더를 안 봄
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "X-Eval-Timings": "1"})
    req.add_unredirected_header("X-Internal-Token", TOKEN)
    started = time.perf_counter()
    try:
        with OPENER.open(req, timeout=timeout) as res:
            status, text = res.status, res.read().decode()
    except urllib.error.HTTPError as error:
        with error:
            status, text = error.code, error.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        status, text = None, json.dumps({"error": type(e).__name__, "detail": str(e)[:300]})
    seconds = time.perf_counter() - started
    try:
        payload = json.loads(text)
    except ValueError:
        payload = {"raw": text[:2000]}
    return status, round(seconds, 3), payload


def service_health(base, timeout=10):
    """실행 전에 두 서비스의 /health를 남긴다 (RAG는 적재 버전·기준일·모델이 들어 있음). 못 받으면 오류만 기록하고 계속한다."""
    try:
        with OPENER.open(urllib.request.Request(base + "/health"), timeout=timeout) as res:
            return json.loads(res.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        return {"error": type(error).__name__}


def load_questions(path, only):
    with Path(path).open(encoding="utf-8") as source:
        questions = [json.loads(line) for line in source if line.strip()]
    if not questions or any(
        not isinstance(question, dict)
        or any(not isinstance(question.get(key), str) or not question[key].strip() for key in ("id", "question"))
        for question in questions
    ):
        raise ValueError("질문 파일에는 비어 있지 않은 id와 question이 필요합니다.")

    ids = {question["id"] for question in questions}
    if len(ids) != len(questions):
        raise ValueError("질문 파일에 중복된 id가 있습니다.")
    if only is not None:
        selected = {id_.strip() for id_ in only.split(",")}
        if selected - ids:
            raise ValueError("--only에 질문 파일에 없는 id가 있습니다.")
        questions = [question for question in questions if question["id"] in selected]
    return questions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("questions")
    parser.add_argument("--out", default="results/" + time.strftime("%m%d_%H%M"))
    parser.add_argument("--targets", default="agent,rag")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--warmup", type=int, default=1, help="시간 통계에서 뺄 맨 앞 질문 수 (응답은 저장)")
    parser.add_argument("--only", help="쉼표로 질문 ID")
    parser.add_argument("--parallel", action="store_true", help="질문마다 두 서비스를 동시에 부름")
    args = parser.parse_args()

    try:
        questions = load_questions(args.questions, args.only)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    targets = [target.strip() for target in args.targets.split(",")]
    if set(targets) - TARGETS.keys() or len(set(targets)) != len(targets):
        parser.error("--targets에는 agent와 rag를 중복 없이 지정하세요.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    response_paths = {target: out / f"{target}_responses.jsonl" for target in TARGETS}
    if any(path.exists() for path in response_paths.values()):
        parser.error("이 경로에 기존 비교 응답이 있습니다. 새 --out 경로를 지정하세요.")
    meta_path = out / "meta.json"
    times = {t: {} for t in targets}   # 질문 ID별 시간 (정상 응답만)
    bases = {"agent": AGENT_URL, "rag": RAG_URL}
    meta = dict(started=time.strftime("%Y-%m-%d %H:%M:%S"), questions=args.questions, count=len(questions),
                questions_sha256=hashlib.sha256(Path(args.questions).read_bytes()).hexdigest(),
                services={t: service_health(bases[t]) for t in targets},
                targets={t: TARGETS[t]("")[0] for t in targets}, warmup=args.warmup, token_set=bool(TOKEN), parallel=args.parallel,
                questions_by_id={q["id"]: q["question"] for q in questions})
    # 첫 요청 전에 남긴다. 중간에 끊겨도 to_predictions.py가 어떤 질문이 빠졌는지 알 수 있게
    try:
        with meta_path.open("x", encoding="utf-8") as file:
            json.dump(meta, file, ensure_ascii=False, indent=2)
    except FileExistsError:
        parser.error("이 경로에 기존 비교 실행 기록이 있습니다. 새 --out 경로를 지정하세요.")

    def ask(t, question):
        url, body = TARGETS[t](question)
        return call(url, body, args.timeout)

    with ExitStack() as stack:
        files = {target: stack.enter_context(response_paths[target].open("x", encoding="utf-8")) for target in targets}
        pool = stack.enter_context(ThreadPoolExecutor(len(targets))) if args.parallel else None
        for n, q in enumerate(questions):
            order = targets if n % 2 == 0 else targets[::-1]   # 질문마다 순서를 바꿔 앞뒤 영향을 고르게
            if pool:
                answers = dict(zip(order, pool.map(lambda t, q=q: ask(t, q["question"]), order)))
            for t in order:
                status, seconds, payload = answers[t] if pool else ask(t, q["question"])
                files[t].write(json.dumps(dict(id=q["id"], question=q["question"], status=status, seconds=seconds,
                                               response=payload), ensure_ascii=False) + "\n")
                files[t].flush()
                if n >= args.warmup and valid(t, {"status": status, "response": payload}):
                    times[t][q["id"]] = seconds
                print(f"{q['id']} {t:5} {status} {seconds:6.2f}s", flush=True)
    # 시간은 모든 서비스가 정상 응답한 질문끼리만 비교한다 (실패한 질문이 한쪽에서만 빠지면 다른 문항 집합을 비교하게 됨)
    common = set.intersection(*(set(v) for v in times.values())) if times else set()
    summary = {}
    for t in targets:
        xs = sorted(times[t][i] for i in common)
        summary[t] = dict(n=len(xs), failed=max(0, len(questions) - args.warmup) - len(times[t]),
                          median=round(statistics.median(xs), 3) if xs else None,
                          p95=xs[min(len(xs) - 1, round(0.95 * (len(xs) - 1)))] if xs else None,
                          mean=round(sum(xs) / len(xs), 3) if xs else None)
    meta.update(finished=time.strftime("%Y-%m-%d %H:%M:%S"), seconds=summary)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()

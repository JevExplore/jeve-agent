"""질의 파이프라인 (README 6장).

질문 → ① 질문 분석(답 유형, 기준 인물, 검색어) → ② Hybrid 검색(BM25 + 벡터, RRF)
     → ③ Reranker로 다시 줄 세우기 (관계 질문 확장일 때는 검색어별 몫 보장) → 사람 단위 후보
     → ④ 사람 질문이면 후보마다 LLM 적합도 판단, 아니면 검색된 글로 LLM이 답 → 응답(답, 근거 row_id, 단계별 시간, 토큰)
"""
import copy
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np

from . import prompts, rerank
from .config import CONTEXT_CHARS, LLM_MODEL, QUERY_QUOTA, RERANK, RERANK_POOL, RRF_K, TOP_CHUNKS, TOP_PEOPLE, WORKERS
from .openai_client import embed, structured
from .textindex import BM25, tokenize

ROW_LINE = re.compile(r"^\| (V[0-9]{4,}-[0-9]{3,}) \| ([^|]*) \| ([^|]*) \|", re.M)
CURRENT_TEAM_LINE = re.compile(r"^- ([^|\n]*) \| [^|\n]* ~ 현재 \|", re.M)


def grounded_rows(row_ids, chunks):
    available = {
        row_id
        for chunk in chunks for row_id in chunk["row_ids"]
        if row_id.startswith(chunk["person_id"] + "-")
    }
    return list(dict.fromkeys(row_id for row_id in row_ids if row_id in available))


def check_generation(chunks):
    """덩어리의 ID가 자기 인물 것인지 확인한다. 근거 검증(grounded_rows)이 이 ID를 믿고 쓰기 때문이다."""
    for chunk in chunks:
        person = chunk["person_id"]
        if not chunk["chunk_id"].startswith(person + "#") or any(not row.startswith(person + "-") for row in chunk["row_ids"]):
            raise ValueError("적재된 덩어리의 인물·행 ID가 서로 맞지 않습니다. 전체를 다시 적재하세요.")


class GenerationChanged(Exception):
    """검색하는 동안 저장소의 적재가 바뀌어 읽은 글과 벡터가 같은 세대가 아니다. 잠시 뒤 다시 요청하면 된다."""


def data_version(run):
    """저장소에 실제로 들어 있는 내용의 버전 (검색 응답과 /health에 같은 값). 적재 기록이 없으면 None.
    data_hash가 저장된 내용의 식별자(평가 기준)이고, source_hash는 그 적재가 읽은 원천 폴더 전체의 해시다."""
    keys = ("data_hash", "source_hash", "scope", "as_of", "embed_model", "embed_dim", "chunk_version", "finished_at")
    return {key: run.get(key) for key in keys} if run else None


def failure_summary(run):
    """/health에 내려 줄 실패 요약. 오류 원문은 DB 기록에만 있고 여기에는 유형만 둔다."""
    if not run:
        return None
    return dict(status=run["status"], finished_at=run["finished_at"], scope=run["scope"],
                error_type=(run.get("error") or "").partition(":")[0] or None)


LOAD_ATTEMPTS = 3   # 불러오는 도중 적재가 끝나면 다시 읽는 횟수


class Generation:
    """한 번 불러온 적재 세대. 만든 뒤에는 바꾸지 않아서, 검색 하나가 이것을 잡고 있으면 도중에 reload가 끼어도 글·색인·버전이 같다."""

    def __init__(self, chunks, run, failed_run):
        check_generation(chunks)
        self.chunks = chunks
        self.run, self.failed_run = run, failed_run
        self.run_id = run.get("run_id") if run else None
        self.data_version = data_version(run)
        self.bm25 = BM25([c["text"] for c in chunks])
        self.by_person = defaultdict(list)
        for i, c in enumerate(chunks):
            self.by_person[c["person_id"]].append(i)


class Searcher:
    def __init__(self, store):
        self.store = store
        self.swap = threading.Lock()   # 세대를 바꾸는 동작끼리 겹쳐 오래된 세대로 되돌아가지 않게
        self.reload()

    # 세대는 한 속성(_gen)으로만 바꿔서 reload 도중에 일부만 새 값인 상태를 읽지 않게 한다
    chunks = property(lambda self: self._gen.chunks)
    bm25 = property(lambda self: self._gen.bm25)
    by_person = property(lambda self: self._gen.by_person)
    run_id = property(lambda self: self._gen.run_id)
    data_version = property(lambda self: self._gen.data_version)
    failed_run = property(lambda self: self._gen.failed_run)
    generation = property(lambda self: self._gen)   # 한 번 읽어 두고 쓰면 버전·건수·실패 기록이 같은 세대에서 나온다

    def reload(self):
        with self.swap:
            self._load()

    def _load(self):
        """글과 적재 기록을 같은 적재 번호에서 읽는다. 읽는 동안 다른 곳이 적재를 끝내면 번호가 달라지니 처음부터 다시 읽는다."""
        for _ in range(LOAD_ATTEMPTS):
            before = self.store.latest_run_id()
            chunks = self.store.load()
            run, failed_run = self.store.runs()
            if before == (run or {}).get("run_id") == self.store.latest_run_id():
                self._gen = Generation(chunks, run, failed_run)
                return
        raise GenerationChanged("적재가 계속 바뀌어 데이터를 읽지 못했습니다. 잠시 뒤 다시 시도하세요.")

    def reload_if_changed(self):
        """다른 곳(CLI 적재, 다른 서버)에서 저장소가 바뀌었으면 새 세대를 불러온다. 바뀌지 않았으면 아무것도 안 함."""
        with self.swap:
            if self.store.latest_run_id() != self.run_id:
                self._load()

    def refresh_failure(self):
        """적재가 실패한 뒤 /health에 바로 보이게 한다. 글과 색인은 그대로 두고 실패 기록만 바꾼다."""
        with self.swap:
            try:
                failed = self.store.runs()[1]
            except Exception:   # 기록을 못 읽어도 원래 적재 오류를 가리지 않는다
                return
            gen = copy.copy(self._gen)
            gen.failed_run = failed
            self._gen = gen

    def ensure_current(self):
        """저장소의 적재가 이 세대 그대로인지 확인한다 (벡터 검색은 저장소의 현재 상태를 읽기 때문)."""
        if self.store.latest_run_id() != self.run_id:
            raise GenerationChanged("검색 중에 적재가 바뀌었습니다. 다시 요청하세요.")

    # ---------------------------------------------------------------- 검색
    def retrieve(self, queries, k=TOP_CHUNKS):
        """검색어마다 BM25 순위와 벡터 순위를 만들고 RRF로 합친다.
        → (덩어리 상위 k, 덩어리별 RRF 점수, 검색어마다 그 검색어만의 RRF 순위)."""
        vectors = embed(queries)
        rrf, per_query = defaultdict(float), []
        for query, vector in zip(queries, vectors):
            keyword = self.bm25.scores(query)
            ranked_keyword = [i for i in np.argsort(-keyword)[:k * 2] if keyword[i] > 0]
            ranked_vector = self.store.nearest(vector, k * 2)   # SQLite는 numpy, pgvector는 DB가 계산
            own = defaultdict(float)
            for ranked in (ranked_keyword, ranked_vector):
                for rank, i in enumerate(ranked):
                    rrf[int(i)] += 1.0 / (RRF_K + rank + 1)
                    own[int(i)] += 1.0 / (RRF_K + rank + 1)
            per_query.append(sorted(own, key=lambda i: -own[i]))
        top = sorted(rrf, key=lambda i: -rrf[i])[:k]
        return top, rrf, per_query

    def people_from(self, top, score_of, n, exclude=(), combine="sum"):
        """덩어리를 사람 단위로 모아 상위 n명.
        사람 점수 = 그 사람 덩어리 점수의 합(RRF) 또는 최댓값(reranker: 맞는 행 하나면 충분한 질문이라)."""
        score, hits = defaultdict(float), defaultdict(list)
        for i in top:
            pid = self.chunks[i]["person_id"]
            if pid in exclude:
                continue
            if combine == "max":
                score[pid] = max(score[pid], score_of[i]) if pid in hits else score_of[i]
            else:
                score[pid] += score_of[i]
            hits[pid].append(i)
        order = sorted(score, key=lambda p: -score[p])[:n]
        return [(p, round(score[p], 5), hits[p]) for p in order]

    def context_chunks(self, indices, limit, keep_first=False):
        """길이 상한 안에서 모델에 실제로 보여 줄 덩어리."""
        selected, size = [], 0
        for i in indices:
            chunk = self.chunks[i]
            length = len(chunk["text"])
            if size + length > limit and (selected or not keep_first):
                break
            selected.append(chunk)
            size += length
        return selected

    def resolve_person(self, name, team, question):
        """(기준 인물 ID, 동명이인 판별 불가). 단일 이름이거나 단서가 한 명만 가리킬 때 확정한다."""
        if not name:
            return None, False

        candidates = {}
        for pid, indices in self.by_person.items():
            summary = next((self.chunks[i]["text"] for i in indices if self.chunks[i]["section"] == "프로필 요약"), "")
            _, _, details = summary.partition("\n")
            name_line, _, details = details.partition("\n")
            if name_line == f"이름: {name}":
                _, _, remaining = details.partition("\n")
                hire_line, _, _ = remaining.partition("\n")
                candidates[pid] = indices, hire_line
        if len(candidates) <= 1:
            return next(iter(candidates), None), False

        # 질문에 명시된 팀만 현재 소속 팀과 대조한다. 이력의 과거 팀과 자유기술은 사용하지 않는다.
        team_key = "".join(team.split())
        has_team = bool(team_key and team_key in "".join(question.split()))
        year = r"(?<![0-9])([0-9]{4}|[0-9]{2})\s*년"
        person = rf"{re.escape(name)}(?:\s*(?:님|씨))?"
        team_pattern = r"\s*".join(re.escape(char) for char in team_key)
        team_prefix = rf"(?:{team_pattern}\s+)?" if has_team else ""
        before = (
            rf"{year}\s*(?:에\s*)?(?:회사에\s*)?입사(?:한|하신|했던)?\s+"
            rf"{team_prefix}{person}(?=$|[\s,.?()]|와|과|이랑|의|은|는)"
        )
        after = rf"(?<![가-힣]){person}\s*\(\s*{year}\s*(?:회사\s*)?입사\s*\)"
        hire_years = set(re.findall(before, question)) | set(re.findall(after, question))
        if not has_team and not hire_years:
            return None, True

        possible = []
        for pid, (indices, hire_line) in candidates.items():
            teams = {
                "".join(value.split())
                for i in indices if self.chunks[i]["section"] == "경력"
                for value in CURRENT_TEAM_LINE.findall(self.chunks[i]["text"]) if value.strip()
            } if has_team else set()
            team_value = next(iter(teams)) if len(teams) == 1 else ""
            hire_value = hire_line.partition(", 회사 입사: ")[2].strip()
            hire_year = hire_value if re.fullmatch(r"[1-9][0-9]{3}", hire_value) else ""
            if re.fullmatch(r"[0-9]{8}", hire_value):
                try:
                    hire_year = str(date.fromisoformat(hire_value).year).zfill(4)
                except ValueError:
                    pass
            if has_team and team_value and team_value != team_key:
                continue
            if hire_years and hire_year and not all(hire_year.endswith(year) for year in hire_years):
                continue
            confirmed = (not has_team or bool(team_value)) and (not hire_years or bool(hire_year))
            possible.append((pid, confirmed))

        if len(possible) == 1 and possible[0][1]:
            return possible[0][0], False
        return None, True

    def person_history(self, person_id):
        """기준 인물의 이력(경력의 소속 팀과 기간, 프로젝트 수행이력) 글과, 다시 검색할 프로젝트명, 고객사."""
        texts, names = [], []
        for i in self.by_person[person_id]:
            if self.chunks[i]["section"] in ("경력", "프로젝트 수행이력"):
                texts.append(self.chunks[i]["text"])
            if self.chunks[i]["section"] == "프로젝트 수행이력":
                names += [f"{m.group(2).strip()} {m.group(3).strip()}".strip() for m in ROW_LINE.finditer(self.chunks[i]["text"])]
        return "\n\n".join(texts), list(dict.fromkeys(names))

    # ---------------------------------------------------------------- 질의
    def narrow(self, question, queries, top, rrf, per_query, relation, use_rerank, timings):
        """검색 결과를 덩어리 K개로 줄인다 → (덩어리, 덩어리 점수, 사람 점수 합치는 법, 방식 이름).
        - 관계 질문 확장: 검색어가 20개 넘게 늘어 K개를 나눠 갖기 어렵다. 검색어마다 자기 상위 몇 개를 보장한다.
          (reranker는 질문 글에 프로젝트명이 없어 이 질문에는 쓸 수 없다)
        - reranker: RRF 상위 POOL개를 질문과 한 쌍으로 다시 읽어 상위 K개
        - 둘 다 아니면 처음 판: RRF 상위 K개"""
        if relation:
            picked = list(dict.fromkeys(top[:TOP_CHUNKS] + [i for ranked in per_query for i in ranked[:QUERY_QUOTA]]))
            return picked, rrf, "sum", "quota"
        if use_rerank:
            t = time.perf_counter()
            pool = top[:RERANK_POOL]
            query_tokens = set(tokenize(" ".join(queries)))
            passages = [rerank.passage(self.chunks[i], query_tokens, self.bm25.idf) for i in pool]
            scored = dict(zip(pool, rerank.scores(question, passages)))
            timings["rerank"] = time.perf_counter() - t
            return sorted(pool, key=lambda i: -scored[i])[:TOP_CHUNKS], scored, "max", "rerank"
        return top[:TOP_CHUNKS], rrf, "sum", "rrf"

    def search(self, question, expand=True, top_people=TOP_PEOPLE, use_rerank=RERANK):
        # 이 요청이 읽을 세대를 고정한다. reload는 새 세대를 따로 만들어 바꾸므로 이 복사본은 요청이 끝날 때까지 그대로다.
        # 저장소가 다른 곳에서 바뀌었으면 시작 전에 새 세대로 바꾸고, 검색 도중 바뀐 것을 알게 되면 한 번만 다시 시도한다
        self.reload_if_changed()
        try:
            return copy.copy(self)._search(question, expand, top_people, use_rerank)
        except GenerationChanged:
            self.reload_if_changed()
            return copy.copy(self)._search(question, expand, top_people, use_rerank)

    def _search(self, question, expand, top_people, use_rerank):
        usage, timings, started = {}, {}, time.perf_counter()
        day = prompts.today()   # 한 질문 안에서는 같은 날짜 (자정을 넘겨도 단계마다 달라지지 않게)
        rule = prompts.date_rule(day)

        t = time.perf_counter()
        route = structured("route", prompts.ROUTE_SCHEMA, prompts.ROUTE_SYSTEM + rule, question, usage)
        timings["route"] = time.perf_counter() - t
        answer_type, anchor = route["answer_type"], route["anchor"]
        queries = [question] + [q for q in route["search_queries"] if q and q != question][:3]

        anchor_id, anchor_text, relation, ambiguous = None, "", False, False
        if anchor["kind"] == "person":
            anchor_id, ambiguous = self.resolve_person(anchor["name"].strip(), anchor["team"].strip(), question)
            if anchor_id:
                anchor_text, names = self.person_history(anchor_id)
                if expand and answer_type in ("people", "count"):
                    queries += names[:20]   # 확장판: 기준 인물의 프로젝트명, 고객사로 다시 검색
                    relation = True

        result = dict(question=question, today=day, model=LLM_MODEL, data_version=self.data_version, answer_type=answer_type, anchor=anchor, anchor_person_id=anchor_id,
                      queries=queries, expand=expand, rerank=use_rerank,
                      answer_text="", people=[], uncertain=[], items=[], count=None)
        if ambiguous:
            timings["total"] = time.perf_counter() - started
            result.update(narrow="unresolved_anchor", answer_text="동명이인을 구분할 수 없습니다. 현재 소속 팀이나 입사 연도를 알려 주세요.",
                          timings={k: round(v, 3) for k, v in timings.items()}, usage=usage)
            return result

        t = time.perf_counter()
        top, rrf, per_query = self.retrieve(queries, k=max(TOP_CHUNKS, RERANK_POOL) if use_rerank else TOP_CHUNKS)
        timings["retrieve"] = time.perf_counter() - t
        self.ensure_current()   # 벡터 검색이 읽은 저장소가 이 세대와 같은지
        top, chunk_score, combine, mode = self.narrow(question, queries, top, rrf, per_query, relation, use_rerank, timings)

        result["narrow"] = mode
        t = time.perf_counter()
        if answer_type in ("people", "count"):
            candidates = self.people_from(top, chunk_score, top_people, exclude={anchor_id} if anchor_id else (),
                                          combine=combine)
            head = f"질문: {question}\n"
            if anchor_text:
                head += f"\n기준 인물({anchor_id})의 이력:\n{anchor_text[:10000]}\n"

            def judge(candidate):
                pid, score, hits = candidate
                summary = next(i for i in self.by_person[pid] if self.chunks[i]["section"] == "프로필 요약")
                indices = [summary] + sorted(set(hits) - {summary})
                shown = self.context_chunks(indices, CONTEXT_CHARS, keep_first=True)
                body = "\n\n".join(chunk["text"] for chunk in shown)
                verdict = structured("judge", prompts.JUDGE_SCHEMA, prompts.JUDGE_SYSTEM + rule,
                                     head + f"\n판단할 사람({pid})의 프로필 일부:\n{body}", usage)
                cited_rows = verdict["evidence_rows"]
                verdict["evidence_rows"] = grounded_rows(cited_rows, shown)
                if verdict["fit"] == "yes" and cited_rows and not verdict["evidence_rows"]:
                    verdict["fit"] = "uncertain"
                    verdict["reason"] = "제공된 프로젝트 이력에서 인용 근거를 확인할 수 없습니다."
                return dict(person_id=pid, score=round(float(score), 5), **verdict)

            with ThreadPoolExecutor(WORKERS) as pool:
                verdicts = list(pool.map(judge, candidates))
            result["people"] = [v for v in verdicts if v["fit"] == "yes"]
            result["uncertain"] = [v for v in verdicts if v["fit"] == "uncertain"]
            result["count"] = len(result["people"])
            result["candidates"] = len(candidates)
            result["candidate_ids"] = [c[0] for c in candidates]   # 검색 탓과 판단 탓을 나눠 세려고
            result["answer_text"] = f"{len(result['people'])}명" + (f" (판단 보류 {len(result['uncertain'])}명)" if result["uncertain"] else "")
        else:
            indices = self.by_person[anchor_id] if anchor_id else top[:20]
            shown = self.context_chunks(indices, 30000)
            body = "\n\n".join(chunk["text"] for chunk in shown)
            answer = structured("answer", prompts.ANSWER_SCHEMA, prompts.ANSWER_SYSTEM + rule,
                                f"질문: {question}\n\n프로필 일부:\n{body}", usage)
            shown_people = {chunk["person_id"] for chunk in shown}
            person_ids = dict.fromkeys(pid for pid in answer["person_ids"] if pid in shown_people)
            for item in answer["items"]:
                item["evidence_rows"] = grounded_rows(item["evidence_rows"], shown)
            result.update(answer_text=answer["answer_text"], items=answer["items"],
                          people=[dict(person_id=pid) for pid in person_ids])
        timings["judge_or_answer"] = time.perf_counter() - t
        timings["total"] = time.perf_counter() - started
        result["timings"] = {k: round(v, 3) for k, v in timings.items()}
        result["usage"] = usage
        return result


def to_prediction(qid, result):
    """score.py 예측 꼴 (질문 하나에 한 줄)."""
    people = [p for p in result["people"] if p.get("person_id")]
    return dict(id=qid, person_ids=[p["person_id"] for p in people],
                evidence={p["person_id"]: p.get("evidence_rows", []) for p in people},
                uncertain_person_ids=[p["person_id"] for p in result.get("uncertain", [])],
                count=result.get("count"))

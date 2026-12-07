"""질의 파이프라인 (README 6장).

질문 → ① 질문 분석(답 유형, 기준 인물, 검색어) → ② Hybrid 검색(BM25 + 벡터, RRF)
     → ③ Reranker로 다시 줄 세우기 (관계 질문 확장일 때는 검색어별 몫 보장) → 사람 단위 후보
     → ④ 사람 질문이면 후보마다 LLM 적합도 판단, 아니면 검색된 글로 LLM이 답 → 응답(답, 근거 row_id, 단계별 시간, 토큰)
"""
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import prompts, rerank
from .config import CONTEXT_CHARS, LLM_MODEL, QUERY_QUOTA, RERANK, RERANK_POOL, RRF_K, TOP_CHUNKS, TOP_PEOPLE, WORKERS
from .openai_client import embed, structured
from .textindex import BM25, tokenize

ROW_LINE = re.compile(r"^\| (V\d{4}-\d{3}) \| ([^|]*) \| ([^|]*) \|", re.M)


class Searcher:
    def __init__(self, store):
        self.store = store
        self.reload()

    def reload(self):
        self.chunks = self.store.load()
        self.bm25 = BM25([c["text"] for c in self.chunks])
        self.by_person = defaultdict(list)
        for i, c in enumerate(self.chunks):
            self.by_person[c["person_id"]].append(i)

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

    def context(self, person_id, hit_indices, limit=CONTEXT_CHARS):
        """후보 한 명에게 보여 줄 글: 프로필 요약 + 검색에 걸린 덩어리 (순서대로, 길이 상한)."""
        summary = next(i for i in self.by_person[person_id] if self.chunks[i]["section"] == "프로필 요약")
        picked = [summary] + sorted(set(hit_indices) - {summary})
        out, size = [], 0
        for i in picked:
            text = self.chunks[i]["text"]
            if size + len(text) > limit and out:
                break
            out.append(text)
            size += len(text)
        return "\n\n".join(out)

    def find_person(self, name, team):
        """기준 인물 찾기: 프로필 요약의 이름이 같은 사람. 동명이인이면 팀이 맞는 사람."""
        if not name:
            return None
        found = [p for p, idx in self.by_person.items()
                 if any(self.chunks[i]["section"] == "프로필 요약" and f"이름: {name}\n" in self.chunks[i]["text"] for i in idx)]
        if len(found) > 1 and team:
            with_team = [p for p in found if any(team in self.chunks[i]["text"] for i in self.by_person[p])]
            found = with_team or found
        return found[0] if found else None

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
        usage, timings, started = {}, {}, time.perf_counter()
        day = prompts.today()   # 한 질문 안에서는 같은 날짜 (자정을 넘겨도 단계마다 달라지지 않게)
        rule = prompts.date_rule(day)

        t = time.perf_counter()
        route = structured("route", prompts.ROUTE_SCHEMA, prompts.ROUTE_SYSTEM + rule, question, usage)
        timings["route"] = time.perf_counter() - t
        answer_type, anchor = route["answer_type"], route["anchor"]
        queries = [question] + [q for q in route["search_queries"] if q and q != question][:3]

        anchor_id, anchor_text, relation = None, "", False
        if anchor["kind"] == "person":
            anchor_id = self.find_person(anchor["name"].strip(), anchor["team"].strip())
            if anchor_id:
                anchor_text, names = self.person_history(anchor_id)
                if expand and answer_type in ("people", "count"):
                    queries += names[:20]   # 확장판: 기준 인물의 프로젝트명, 고객사로 다시 검색
                    relation = True

        t = time.perf_counter()
        top, rrf, per_query = self.retrieve(queries, k=max(TOP_CHUNKS, RERANK_POOL) if use_rerank else TOP_CHUNKS)
        timings["retrieve"] = time.perf_counter() - t
        top, chunk_score, combine, mode = self.narrow(question, queries, top, rrf, per_query, relation, use_rerank, timings)

        result = dict(question=question, today=day, model=LLM_MODEL, answer_type=answer_type, anchor=anchor, anchor_person_id=anchor_id,
                      queries=queries, expand=expand, rerank=use_rerank, narrow=mode,
                      answer_text="", people=[], uncertain=[], items=[], count=None)
        t = time.perf_counter()
        if answer_type in ("people", "count"):
            candidates = self.people_from(top, chunk_score, top_people, exclude={anchor_id} if anchor_id else (),
                                          combine=combine)
            head = f"질문: {question}\n"
            if anchor_text:
                head += f"\n기준 인물({anchor_id})의 이력:\n{anchor_text[:10000]}\n"

            def judge(candidate):
                pid, score, hits = candidate
                verdict = structured("judge", prompts.JUDGE_SCHEMA, prompts.JUDGE_SYSTEM + rule,
                                     head + f"\n판단할 사람({pid})의 프로필 일부:\n{self.context(pid, hits)}", usage)
                # 근거는 판단받는 사람의 행만 (기준 인물의 행이 섞여 들어오면 채점이 틀어진다)
                verdict["evidence_rows"] = [r for r in verdict["evidence_rows"] if r.startswith(pid + "-")]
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
            if anchor_id:   # 특정 인물에 대한 질문이면 그 사람의 덩어리 전부
                texts = [self.chunks[i]["text"] for i in self.by_person[anchor_id]]
            else:
                texts = [self.chunks[i]["text"] for i in top[:20]]
            body, size = [], 0
            for text in texts:
                if size + len(text) > 30000:
                    break
                body.append(text)
                size += len(text)
            answer = structured("answer", prompts.ANSWER_SCHEMA, prompts.ANSWER_SYSTEM + rule,
                                f"질문: {question}\n\n프로필 일부:\n" + "\n\n".join(body), usage)
            result.update(answer_text=answer["answer_text"], items=answer["items"],
                          people=[dict(person_id=p) for p in answer["person_ids"]])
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

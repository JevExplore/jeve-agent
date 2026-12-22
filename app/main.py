"""FastAPI 서비스.

    output/.venv/bin/uvicorn app.main:app --port 8100

POST /rag/search  {"question": "...", "expand": true, "top_people": 40, "rerank": false}   (rerank를 빼면 RAG_RERANK 값)
POST /rag/ingest  {"only": ["V0009"], "prune": false}   (본문을 생략하면 전부, 내용이 같은 사람은 건너뜀. prune은 원천에 없는 사람을 삭제)
GET  /health
INTERNAL_API_TOKEN이 없으면 시작하지 않는다. /rag/* 및 /health?warm=true는 X-Internal-Token 헤더가 같아야 한다.
"""
import hmac
import os

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import rerank
from .config import AS_OF, EMBED_MODEL, LLM_MODEL, RERANK, RERANK_MODEL, TOP_PEOPLE
from .ingest import SourceError, ingest
from .search import GenerationChanged, Searcher, failure_summary
from .store import open_store

TOKEN = os.getenv("INTERNAL_API_TOKEN", "").encode()
if not TOKEN.strip():
    raise RuntimeError("INTERNAL_API_TOKEN을 설정해야 한다")


def check_token(x_internal_token: str = Header(default="")):
    if not hmac.compare_digest(x_internal_token.encode(), TOKEN):
        raise HTTPException(401, "X-Internal-Token이 맞지 않는다")


app = FastAPI(title="JevE 현업 방식 기준선 (LLM + Hybrid RAG)")
store = open_store()
searcher = Searcher(store)
if RERANK:   # 켜 두면 시작할 때 모델을 미리 불러온다 (첫 질문 시간에 모델 불러오는 시간이 섞이지 않게)
    rerank.model()


class SearchRequest(BaseModel):
    question: str
    expand: bool = True
    top_people: int = TOP_PEOPLE
    rerank: bool = RERANK


class IngestRequest(BaseModel):
    only: list[str] | None = None
    prune: bool = False   # 원천에 없는 사람을 삭제 (전체 적재에서만)


@app.get("/health")
def health(warm: bool = False, x_internal_token: str = Header(default="")):
    if warm:
        check_token(x_internal_token)
        if rerank.available():
            rerank.model()
    # data: 마지막으로 끝난 적재의 버전, last_failure: 그 뒤에 실패한 적재 (없으면 null)
    # 다른 곳에서 적재가 끝났으면 먼저 따라가고, 버전·건수·실패 기록은 한 세대에서 한꺼번에 읽는다 (DB 건수를 따로 세지 않음)
    searcher.reload_if_changed()
    gen = searcher.generation
    return dict(status="ok", as_of=AS_OF, llm=LLM_MODEL, embedding=EMBED_MODEL, rerank_default=RERANK, rerank_available=rerank.available(),
                reranker=RERANK_MODEL, data=gen.data_version, last_failure=failure_summary(gen.failed_run),
                people=len(gen.by_person), chunks=len(gen.chunks))


@app.post("/rag/search", dependencies=[Depends(check_token)])
def search(request: SearchRequest):
    if request.rerank and not rerank.available():
        raise HTTPException(400, "reranker가 이 서버에 없다 (requirements-rerank.txt). rerank=false로 부르거나 이미지에 넣어 다시 배포")
    try:
        return searcher.search(request.question, expand=request.expand, top_people=request.top_people,
                               use_rerank=request.rerank)
    except GenerationChanged as error:
        raise HTTPException(503, str(error)) from error


@app.post("/rag/ingest", dependencies=[Depends(check_token)])
def reingest(request: IngestRequest | None = None):
    try:
        result = ingest(store, request.only if request else None, prune=request.prune if request else False,
                        log=lambda *_: None)
    except SourceError as error:   # 원천 검증 실패, 잘못된 only/prune 조합
        searcher.refresh_failure()
        raise HTTPException(400, str(error)) from error
    except Exception:
        searcher.refresh_failure()
        raise
    searcher.reload()
    return result

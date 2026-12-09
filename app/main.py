"""FastAPI 서비스.

    output/.venv/bin/uvicorn app.main:app --port 8100

POST /rag/search  {"question": "...", "expand": true, "top_people": 40, "rerank": false}   (rerank를 빼면 RAG_RERANK 값)
POST /rag/ingest  {"only": ["V0009"]}   (본문을 생략하면 전부, 내용이 같은 사람은 건너뜀)
GET  /health
INTERNAL_API_TOKEN이 없으면 시작하지 않는다. /rag/* 및 /health?warm=true는 X-Internal-Token 헤더가 같아야 한다.
"""
import hmac
import os

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from .config import AS_OF, EMBED_MODEL, LLM_MODEL, RERANK, RERANK_MODEL, TOP_PEOPLE
from . import rerank
from .ingest import ingest
from .search import Searcher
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


@app.get("/health")
def health(warm: bool = False, x_internal_token: str = Header(default="")):
    if warm:
        check_token(x_internal_token)
        if rerank.available():
            rerank.model()
    # data: 마지막으로 끝난 적재의 버전, last_failure: 그 뒤에 실패한 적재 (없으면 null)
    return dict(status="ok", as_of=AS_OF, llm=LLM_MODEL, embedding=EMBED_MODEL, rerank_default=RERANK, rerank_available=rerank.available(),
                reranker=RERANK_MODEL, data=searcher.data_version, last_failure=searcher.failed_run, **store.counts())


@app.post("/rag/search", dependencies=[Depends(check_token)])
def search(request: SearchRequest):
    if request.rerank and not rerank.available():
        raise HTTPException(400, "reranker가 이 서버에 없다 (requirements-rerank.txt). rerank=false로 부르거나 이미지에 넣어 다시 배포")
    return searcher.search(request.question, expand=request.expand, top_people=request.top_people,
                           use_rerank=request.rerank)


@app.post("/rag/ingest", dependencies=[Depends(check_token)])
def reingest(request: IngestRequest | None = None):
    result = ingest(store, request.only if request else None, log=lambda *_: None)
    searcher.reload()
    return result

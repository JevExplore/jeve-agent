"""Reranker: 질문과 덩어리를 한 쌍으로 같이 읽고 점수를 매기는 cross-encoder (README 7장).

로컬 모델(bge-reranker-v2-m3, 다국어)이라 글이 밖으로 나가지 않는다. torch가 무거워서 처음 쓸 때만 불러온다.
이 맥(M4)에서 초당 약 30쌍이라, 프로젝트 표 덩어리는 질문과 겹치는 행 몇 개만 골라 짧게 준다.
"""
import os
import threading

from .config import RERANK_CHARS, RERANK_MODEL, RERANK_ROWS, ROOT
from .textindex import tokenize

_model, _lock = None, threading.Lock()


def available():
    """reranker 의존성(torch, sentence-transformers)이 깔려 있는지. 없으면 켤 수 없다."""
    try:
        import sentence_transformers  # noqa: F401
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def model():
    global _model
    with _lock:
        if _model is None:
            os.environ.setdefault("HF_HOME", str(ROOT / "output" / "hf"))
            import torch
            from sentence_transformers import CrossEncoder
            device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
            kwargs = {"torch_dtype": torch.float16} if device != "cpu" else {}
            _model = CrossEncoder(RERANK_MODEL, max_length=512, device=device, model_kwargs=kwargs)
    return _model


def passage(chunk, query_tokens, idf):
    """reranker에 줄 글. 표 덩어리면 머리말 + 표 머리 + 검색어와 가장 많이 겹치는 행 몇 개."""
    lines = chunk["text"].split("\n")
    rows = [line for line in lines if line.startswith("| V")]
    if not rows:
        return chunk["text"][:RERANK_CHARS]
    head = [line for line in lines[:3] if not line.startswith("| V")]

    def overlap(row):
        return sum(idf.get(t, 0.0) for t in set(tokenize(row)) & query_tokens)

    ranked = sorted(rows, key=lambda r: -overlap(r))[:RERANK_ROWS]
    ranked = [r for r in rows if r in ranked]   # 원래 순서대로
    return "\n".join(head + ranked)[:RERANK_CHARS]


def scores(question, passages):
    if not available():
        raise RuntimeError("reranker 의존성이 없다: pip install -r requirements-rerank.txt (또는 rerank=false)")
    if not passages:
        return []
    return [float(s) for s in model().predict([(question, p) for p in passages], batch_size=32)]

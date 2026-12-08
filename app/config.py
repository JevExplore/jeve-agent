"""설정. 숫자(K, N, RRF 상수)는 정답을 보기 전에 정해 두고 결과를 보고 바꾸지 않는다 (README 10장)."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                if value.strip():   # 빈 값은 건너뛰어 기본값을 쓴다 (.env.example을 그대로 복사해도 시작되게)
                    os.environ.setdefault(key.strip(), value.strip())


load_env()

DATA_DIR = Path(os.getenv("JEVE_DATA_DIR", ROOT.parent / "n_data")).resolve()
RAW_DIR = Path(os.getenv("RAG_RAW_DIR", DATA_DIR / "d_raw")).resolve()   # 유일한 입력 = d_raw(옆 키 오타 2% 판, 12-07부터 기준). n_raw, master, 사전, n_nor, 정답은 읽지 않는다
STORE_PATH = Path(os.getenv("RAG_STORE", ROOT / "output" / "rag.sqlite"))
AS_OF = os.getenv("RAG_AS_OF", "20261201")       # 프로필 구간(최근 5년 등) 나누는 기준일. 적재 때만 쓴다 (바꾸면 다시 임베딩)
TODAY = os.getenv("RAG_TODAY", "").replace("-", "").strip()   # LLM에 알려 줄 오늘. 비우면 요청마다 한국 시간 오늘, 평가에서 날짜를 고정할 때만 YYYYMMDD
if TODAY and not re.fullmatch(r"\d{8}", TODAY):
    raise RuntimeError("RAG_TODAY는 YYYYMMDD 또는 YYYY-MM-DD")

LLM_MODEL = os.getenv("OPENAI_MODEL", "gpt-6-sol")   # 12-04: luna에서 바꿈 (README 8장)
EMBED_MODEL = os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-large")
EMBED_DIM = int(os.getenv("OPENAI_EMBED_DIM", "1536"))   # pgvector HNSW는 2,000차원까지라 줄여 받는다

TOP_CHUNKS = int(os.getenv("RAG_TOP_CHUNKS", "120"))   # K: RRF로 합친 덩어리 상위 (v1.1, v1은 60)
TOP_PEOPLE = int(os.getenv("RAG_TOP_PEOPLE", "60"))   # N: 사람 단위로 모은 후보 (v1.1, v1은 40)
RRF_K = 60           # RRF 상수
MAX_CHUNK_CHARS = 5000   # 임베딩 입력 한도 때문에 이보다 긴 프로젝트 구간은 행 단위로 둘로 나눈다
CONTEXT_CHARS = 12000    # 후보 한 명에게 보여 줄 글 길이 상한
WORKERS = int(os.getenv("RAG_WORKERS", "16"))

# Reranker (README 7장). 정답을 보기 전에 정한 값
RERANK = os.getenv("RAG_RERANK", "0") == "1"   # 기본은 끔(처음 판: RRF 상위 K). 1이면 켜고 서비스 시작 때 모델을 미리 불러온다
RERANK_MODEL = os.getenv("RAG_RERANK_MODEL", "BAAI/bge-reranker-v2-m3")   # 로컬 실행, 글이 밖으로 나가지 않는다
RERANK_POOL = 2 * TOP_CHUNKS    # RRF 상위 몇 덩어리를 다시 줄 세울지 (K의 두 배, 로컬 참고용)
RERANK_ROWS = 4      # 프로젝트 표 덩어리는 질문과 겹치는 행 몇 개만 골라 reranker에 준다 (속도)
RERANK_CHARS = 1200  # reranker에 주는 글 길이 상한
QUERY_QUOTA = 5      # 관계 질문 확장: 검색어마다 자기 상위 덩어리 몇 개를 보장

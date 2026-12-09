"""덩어리 저장. 두 가지 중 하나를 쓴다 (메서드는 같다).

- Store (기본, 로컬): SQLite 파일 + numpy. 벡터 전체를 메모리에서 비교한다.
- PgStore (실제 환경, RAG_STORE_BACKEND=pgvector): PostgreSQL `rag` 스키마 + pgvector. 벡터 검색은 DB가 한다.
  접속은 libpq 환경 변수(PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD, PGSSLMODE).
  `vector` 확장은 관리자가 미리 켠다(인프라팀_비교배포_요청.md 3장). 테이블은 처음 뜰 때 만든다.

벡터 비교는 둘 다 내적이다(OpenAI 임베딩은 길이가 1이라 코사인과 같다). pgvector도 색인 없이 전체를 비교해서
두 저장소의 검색 결과가 같다. 덩어리가 수십만 개로 늘면 HNSW 색인을 더한다.
"""
import hashlib
import json
import os
import sqlite3
import threading
import time

import numpy as np

from .config import EMBED_DIM, STORE_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS document (person_id TEXT PRIMARY KEY, source TEXT, content_hash TEXT, ingested_at REAL);
CREATE TABLE IF NOT EXISTS chunk (
  chunk_id TEXT PRIMARY KEY, person_id TEXT NOT NULL, section TEXT, part TEXT, header TEXT, text TEXT,
  row_ids TEXT, period_from TEXT, period_to TEXT, embedding BLOB, embed_model TEXT);
CREATE INDEX IF NOT EXISTS idx_chunk_person ON chunk(person_id);
CREATE TABLE IF NOT EXISTS ingest_run (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, scope TEXT, source_hash TEXT, data_hash TEXT, as_of TEXT,
  embed_model TEXT, embed_dim INTEGER, chunk_version TEXT, people INTEGER, chunks INTEGER, updated INTEGER,
  skipped INTEGER, removed INTEGER, error TEXT, finished_at REAL);
"""

PG_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS rag.document (
  person_id    text PRIMARY KEY,
  source       text,
  content_hash text,
  ingested_at  timestamptz
);
CREATE TABLE IF NOT EXISTS rag.chunk (
  chunk_id    text PRIMARY KEY,
  person_id   text NOT NULL REFERENCES rag.document(person_id) ON DELETE CASCADE,
  section     text, part text, header text, text text,
  row_ids     text[],
  period_from text, period_to text,
  embedding   vector({EMBED_DIM}),
  embed_model text
);
CREATE INDEX IF NOT EXISTS chunk_person_idx ON rag.chunk (person_id);
CREATE TABLE IF NOT EXISTS rag.ingest_run (
  run_id        bigserial PRIMARY KEY,
  status        text NOT NULL,
  scope         text,
  source_hash   text,
  data_hash     text,
  as_of         text,
  embed_model   text,
  embed_dim     integer,
  chunk_version text,
  people        integer, chunks integer, updated integer, skipped integer, removed integer,
  error         text,
  finished_at   timestamptz NOT NULL DEFAULT now()
);
"""

CHUNK_COLUMNS = "chunk_id, person_id, section, part, header, text, row_ids, period_from, period_to"
# 적재 기록 칸. status: ok(적재 끝) / failed(원천 검증이나 임베딩, 저장 실패). scope: full(원천 전체) / partial(--only)
# source_hash: 이 적재가 읽은 원천 폴더 전체의 해시(시도한 원천). data_hash: 적재 뒤 저장소에 실제로 있는 내용의 식별자(검색·평가 기준)
RUN_COLUMNS = ("status", "scope", "source_hash", "data_hash", "as_of", "embed_model", "embed_dim", "chunk_version",
               "people", "chunks", "updated", "skipped", "removed", "error")
RUN_SELECT = ", ".join(RUN_COLUMNS) + ", finished_at"


def data_hash(hashes):
    """저장된 사람과 그 적재 키 전체의 해시. 같은 내용이 저장돼 있으면 어떤 경로로 적재했든 같다."""
    digest = hashlib.sha256()
    for person_id in sorted(hashes):
        digest.update(f"{person_id}:{hashes[person_id]}\n".encode())
    return digest.hexdigest()


def run_row(row):
    """적재 기록 한 줄(run_id가 맨 앞) → dict (시각은 문자열)."""
    row_id, *row = row
    data = dict(zip(RUN_COLUMNS + ("finished_at",), row), run_id=row_id)
    if data["finished_at"] is not None and not isinstance(data["finished_at"], (int, float)):
        data["finished_at"] = data["finished_at"].isoformat()
    elif data["finished_at"] is not None:
        data["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(data["finished_at"]))
    return data


def checked_updates(updates):
    """(person_id, source, content_hash, chunks, vectors, embed_model) 목록의 벡터를 모두 검증해 numpy로."""
    return [(pid, source, digest, chunks, validated_vectors(chunks, vectors), model)
            for pid, source, digest, chunks, vectors, model in updates]


def validated_vectors(chunks, vectors):
    matrix = np.asarray(vectors, dtype=np.float32)
    if matrix.shape != (len(chunks), EMBED_DIM) or not np.isfinite(matrix).all():
        raise ValueError("청크마다 유효한 임베딩 벡터가 하나씩 필요합니다.")
    return matrix


def open_store():
    """RAG_STORE_BACKEND=pgvector면 PostgreSQL, 아니면 SQLite(RAG_STORE 경로)."""
    if os.getenv("RAG_STORE_BACKEND", "sqlite") == "pgvector":
        return PgStore()
    return Store(STORE_PATH)


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)
        expected_bytes = EMBED_DIM * np.dtype(np.float32).itemsize
        incompatible = self.db.execute(
            "SELECT 1 FROM chunk WHERE embedding IS NULL OR length(embedding) != ? LIMIT 1",
            (expected_bytes,),
        ).fetchone()
        if incompatible:
            self.db.close()
            raise ValueError("기존 SQLite 임베딩 차원이 설정과 다릅니다. 새 SQLite 파일에 전체 적재하세요.")
        self.matrix = None

    def content_hash(self, person_id):
        row = self.db.execute("SELECT content_hash FROM document WHERE person_id = ?", (person_id,)).fetchone()
        return row[0] if row else None

    def person_hashes(self):
        """적재된 사람 → 적재 키."""
        return dict(self.db.execute("SELECT person_id, content_hash FROM document").fetchall())

    def replace_person(self, person_id, source, content_hash, chunks, vectors, embed_model):
        """그 사람의 덩어리를 모두 지우고 새로 넣는다 (사람 단위로 통째로)."""
        self.apply_ingest([(person_id, source, content_hash, chunks, vectors, embed_model)], [], None)

    def apply_ingest(self, updates, remove_ids, run):
        """바뀐 사람 덮어쓰기, 원천에서 사라진 사람 삭제, 적재 기록(run)을 한 트랜잭션으로 반영한다.
        중간에 실패하면 이전 적재가 그대로 남는다."""
        updates = checked_updates(updates)
        with self.db:
            for person_id, source, digest, chunks, vectors, embed_model in updates:
                self.db.execute("DELETE FROM chunk WHERE person_id = ?", (person_id,))
                self.db.executemany(
                    "INSERT INTO chunk VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    [(c["chunk_id"], person_id, c["section"], c["part"], c["header"], c["text"], json.dumps(c["row_ids"]),
                      c["period_from"], c["period_to"], np.asarray(v, dtype=np.float32).tobytes(), embed_model)
                     for c, v in zip(chunks, vectors)])
                self.db.execute("INSERT OR REPLACE INTO document VALUES (?,?,?,?)", (person_id, source, digest, time.time()))
            for person_id in remove_ids:
                self.db.execute("DELETE FROM chunk WHERE person_id = ?", (person_id,))
                self.db.execute("DELETE FROM document WHERE person_id = ?", (person_id,))
            if run:
                counts = self.counts()
                self._insert_run(dict(run, status="ok", error=None, data_hash=data_hash(self.person_hashes()),
                                      people=counts["people"], chunks=counts["chunks"]))

    def _insert_run(self, run):
        self.db.execute(f"INSERT INTO ingest_run ({', '.join(RUN_COLUMNS)}, finished_at) VALUES ({','.join('?' * len(RUN_COLUMNS))}, ?)",
                        [run.get(column) for column in RUN_COLUMNS] + [time.time()])

    def record_run(self, run):
        """실패한 적재를 남긴다 (데이터는 바꾸지 않음)."""
        with self.db:
            self._insert_run(run)

    def runs(self):
        """(마지막으로 끝난 적재, 그 뒤의 실패 기록 또는 None)."""
        ok = self.db.execute(f"SELECT run_id, {RUN_SELECT} FROM ingest_run WHERE status = 'ok' ORDER BY run_id DESC LIMIT 1").fetchone()
        failed = self.db.execute(
            f"SELECT run_id, {RUN_SELECT} FROM ingest_run WHERE status = 'failed' AND run_id > ? ORDER BY run_id DESC LIMIT 1",
            (ok[0] if ok else 0,)).fetchone()
        return (run_row(ok) if ok else None), (run_row(failed) if failed else None)

    def latest_run_id(self):
        """저장된 데이터를 마지막으로 바꾼 적재의 번호 (없으면 None). 검색이 읽은 세대가 그대로인지 확인하는 데 씀."""
        return self.db.execute("SELECT MAX(run_id) FROM ingest_run WHERE status = 'ok'").fetchone()[0]

    def load(self):
        """덩어리 목록 (chunk_id 순). 벡터는 이 저장소 안에 두고 nearest에서 쓴다."""
        rows = self.db.execute(f"SELECT {CHUNK_COLUMNS}, embedding FROM chunk ORDER BY chunk_id").fetchall()
        chunks = [dict(chunk_id=r[0], person_id=r[1], section=r[2], part=r[3], header=r[4], text=r[5],
                       row_ids=json.loads(r[6]), period_from=r[7], period_to=r[8]) for r in rows]
        self.matrix = np.vstack([np.frombuffer(r[9], dtype=np.float32) for r in rows]) if rows else np.zeros((0, EMBED_DIM), np.float32)
        return chunks

    def nearest(self, vector, limit):
        """벡터가 가까운 덩어리의 순번 (load가 돌려준 목록 기준), 가까운 순."""
        return [int(i) for i in np.argsort(-(self.matrix @ np.asarray(vector, dtype=np.float32)))[:limit]]

    def counts(self):
        return dict(people=self.db.execute("SELECT COUNT(*) FROM document").fetchone()[0],
                    chunks=self.db.execute("SELECT COUNT(*) FROM chunk").fetchone()[0])


def to_vector(values):
    return "[" + ",".join(f"{float(x):.9g}" for x in values) + "]"


class PgStore:
    def __init__(self):
        import psycopg   # 실제 환경에서만 필요 (requirements.txt)
        self.psycopg = psycopg
        self.lock = threading.Lock()
        self.db = None
        self.position = {}
        with self.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            if cur.fetchone() is None:
                raise RuntimeError("pgvector 확장이 없다. 관리자 계정으로 CREATE EXTENSION vector; 를 먼저 실행")
            cur.execute(PG_SCHEMA)

    def connect(self):
        if self.db is None or self.db.closed or self.db.broken:
            self.db = self.psycopg.connect("", autocommit=True, connect_timeout=10)   # PG* 환경 변수로 접속
        return self.db

    class _Cursor:
        def __init__(self, store):
            self.store = store

        def __enter__(self):
            self.store.lock.acquire()
            try:
                self.cur = self.store.connect().cursor()
            except Exception:
                self.store.lock.release()
                raise
            return self.cur

        def __exit__(self, *exc):
            try:
                self.cur.close()
            finally:
                self.store.lock.release()

    def cursor(self):
        return PgStore._Cursor(self)

    def content_hash(self, person_id):
        with self.cursor() as cur:
            cur.execute("SELECT content_hash FROM rag.document WHERE person_id = %s", (person_id,))
            row = cur.fetchone()
        return row[0] if row else None

    def person_hashes(self):
        with self.cursor() as cur:
            cur.execute("SELECT person_id, content_hash FROM rag.document")
            return dict(cur.fetchall())

    def replace_person(self, person_id, source, content_hash, chunks, vectors, embed_model):
        """사람 단위로 통째로 바꾼다 (한 트랜잭션)."""
        self.apply_ingest([(person_id, source, content_hash, chunks, vectors, embed_model)], [], None)

    def apply_ingest(self, updates, remove_ids, run):
        """바뀐 사람 덮어쓰기, 원천에서 사라진 사람 삭제, 적재 기록(run)을 한 트랜잭션으로 반영한다.
        중간에 실패하면 이전 적재가 그대로 남는다."""
        updates = checked_updates(updates)
        with self.lock:
            db = self.connect()
            with db.transaction(), db.cursor() as cur:
                for person_id, source, digest, chunks, vectors, embed_model in updates:
                    cur.execute("INSERT INTO rag.document VALUES (%s, %s, %s, now()) ON CONFLICT (person_id) DO UPDATE "
                                "SET source = EXCLUDED.source, content_hash = EXCLUDED.content_hash, ingested_at = now()",
                                (person_id, source, digest))
                    cur.execute("DELETE FROM rag.chunk WHERE person_id = %s", (person_id,))
                    cur.executemany(
                        "INSERT INTO rag.chunk VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s)",
                        [(c["chunk_id"], person_id, c["section"], c["part"], c["header"], c["text"], list(c["row_ids"]),
                          c["period_from"], c["period_to"], to_vector(v), embed_model)
                         for c, v in zip(chunks, vectors)])
                if remove_ids:   # chunk는 document 삭제에 따라 같이 지워짐 (ON DELETE CASCADE)
                    cur.execute("DELETE FROM rag.document WHERE person_id = ANY(%s)", (list(remove_ids),))
                if run:
                    cur.execute("SELECT (SELECT COUNT(*) FROM rag.document), (SELECT COUNT(*) FROM rag.chunk)")
                    people, chunk_count = cur.fetchone()
                    cur.execute("SELECT person_id, content_hash FROM rag.document")
                    self._insert_run(cur, dict(run, status="ok", error=None, data_hash=data_hash(dict(cur.fetchall())),
                                               people=people, chunks=chunk_count))

    @staticmethod
    def _insert_run(cur, run):
        cur.execute(f"INSERT INTO rag.ingest_run ({', '.join(RUN_COLUMNS)}) VALUES ({', '.join(['%s'] * len(RUN_COLUMNS))})",
                    [run.get(column) for column in RUN_COLUMNS])

    def record_run(self, run):
        """실패한 적재를 남긴다 (데이터는 바꾸지 않음)."""
        with self.lock:
            with self.connect().cursor() as cur:
                self._insert_run(cur, run)

    def runs(self):
        """(마지막으로 끝난 적재, 그 뒤의 실패 기록 또는 None)."""
        with self.cursor() as cur:
            cur.execute(f"SELECT run_id, {RUN_SELECT} FROM rag.ingest_run WHERE status = 'ok' ORDER BY run_id DESC LIMIT 1")
            ok = cur.fetchone()
            cur.execute(f"SELECT run_id, {RUN_SELECT} FROM rag.ingest_run WHERE status = 'failed' AND run_id > %s "
                        "ORDER BY run_id DESC LIMIT 1", (ok[0] if ok else 0,))
            failed = cur.fetchone()
        return (run_row(ok) if ok else None), (run_row(failed) if failed else None)

    def latest_run_id(self):
        """저장된 데이터를 마지막으로 바꾼 적재의 번호 (없으면 None). 검색이 읽은 세대가 그대로인지 확인하는 데 씀."""
        with self.cursor() as cur:
            cur.execute("SELECT MAX(run_id) FROM rag.ingest_run WHERE status = 'ok'")
            return cur.fetchone()[0]

    def load(self):
        with self.cursor() as cur:
            cur.execute(f"SELECT {CHUNK_COLUMNS} FROM rag.chunk ORDER BY chunk_id")
            rows = cur.fetchall()
        chunks = [dict(chunk_id=r[0], person_id=r[1], section=r[2], part=r[3], header=r[4], text=r[5],
                       row_ids=list(r[6] or []), period_from=r[7], period_to=r[8]) for r in rows]
        self.position = {c["chunk_id"]: i for i, c in enumerate(chunks)}
        return chunks

    def nearest(self, vector, limit):
        """pgvector 내적 거리(<#>)로 가까운 순. 결과는 load 목록의 순번으로 바꿔 준다."""
        with self.cursor() as cur:
            cur.execute("SELECT chunk_id FROM rag.chunk ORDER BY embedding <#> %s::vector LIMIT %s",
                        (to_vector(vector), limit))
            ids = [r[0] for r in cur.fetchall()]
        return [self.position[i] for i in ids if i in self.position]

    def counts(self):
        with self.cursor() as cur:
            cur.execute("SELECT (SELECT COUNT(*) FROM rag.document), (SELECT COUNT(*) FROM rag.chunk)")
            people, chunks = cur.fetchone()
        return dict(people=people, chunks=chunks)

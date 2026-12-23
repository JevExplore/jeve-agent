"""적재: 원천(d_raw)의 사람마다 덩어리 → 임베딩 → 저장 (README 5장).

    python -m app.ingest                 # 200명 전부 (내용이 같은 사람은 건너뜀)
    python -m app.ingest --only V0009    # 몇 명만
    python -m app.ingest --prune         # 원천에 없는 사람도 삭제 (기본은 남겨 두고 몇 명인지만 알림)
    python -m app.ingest --dry-run       # 임베딩과 저장 없이 바뀔 사람, 삭제될 사람 수와 덩어리 길이만
"""
import argparse
import hashlib
import json
import re
import statistics
import time

from .chunks import CHUNK_VERSION, content_hash, person_chunks
from .config import AS_OF, EMBED_DIM, EMBED_MODEL, RAW_DIR
from .openai_client import USAGE, embed
from .store import open_store


class SourceError(ValueError):
    """원천 파일이나 요청 옵션이 잘못됨 (서버 문제가 아니라 입력 문제)."""


PERSON_ID = re.compile(r"V[0-9]{4,}")
ROW_ID = re.compile(r"(V[0-9]{4,})-([0-9]{3,})")


def prepare_profile(path):
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:   # JSON이 아니거나 UTF-8이 아님
        raise SourceError(f"{path.name}: 읽을 수 없는 JSON입니다.") from error
    if not isinstance(profile, dict) or not PERSON_ID.fullmatch(path.stem) or profile.get("person_id") != path.stem:
        raise SourceError(f"{path.name}: 파일명과 person_id가 일치해야 합니다.")

    rows = profile.get("project")
    if not isinstance(rows, list):
        raise SourceError(f"{path.name}: project는 전체 프로젝트 이력 배열이어야 합니다.")
    seen = set()
    for row in rows:
        row_id = row.get("row_id") if isinstance(row, dict) else None
        match = ROW_ID.fullmatch(row_id) if isinstance(row_id, str) else None
        if not match or match[1] != path.stem or not match[2].strip("0"):
            raise SourceError(f"{path.name}: 프로젝트 행 ID가 인물과 일치해야 합니다.")
        if row_id in seen:
            raise SourceError(f"{path.name}: 프로젝트 행 ID가 중복되었습니다.")
        seen.add(row_id)

    chunks = person_chunks(profile)
    digest = content_hash({
        "profile": profile, "chunks": chunks, "as_of": AS_OF,
        "embed_model": EMBED_MODEL, "embed_dim": EMBED_DIM, "chunk_version": CHUNK_VERSION,
    })
    return chunks, digest


def source_hash(files):
    """원천 파일 이름과 내용 해시를 묶은 값. 같은 원천이면 몇 명을 적재했든 같다."""
    digest = hashlib.sha256()
    for path in files:
        digest.update(f"{path.name}:{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return digest.hexdigest()


def ingest(store, only=None, dry_run=False, prune=False, log=print):
    """원천 검증 → 바뀐 사람만 임베딩 → 한 번에 반영 → 적재 기록.
    임베딩까지 끝난 뒤에 저장소를 바꾸므로 중간에 실패해도 이전 적재가 그대로 남고, 실패는 기록만 한다.
    원천에 없는 사람은 prune=True일 때만 삭제한다 (원천 동기화가 일부만 되어도 삭제되지 않게). prune은 전체 적재에서만 쓴다."""
    # 이 기록은 실패 기록의 바탕이다. 성공(ok)은 저장소가 변경과 같은 트랜잭션 안에서만 적는다
    run = dict(status="failed", scope="partial" if only else "full", as_of=AS_OF, embed_model=EMBED_MODEL,
               embed_dim=EMBED_DIM, chunk_version=CHUNK_VERSION)
    try:
        if prune and only:
            raise SourceError("prune은 전체 적재에서만 쓸 수 있습니다.")
        files = sorted(RAW_DIR.glob("V*.json"))
        if not files:   # 빈 원천으로 전체 적재하면 적재된 사람이 전부 삭제됨
            raise SourceError("원천 프로필이 없습니다. 원천 동기화를 확인하세요.")
        run["source_hash"] = source_hash(files)
        available = {f.stem for f in files}
        if only:
            selected = set(only)
            if selected - available:
                raise SourceError("only에 원천에 없는 인물 ID가 있습니다.")
            files = [f for f in files if f.stem in selected]
        sizes, started = [], time.perf_counter()
        # 원천 오류는 임베딩과 저장을 시작하기 전에 발견한다.
        prepared = [(path, *prepare_profile(path)) for path in files]
        stored = store.person_hashes()
        changed = []
        for path, chunks, digest in prepared:
            sizes += [len(c["text"]) for c in chunks]
            if stored.get(path.stem) != digest:
                changed.append((path, chunks, digest))
        missing = sorted(set(stored) - available) if not only else []   # 저장돼 있는데 원천에 없는 사람
        removed = missing if prune else []
        if not dry_run:
            updates = []
            for path, chunks, digest in changed:
                updates.append((path.stem, path.name, digest, chunks, embed([c["text"] for c in chunks]), EMBED_MODEL))
            run.update(updated=len(changed), skipped=len(prepared) - len(changed), removed=len(removed))
            store.apply_ingest(updates, removed, run)
    except Exception as error:
        if not dry_run:
            run.update(error=f"{type(error).__name__}: {error}"[:500])
            try:
                store.record_run(run)
            except Exception:   # 기록하지 못해도 원래 오류를 먼저 알린다
                pass
        raise
    done, skipped = len(changed), len(prepared) - len(changed)
    log(f"사람 {done}명 적재, {skipped}명 그대로, {len(removed)}명 삭제, 원천에 없는 사람 {len(missing) - len(removed)}명 남김"
        f"{' (dry-run)' if dry_run else ''}, "
        f"덩어리 {len(sizes)}개 (글자 중앙 {statistics.median(sizes) if sizes else 0:.0f}, "
        f"최대 {max(sizes) if sizes else 0}), {time.perf_counter() - started:.1f}초, 임베딩 토큰 {USAGE['embed_tokens']}")
    return dict(people=done, skipped=skipped, removed=len(removed), missing=len(missing) - len(removed), chunks=len(sizes),
                source_hash=run["source_hash"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--prune", action="store_true", help="원천에 없는 사람을 저장소에서 삭제 (전체 적재만)")
    args = parser.parse_args()
    store = open_store()
    ingest(store, args.only, args.dry_run, args.prune)
    if not args.dry_run:
        print("저장소:", store.counts())


if __name__ == "__main__":
    main()

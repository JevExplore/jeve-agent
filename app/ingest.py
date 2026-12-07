"""적재: 원천(d_raw)의 사람마다 덩어리 → 임베딩 → 저장 (README 5장).

    python -m app.ingest                 # 200명 전부 (내용이 같은 사람은 건너뜀)
    python -m app.ingest --only V0009    # 몇 명만
    python -m app.ingest --dry-run       # 임베딩 없이 덩어리 수와 길이만
"""
import argparse
import json
import re
import statistics
import time

from .chunks import content_hash, person_chunks
from .config import AS_OF, EMBED_DIM, EMBED_MODEL, RAW_DIR
from .openai_client import USAGE, embed
from .store import open_store


PERSON_ID = re.compile(r"V[0-9]{4,}")
ROW_ID = re.compile(r"(V[0-9]{4,})-([0-9]{3,})")


def prepare_profile(path):
    profile = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict) or not PERSON_ID.fullmatch(path.stem) or profile.get("person_id") != path.stem:
        raise ValueError(f"{path.name}: 파일명과 person_id가 일치해야 합니다.")

    rows = profile.get("project")
    if not isinstance(rows, list):
        raise ValueError(f"{path.name}: project는 전체 프로젝트 이력 배열이어야 합니다.")
    seen = set()
    for row in rows:
        row_id = row.get("row_id") if isinstance(row, dict) else None
        match = ROW_ID.fullmatch(row_id) if isinstance(row_id, str) else None
        if not match or match[1] != path.stem or not match[2].strip("0"):
            raise ValueError(f"{path.name}: 프로젝트 행 ID가 인물과 일치해야 합니다.")
        if row_id in seen:
            raise ValueError(f"{path.name}: 프로젝트 행 ID가 중복되었습니다.")
        seen.add(row_id)

    chunks = person_chunks(profile)
    digest = content_hash({
        "profile": profile, "chunks": chunks, "as_of": AS_OF,
        "embed_model": EMBED_MODEL, "embed_dim": EMBED_DIM,
    })
    return chunks, digest


def ingest(store, only=None, dry_run=False, log=print):
    files = sorted(RAW_DIR.glob("V*.json"))
    if only:
        selected = set(only)
        files = [f for f in files if f.stem in selected]
    done = skipped = 0
    sizes, started = [], time.perf_counter()
    # 원천 오류는 임베딩과 저장을 시작하기 전에 발견한다.
    prepared = [(path, *prepare_profile(path)) for path in files]
    for path, chunks, digest in prepared:
        sizes += [len(c["text"]) for c in chunks]
        if dry_run:
            done += 1
            continue
        if store.content_hash(path.stem) == digest:
            skipped += 1
            continue
        vectors = embed([c["text"] for c in chunks])
        store.replace_person(path.stem, path.name, digest, chunks, vectors, EMBED_MODEL)
        done += 1
    log(f"사람 {done}명 적재, {skipped}명 그대로, 덩어리 {len(sizes)}개 (글자 중앙 {statistics.median(sizes) if sizes else 0:.0f}, "
        f"최대 {max(sizes) if sizes else 0}), {time.perf_counter() - started:.1f}초, 임베딩 토큰 {USAGE['embed_tokens']}")
    return dict(people=done, skipped=skipped, chunks=len(sizes))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    store = open_store()
    ingest(store, args.only, args.dry_run)
    if not args.dry_run:
        print("저장소:", store.counts())


if __name__ == "__main__":
    main()

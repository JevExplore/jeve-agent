"""적재: 원천(d_raw)의 사람마다 덩어리 → 임베딩 → 저장 (README 5장).

    python -m app.ingest                 # 200명 전부 (내용이 같은 사람은 건너뜀)
    python -m app.ingest --only V0009    # 몇 명만
    python -m app.ingest --dry-run       # 임베딩 없이 덩어리 수와 길이만
"""
import argparse
import json
import statistics
import time

from .chunks import content_hash, person_chunks
from .config import EMBED_MODEL, RAW_DIR
from .openai_client import USAGE, embed
from .store import open_store


def ingest(store, only=None, dry_run=False, log=print):
    files = sorted(RAW_DIR.glob("V*.json"))
    if only:
        files = [f for f in files if f.stem in set(only)]
    done = skipped = 0
    sizes, started = [], time.perf_counter()
    for path in files:
        profile = json.loads(path.read_text(encoding="utf-8"))
        chunks = person_chunks(profile)
        sizes += [len(c["text"]) for c in chunks]
        digest = content_hash(profile)
        if dry_run:
            done += 1
            continue
        if store.content_hash(profile["person_id"]) == digest:
            skipped += 1
            continue
        vectors = embed([c["text"] for c in chunks])
        store.replace_person(profile["person_id"], str(path.name), digest, chunks, vectors, EMBED_MODEL)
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

"""run.py 응답을 채점기(score.py) 예측 꼴로 바꾼다. 로컬에서 정답과 함께 쓴다.

    python3 to_predictions.py results/1207
    → results/1207/agent_predictions.jsonl, rag_predictions.jsonl

- 우리 방식: status ready면 people의 person_id, end(되묻기, 안내)나 오류면 빈 답("답 없음")으로 채점
- 현업 방식: people의 person_id와 evidence_rows, uncertain, count
"""
import json
import sys
from pathlib import Path


def agent(r):
    res = r["response"] if r["status"] == 200 else {}
    people = (res.get("people") or []) if res.get("status") == "ready" else []
    ids = [p["person_id"] for p in people]
    total = res.get("total") if res.get("status") == "ready" else None
    return dict(id=r["id"], person_ids=ids, evidence={}, uncertain_person_ids=[],
                count=total if total is not None else len(ids), end=res.get("status") == "end")


def rag(r):
    res = r["response"] if r["status"] == 200 else {}
    people = [p for p in res.get("people") or [] if p.get("person_id")]
    return dict(id=r["id"], person_ids=[p["person_id"] for p in people],
                evidence={p["person_id"]: p.get("evidence_rows", []) for p in people},
                uncertain_person_ids=[p["person_id"] for p in res.get("uncertain") or []],
                count=res.get("count") if res.get("count") is not None else len(people))


def main():
    folder = Path(sys.argv[1])
    for name, convert in (("agent", agent), ("rag", rag)):
        src = folder / f"{name}_responses.jsonl"
        if not src.exists():
            continue
        rows = [convert(json.loads(l)) for l in open(src, encoding="utf-8")]
        with open(folder / f"{name}_predictions.jsonl", "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(name, len(rows), "개, 답 없음", sum(not r["person_ids"] for r in rows))


if __name__ == "__main__":
    main()

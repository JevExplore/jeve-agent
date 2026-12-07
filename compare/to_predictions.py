"""run.py 응답을 채점기(score.py) 예측 꼴로 바꾼다. 로컬에서 정답과 함께 쓴다.

    python3 to_predictions.py results/1207 [results/1207_retry ...]
    → results/1207/agent_predictions.jsonl, rag_predictions.jsonl

- 우리 방식: status ready면 people의 person_id, end(되묻기, 안내)면 빈 답("답 없음")으로 채점
- 현업 방식: people의 person_id와 evidence_rows, uncertain, count
- 시간 초과, HTTP 오류, 형식이 다른 응답은 빈 답으로 바꾸지 않고 멈춘다 (정답이 빈 목록인 질문이 맞은 것으로 채점되지 않게).
  실패한 질문만 run.py --only로 다시 돌린 폴더를 뒤에 붙이면 같은 ID는 뒤 폴더 응답으로 바꾼다.
- 첫 폴더 meta.json의 질문 목록(ID와 문장)이 기준이다. 응답이 없는 질문, 문장이 다른 질문(다른 질문 파일로 돌린 응답)이 있어도 멈춘다
  (채점기는 예측이 없는 질문을 빈 답으로 채점하므로, 중간에 끊긴 실행이 조용히 0점이 되지 않게).
"""
import json
import sys
from pathlib import Path


def valid_people(people):
    return isinstance(people, list) and all(
        isinstance(p, dict) and isinstance(p.get("person_id"), str) and p["person_id"].strip() for p in people)


def valid(name, r):
    """HTTP 200이고 본문이 서비스 응답 꼴인지. run.py 시간 통계도 같은 검사를 쓴다."""
    res = r.get("response")
    if r.get("status") != 200 or not isinstance(res, dict):
        return False
    if name == "agent":
        return res.get("status") == "end" or (res.get("status") == "ready" and valid_people(res.get("people")))
    return valid_people(res.get("people")) and valid_people(res.get("uncertain") or [])


def agent(r):
    res = r["response"]
    people = (res.get("people") or []) if res.get("status") == "ready" else []
    ids = [p["person_id"] for p in people]
    total = res.get("total") if res.get("status") == "ready" else None
    return dict(id=r["id"], person_ids=ids, evidence={}, uncertain_person_ids=[],
                count=total if total is not None else len(ids), end=res.get("status") == "end")


def rag(r):
    res = r["response"]
    people = [p for p in res.get("people") or [] if p.get("person_id")]
    return dict(id=r["id"], person_ids=[p["person_id"] for p in people],
                evidence={p["person_id"]: p.get("evidence_rows", []) for p in people},
                uncertain_person_ids=[p["person_id"] for p in res.get("uncertain") or []],
                count=res.get("count") if res.get("count") is not None else len(people))


def main():
    folders = [Path(a) for a in sys.argv[1:]]
    folder = folders[0]
    meta_path = folder / "meta.json"
    expected = json.loads(meta_path.read_text(encoding="utf-8")).get("questions_by_id") if meta_path.exists() else None
    if not expected:
        sys.exit(f"{meta_path}에 질문 목록(questions_by_id)이 없다. 지금 run.py로 다시 돌린 폴더를 첫 번째로 준다")
    targets = json.loads(meta_path.read_text(encoding="utf-8"))["targets"]
    failed = {}
    for name, convert in (("agent", agent), ("rag", rag)):
        if name not in targets:
            continue
        responses = {}
        for f in folders:
            src = f / f"{name}_responses.jsonl"
            if src.exists():
                for line in open(src, encoding="utf-8"):
                    r = json.loads(line)
                    responses[r["id"]] = r
        bad = [i for i, question in expected.items()
               if i not in responses or responses[i].get("question") != question or not valid(name, responses[i])]
        if bad:
            failed[name] = bad
            continue
        rows = [convert(responses[i]) for i in expected]   # 질문 파일 순서, 질문 파일에 없는 응답은 버림
        with open(folder / f"{name}_predictions.jsonl", "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(name, len(rows), "개, 답 없음", sum(not r["person_ids"] for r in rows))
    if failed:
        for name, bad in failed.items():
            print(f"{name} 응답 실패 {len(bad)}개: {','.join(bad)}")
        sys.exit("실패한 질문을 run.py --targets <서비스> --only <ID> --out <새 폴더>로 다시 돌리고 그 폴더를 뒤에 붙여 실행")


if __name__ == "__main__":
    main()

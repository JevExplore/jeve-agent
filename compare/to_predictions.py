"""run.py 응답을 채점기(score.py) 예측 꼴로 바꾼다. 로컬에서 정답과 함께 쓴다.

    python3 to_predictions.py results/1207 [results/1207_retry ...]
    → results/1207/agent_predictions.jsonl, rag_predictions.jsonl

- 우리 방식: status ready면 people의 person_id (Text2Cypher 사람 표 응답 shape={type: table, kind: person}에서 people이 비었으면 rows의 person_id), end(되묻기, 안내)면 빈 답("답 없음")으로 채점
- 현업 방식: people의 person_id와 evidence_rows, uncertain, count
- RAG 응답의 data_version(저장된 내용 해시·모델·기준일)이 질문마다 다르거나, meta.json에 시작 때 기록한 버전과 다르면 실험 중 재적재로 보고 멈춘다. 시작 때 버전이 없는 예전 결과는 응답끼리만 비교 (meta.json의 questions_sha256, services에 실행 시작 때 두 서비스 상태가 남음)
- 시간 초과, HTTP 오류, 형식이 다른 응답은 빈 답으로 바꾸지 않고 멈춘다 (정답이 빈 목록인 질문이 맞은 것으로 채점되지 않게).
  실패한 질문만 같은 서비스 주소에서 다시 돌린 폴더를 뒤에 붙이면 문항마다 처음 확인한 유효 응답을 사용한다.
- 첫 폴더 meta.json의 질문 목록(ID와 문장)이 기준이다. 응답이 없는 질문, 문장이 다른 질문(다른 질문 파일로 돌린 응답)이 있어도 멈춘다
  모든 대상의 응답이 유효한 경우에만 예측 파일을 갱신한다.
"""
import json
import sys
from pathlib import Path


def valid_people(people):
    return isinstance(people, list) and all(
        isinstance(p, dict) and isinstance(p.get("person_id"), str) and p["person_id"].strip() for p in people)


def is_person_table(res):
    shape = res.get("shape")
    return isinstance(shape, dict) and shape.get("type") == "table" and shape.get("kind") == "person"


def valid(name, r):
    """HTTP 200이고 본문이 서비스 응답 꼴인지. run.py 시간 통계도 같은 검사를 쓴다."""
    res = r.get("response")
    if r.get("status") != 200 or not isinstance(res, dict):
        return False
    if name == "agent":
        if res.get("status") == "end":
            return True
        if res.get("status") != "ready" or not valid_people(res.get("people")):
            return False
        return (not is_person_table(res)) or valid_people(res.get("rows"))
    return valid_people(res.get("people")) and valid_people(res.get("uncertain") or [])


def agent(r):
    res = r["response"]
    if res.get("status") == "ready":
        people = res.get("people") or (res.get("rows") or [] if is_person_table(res) else [])
    else:
        people = []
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


VERSION_KEYS = ("data_hash", "as_of", "embed_model", "embed_dim", "chunk_version")


def version_identity(version):
    """적재 버전에서 같은 데이터인지 가르는 칸만 (적재 시각, 시도한 원천은 뺌). 버전이 없으면 None."""
    if not isinstance(version, dict) or not version.get("data_hash"):
        return None
    return json.dumps({key: version.get(key) for key in VERSION_KEYS}, sort_keys=True)


def data_versions(responses):
    """RAG 응답에 붙은 적재 버전의 종류. 한 실험에서 둘 이상이면 중간에 재적재된 것이다."""
    return {version_identity(r["response"].get("data_version")) for r in responses.values()}


def main():
    folders = [Path(a) for a in sys.argv[1:]]
    if not folders:
        sys.exit("사용법: to_predictions.py <원본 실행 폴더> [재시도 폴더 ...]")
    folder = folders[0]
    meta_path = folder / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    expected = meta.get("questions_by_id")
    if not expected:
        sys.exit(f"{meta_path}에 질문 목록(questions_by_id)이 없다. 지금 run.py로 다시 돌린 폴더를 첫 번째로 준다")
    targets = meta["targets"]
    retry_targets = {}
    for retry_folder in folders[1:]:
        retry_meta = retry_folder / "meta.json"
        if not retry_meta.is_file():
            sys.exit(f"{retry_meta}에서 재시도 대상 서비스 주소를 확인할 수 없습니다.")
        retry_targets[retry_folder] = json.loads(retry_meta.read_text(encoding="utf-8")).get("targets", {})

    failed, predictions = {}, {}
    for name, convert in (("agent", agent), ("rag", rag)):
        if name not in targets:
            continue
        responses = {}
        for f in folders:
            src = f / f"{name}_responses.jsonl"
            if not src.is_file():
                continue
            if f in retry_targets and retry_targets[f].get(name) != targets[name]:
                sys.exit(f"{f}: {name} 재시도 주소가 기준 실행과 다릅니다.")
            with src.open(encoding="utf-8") as response_file:
                for line in response_file:
                    record = json.loads(line)
                    question_id = record.get("id")
                    if question_id in expected and record.get("question") == expected[question_id] and valid(name, record):
                        responses.setdefault(question_id, record)
        bad = [question_id for question_id in expected if question_id not in responses]
        if bad:
            failed[name] = bad
            continue
        if name == "rag":
            versions = data_versions(responses)
            if len(versions) > 1:
                sys.exit("RAG 응답의 데이터 버전이 섞여 있다. 실험 중에 재적재되었으니 처음부터 다시 돌린다")
            # 실행 시작 때 /health로 남긴 버전이 있으면 응답이 그 버전인지도 본다 (첫 질문 전에 바뀐 경우)
            started = version_identity(((meta.get("services") or {}).get("rag") or {}).get("data"))
            if started is not None and versions != {started}:
                sys.exit("RAG 응답의 데이터 버전이 실행 시작 때 기록한 버전과 다르다. 처음부터 다시 돌린다")
        predictions[name] = [convert(responses[i]) for i in expected]

    if failed:
        for name, bad in failed.items():
            print(f"{name} 응답 실패 {len(bad)}개: {','.join(bad)}")
        sys.exit("실패한 질문을 run.py --targets <서비스> --only <ID> --out <새 폴더>로 다시 돌리고 그 폴더를 뒤에 붙여 실행")

    for name, rows in predictions.items():
        with (folder / f"{name}_predictions.jsonl").open("w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(name, len(rows), "개, 답 없음", sum(not r["person_ids"] for r in rows))


if __name__ == "__main__":
    main()

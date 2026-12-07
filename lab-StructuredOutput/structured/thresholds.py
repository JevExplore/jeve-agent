"""실행 결과를 확정 기준과 사전 등록 기준만 바꿔 다시 센다 (초기 구간 phase1, 행 단위).

    python -m structured.thresholds output/cal-jev output/cal-b output/cal-b:self

- 기술, 역할: 판정 흐름이 기준과 무관해(루프와 다중선택 모두 확률과 상관없이 진행) 다시 세도 정확하다.
- 고객사→프로젝트: 고객사가 기준 아래면 프로젝트를 묻지 않으므로, 실행에서 고객사 카드였던 행은 기준을 낮춰도 카드로 둔다(보수적).
- `이름:self`는 OpenAI가 스스로 적은 확신도로 다시 센다 (실행은 logprob으로 판정했어도 요청 기록에 두 값이 있다).
- 사전 등록: 조각(개수 '하나', B는 원문에 있는 표현)과 고객사 표기 중 기준 이상인 것. 같은 표기가 두 코드로 가면 등록하지 않는다(엔진 규칙).
  틀린 등록 = 그 행 정답에 없는 코드로 등록될 표기 수. 정답은 채점에만 쓴다.
"""
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from jev_loop import growth
from jev_loop.data import lookup_key

from .signals import runs_of

CODE = re.compile(r"^([CPSR]\d{4})")
CONFIRM = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.99, 0.999, 0.9999, 0.99999)
REGISTER = (0.9, 0.95, 0.98, 0.99, 0.999, 0.9999, 0.99999)


def self_scores(run_dir):
    """(row_id, 코드) → OpenAI가 스스로 적은 확신도."""
    items = {}
    for line in (run_dir / "requests.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        for question, score in (entry.get("question_scores") or {}).items():
            if question == "items":
                for sel in score.get("selections") or []:
                    match = CODE.match(sel["choice"])
                    if match:
                        items[(entry["row_id"], match[1])] = sel["self"]
            else:
                match = CODE.match(score.get("choice") or "")
                if match and score.get("self") is not None:
                    items[(entry["row_id"], match[1])] = score["self"]
    return items


def logprob_scores(run_dir):
    """(row_id, 코드) → 요청 기록의 로그 확률 원래 값. 행 결과의 prob는 반올림돼 있어 0.9999 위 기준에는 이 값을 쓴다."""
    items = {}
    for line in (run_dir / "requests.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        for question, score in (entry.get("question_scores") or {}).items():
            if question == "items":
                for sel in score.get("selections") or []:
                    match = CODE.match(sel["choice"])
                    if match and sel.get("logprob") is not None:
                        items[(entry["row_id"], match[1])] = sel["logprob"]
            else:
                match = CODE.match(score.get("choice") or "")
                if match and score.get("logprob") is not None:
                    items[(entry["row_id"], match[1])] = score["logprob"]
    return items


def scorer(scores):
    if scores is None:
        return lambda row_id, code, prob: prob
    return lambda row_id, code, prob: scores.get((row_id, code), prob)


def row_at(result, gold, t, score):
    """기준 t에서 (카드 여부, 갈래별 틀린 확정 수)."""
    pend, wrong = False, {"contract": 0, "tech": 0, "role": 0}
    rid = result["row_id"]
    for field in ("tech", "role"):
        b = result["branches"][field]
        items = [(c["id"], c.get("prob"), c.get("via")) for c in b["confirmed"]]
        for issue in b["issues"]:
            if issue["reason"] == "LOW_PROB" and issue.get("picked"):
                items.append((issue["picked"]["id"], issue["picked"]["prob"], "jev"))
            else:
                pend = True
        for step in (b.get("trace") or {}).get("steps") or []:   # B가 버린 조각: 기준을 올리면 카드가 된다
            if step.get("path") == "excluded" and step.get("prob") is not None and step["prob"] < t:
                pend = True
        for item_id, prob, via in items:
            if via != "dict" and prob is not None and score(rid, item_id, prob) < t:
                pend = True
            else:
                wrong[field] += item_id not in gold[field + "_ids"]
    cp = result["branches"]["client_project"]
    soft = lambda issue: issue.get("picked") and (issue["reason"] == "LOW_PROB" or issue.get("detail") == "LOW_PROB")
    if any(not soft(issue) or issue.get("field") == "client" for issue in cp["issues"]):
        return True, wrong
    probs = []
    for step in cp.get("steps") or []:
        if step.get("prob") is not None and step.get("choice"):
            match = CODE.match(step["choice"])
            probs.append(score(rid, match[1], step["prob"]) if match else step["prob"])
    probs += [score(rid, issue["picked"]["id"], issue["picked"]["prob"]) for issue in cp["issues"]]
    if any(p < t for p in probs):
        return True, wrong
    project = next((issue["picked"]["id"] for issue in cp["issues"] if issue.get("field") == "project"), cp.get("project_id"))
    if not cp.get("pre_hire"):
        wrong["contract"] += project != gold["project_id"]
    return pend, wrong


TERMINAL_CARD = {"목록에 없음", "판단 불가"}


def field_at(branch, t, rounded_loop=False):
    """기술, 역할 칸 하나를 기준 t로 다시 판정: (확정 ID 집합, 카드 여부). steps의 반올림하지 않은 확률을 쓴다.
    엔진(조각 J1, 루프 J2/J3)과 B, C(v4, v5 항목)의 규칙이 같아 한 함수로 센다. 흐름은 기준과 무관하다.
    rounded_loop: 엔진 루프는 소수 셋째 자리로 반올림한 확률로 확정한다(0.9995 이상은 1.0). 2026-11-28 전 A 실행을
    그대로 재현할 때만 켠다. 새 실행은 run.py가 반올림을 끄고 돌려 정확한 확률로 확정한다."""
    confirmed, low, card = set(), set(), False
    for step in (branch.get("trace") or {}).get("steps") or []:
        path = step.get("path")
        if path == "dict":
            confirmed.add(step["id"])
        elif path == "piece":
            if step.get("then") == "loop":
                continue
            choice, prob = step.get("choice"), step.get("prob")
            match = CODE.match(choice or "")
            if match:
                (confirmed if prob >= t else low).add(match[1])
            elif choice == "해당 없음":
                card |= prob < t
            else:   # 목록에 없음, 판단 불가, 답 없음, 빠진 조각
                card = True
        elif path in ("loop", "piece_loop"):
            card |= step.get("status") in ("round_limit", "invalid")
            for rnd in step.get("rounds") or []:
                choice, prob = rnd.get("choice"), rnd.get("prob")
                match = CODE.match(choice or "")
                if match:
                    (confirmed if (round(prob, 3) if rounded_loop else prob) >= t else low).add(match[1])
                elif choice == "더는 없음":
                    card |= prob < t
                else:
                    card = True
        elif path in ("multi", "excluded"):
            card = True    # 다중선택 호출 실패. excluded는 예전 B 판이라 이 함수로 세지 않는다
    return confirmed, card or bool(low - confirmed)


def outcome_at(result, gold, t, rounded_loop=False):
    """행 하나를 기준 t로: 갈래별 (카드 여부, 틀린 확정 수, 빠뜨린 항목 수). 카드는 갈래마다 하나다.
    - 틀린 확정: 카드 없는 갈래에서 정답에 없는 코드 (계약은 프로젝트, 고객사, 입사 전 여부)
    - 빠뜨린 항목: 카드 없는 기술, 역할 갈래에서 정답 ID가 빠진 수 - 바꿔치기(틀린 확정으로 이미 셈)
    - 고객사→프로젝트: 실행에서 고객사 카드였던 행은 기준을 낮춰도 카드로 둔다(보수적). 실행 기준보다 낮춰 세지 않는다."""
    out = {}
    for field in ("tech", "role"):
        confirmed, card = field_at(result["branches"][field], t, rounded_loop)
        expected = set(gold[field + "_ids"])
        if card:
            out[field] = (True, 0, 0)
            continue
        missing, extra = expected - confirmed, confirmed - expected
        out[field] = (False, len(extra), len(missing) - min(len(missing), len(extra)))
    cp, rid = result["branches"]["client_project"], result["row_id"]
    soft = lambda issue: issue.get("picked") and (issue["reason"] == "LOW_PROB" or issue.get("detail") == "LOW_PROB")
    card = any(not soft(issue) or issue.get("field") == "client" for issue in cp["issues"])
    if not card:
        probs = [step["prob"] for step in cp.get("steps") or [] if step.get("prob") is not None and step.get("choice")]
        probs += [issue["picked"]["prob"] for issue in cp["issues"]]
        card = any(p < t for p in probs)
    if card:
        out["contract"] = (True, 0, 0)
    else:
        project = next((issue["picked"]["id"] for issue in cp["issues"] if issue.get("field") == "project"),
                       cp.get("project_id"))
        actual = {"project_id": project, "client_id": cp.get("client_id"), "pre_hire": cp.get("pre_hire")}
        out["contract"] = (False, int(any(actual[k] != gold[k] for k in actual)), 0)
    return out


def tally(rows, gold, t, rounded_loop=False):
    """기준 t에서 한 실행의 합: 카드 수(갈래 단위), 카드 받은 행, 틀린 확정, 빠뜨린 항목."""
    cards = pending = wrong = missed = 0
    for result in rows:
        if "error" in result:
            cards, pending = cards + 3, pending + 1
            continue
        out = outcome_at(result, gold[result["row_id"]], t, rounded_loop)
        cards += sum(v[0] for v in out.values())
        pending += any(v[0] for v in out.values())
        wrong += sum(v[1] for v in out.values())
        missed += sum(v[2] for v in out.values())
    return {"cards": cards, "pending_rows": pending, "wrong": wrong, "missed": missed}


def registrations(rows, gold, r, score):
    """기준 r에서 등록될 표기 수와 그중 틀린 표기 수."""
    seen, wrong_keys = defaultdict(set), set()
    for result in rows:
        if "error" in result:
            continue
        rid, g = result["row_id"], gold[result["row_id"]]
        for field in ("tech", "role"):
            for step in (result["branches"][field].get("trace") or {}).get("steps") or []:
                if step.get("path") != "piece" or step.get("count") not in ("하나", None) or not step.get("choice"):
                    continue
                match = CODE.match(step["choice"])
                if not match or score(rid, match[1], step.get("prob") or 0) < r:
                    continue
                key = (field, lookup_key(step["text"]))
                seen[key].add(match[1])
                if match[1] not in g[field + "_ids"]:
                    wrong_keys.add(key)
        for step in result["branches"]["client_project"].get("steps") or []:
            if step.get("field") == "client" and step.get("path") == "jev" and step.get("choice"):
                match = CODE.match(step["choice"])
                if match and score(rid, match[1], step.get("prob") or 0) >= r:
                    key = ("client", lookup_key(step["text"]))
                    seen[key].add(match[1])
                    if match[1] != g["client_id"]:
                        wrong_keys.add(key)
    registered = {key for key, codes in seen.items() if len(codes) == 1}
    return len(registered), len(registered & wrong_keys)


def main(specs):
    gold = growth.read_gold()
    confirm = ["| 실행 | 확정 기준 | 카드 받은 행 | 틀린 확정 (계약 / 기술 / 역할) | 틀린 확정 합 |", "|---|---|---|---|---|"]
    register = ["| 실행 | 등록 기준 | 등록될 표기 | 그중 틀린 표기 |", "|---|---|---|---|"]
    for spec in specs:
        prefix, _, signal = spec.partition(":")
        dirs = runs_of(prefix)
        if not dirs:
            raise SystemExit(f"반복 실행을 찾지 못했습니다: {prefix}")
        runs = [[json.loads(l) for l in open(d / "phase1_rows.jsonl", encoding="utf-8")] for d in dirs]
        scores = [scorer(self_scores(d) if signal == "self" else None) for d in dirs]
        name = Path(prefix).name + (" (self)" if signal == "self" else "")
        n = statistics.mean(len(rows) for rows in runs)
        mean = statistics.mean
        for t in CONFIRM:
            pends, wrongs = [], []
            for rows, score in zip(runs, scores):
                p, w = 0, defaultdict(int)
                for result in rows:
                    if "error" in result:
                        p += 1
                        continue
                    pend, wr = row_at(result, gold[result["row_id"]], t, score)
                    p += pend
                    for key, value in wr.items():
                        w[key] += value
                pends.append(p)
                wrongs.append(w)
            confirm.append(f"| {name} | {t} | {mean(pends):.1f} ({mean(pends) / n * 100:.1f}%) | "
                           + " / ".join(f"{mean([w[k] for w in wrongs]):.1f}" for k in ("contract", "tech", "role"))
                           + f" | {mean([sum(w.values()) for w in wrongs]):.1f} |")
        for r in REGISTER:
            pairs = [registrations(rows, gold, r, score) for rows, score in zip(runs, scores)]
            register.append(f"| {name} | {r} | {mean(p[0] for p in pairs):.1f} | {mean(p[1] for p in pairs):.1f} |")
    print("## 확정 기준별 (회당 평균)\n\n" + "\n".join(confirm))
    print("\n## 사전 등록 기준별 (회당 평균)\n\n" + "\n".join(register))


if __name__ == "__main__":
    main(sys.argv[1:])

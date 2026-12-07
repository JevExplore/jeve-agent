"""표본 실행(--sample)의 확신도 신호와 언어를 비교한다: Jev 확률, OpenAI 스스로 적은 값(self), 로그 확률(logprob).

    python -m structured.signals output/s300-jev output/s300-openai-en output/s300-openai-ko > output/s300-report.md

각 인자는 반복 실행의 이름 앞부분이다 (예: output/s300-jev → s300-jev-r1, -r2, -r3).
항목 단위: 고객사, 프로젝트, 기술, 역할 질문에서 보기(코드)를 고른 것. 끝내는 보기(판단 불가 등)는 뺀다.
정답은 채점에만 쓴다.
"""
import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

from jev_loop import growth

from .report import repeat_stability, row_states

CODE = re.compile(r"([CPSR]\d{4})(?:\s|$)")
BINS = [(0.0, 0.5), (0.5, 0.7), (0.7, 0.8), (0.8, 0.85), (0.85, 0.9), (0.9, 0.95), (0.95, 0.99), (0.99, 1.01)]
THRESHOLDS = (0.7, 0.8, 0.85, 0.9, 0.95, 0.98, 0.99)


def runs_of(prefix):
    prefix = Path(prefix)
    return sorted(p for p in prefix.parent.glob(prefix.name + "-r*") if (p / "lab_summary.json").is_file())


def items(run_dir, gold):
    """(신호 → [(점수, 맞음)])."""
    out = {}
    summary = json.loads((run_dir / "lab_summary.json").read_text(encoding="utf-8"))
    provider = summary["provider"]
    for line in (run_dir / "requests.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["phase"] != "phase1":
            continue
        answer_gold = gold[entry["row_id"]]
        for question, answer in (entry.get("answers") or {}).items():
            if question == "count" or not answer:
                continue
            if answer.get("type") == "multi":      # B: 칸 하나에서 고른 항목들
                for sel in ((entry.get("question_scores") or {}).get(question) or {}).get("selections") or []:
                    match = CODE.match(sel["choice"])
                    if not match:
                        continue
                    code = match[1]
                    correct = code in (answer_gold["tech_ids"] if code[0] == "S" else answer_gold["role_ids"])
                    for name in ("self", "logprob"):
                        score = sel.get(name)
                        if isinstance(score, (int, float)) and 0 <= score <= 1:
                            out.setdefault(name, []).append((float(score), bool(correct)))
                continue
            scores = (entry.get("question_scores") or {}).get(question, {})
            label = scores.get("choice") or answer.get("choice")
            match = CODE.match(label) if isinstance(label, str) else None
            if not match:
                continue
            code = match[1]
            correct = {"C": code == answer_gold["client_id"], "P": code == answer_gold["project_id"],
                       "S": code in answer_gold["tech_ids"], "R": code in answer_gold["role_ids"]}[code[0]]
            if provider == "jev":
                signals = {"jev": (answer.get("probabilities") or {}).get(label)}
            else:
                signals = {"self": scores.get("self"), "logprob": scores.get("logprob")}
            for name, score in signals.items():
                if isinstance(score, (int, float)) and 0 <= score <= 1:
                    out.setdefault(name, []).append((float(score), bool(correct)))
    return summary, out


def multi_choices(directory, phase):
    """요청별 고른 답. 다중선택은 고른 코드 묶음(순서 무시)으로 본다."""
    choices, seen = {}, Counter()
    for line in (directory / "requests.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["phase"] != phase:
            continue
        for question, answer in (entry.get("answers") or {}).items():
            signature = (entry["row_id"], entry["request_sha256"], question)
            seen[signature] += 1
            if (answer or {}).get("type") == "multi":
                value = tuple(sorted(s["choice"] for s in answer.get("selections") or []))
            else:
                value = (answer or {}).get("choice")
            choices[(*signature, seen[signature])] = value
    return choices


def auroc(pairs):
    """맞은 항목 점수가 틀린 항목 점수보다 높을 확률 (동점은 절반)."""
    pos = [s for s, c in pairs if c]
    neg = [s for s, c in pairs if not c]
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def ece(pairs):
    total, err = len(pairs), 0.0
    for low, high in BINS:
        inside = [(s, c) for s, c in pairs if low <= s < high]
        if inside:
            err += len(inside) / total * abs(sum(s for s, _ in inside) / len(inside) - sum(c for _, c in inside) / len(inside))
    return err


def mean_sd(values, fmt="{:.1f}"):
    values = [v for v in values if v is not None]
    if not values:
        return "-"
    if len(values) == 1:
        return fmt.format(values[0])
    return (fmt + " ± " + fmt).format(statistics.mean(values), statistics.stdev(values))


def main(prefixes):
    gold = growth.read_gold()
    groups = []
    for prefix in prefixes:
        dirs = runs_of(prefix)
        if not dirs:
            raise SystemExit(f"반복 실행을 찾지 못했습니다: {prefix}")
        loaded = [items(d, gold) for d in dirs]
        groups.append((Path(prefix).name, dirs, loaded))
    lines = ["# 표본 300행: 확신도 신호와 언어 비교", "",
             "초기 구간(2022년까지 시작한 행)에서 유형을 덮고 고정 시드로 뽑은 300행. 사전은 팀 사전 0.3.1, 자동 확정 0.85, "
             "사전 등록 없음(초기 적재와 같은 조건). 회차별 3번 실행의 평균 ± 표준편차.", ""]

    # 1. 행 단위 결과
    lines += ["## 1. 행 단위 결과 (0.85, 판정에 쓴 신호는 실행 설정의 signal: Jev 확률, OpenAI는 self 또는 logprob)", "",
              "| 실행 | 자동 확정 행 | 자동 확정 중 행 전체 정답 | 대기 행 | 카드 | 틀린 확정 (계약, 기술, 역할) | 기술 재현율 | 역할 재현율 | 요청 수 | 요청 지연 p50, p95 (ms) | 입력 토큰 | 비용 (USD) |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, dirs, loaded in groups:
        phases = [s["phase1"] for s, _ in loaded]
        get = lambda key: [p.get(key) for p in phases]
        wrong = " / ".join(mean_sd(get(k), "{:.1f}") for k in ("wrong_contract", "wrong_tech", "wrong_role"))
        tech = [p["tech_correct_ids"] / p["tech_gold_ids"] * 100 for p in phases]
        role = [p["role_correct_ids"] / p["role_gold_ids"] * 100 for p in phases]
        lines.append(f"| {name} (n={len(dirs)}) | {mean_sd(get('auto_rows'))} | {mean_sd([p['auto_exact_precision'] * 100 for p in phases])}% | "
                     f"{mean_sd(get('pending_rows'))} | {mean_sd(get('cards'))} | {wrong} | {mean_sd(tech)}% | {mean_sd(role)}% | "
                     f"{mean_sd(get('logical_calls'))} | {mean_sd(get('latency_p50_ms'), '{:.0f}')}, {mean_sd(get('latency_p95_ms'), '{:.0f}')} | "
                     f"{mean_sd(get('input_tokens'), '{:.0f}')} | {mean_sd([p.get('cost_usd') for p in phases], '{:.3f}')} |")

    # 2. 신호별 가르는 힘과 보정
    lines += ["", "## 2. 확신도 신호: 정답과 오답을 얼마나 잘 가르나", "",
              "항목 = 고객사, 프로젝트, 기술, 역할에서 코드를 고른 것 (3회 합침). AUROC는 1에 가까울수록 맞은 것에 높은 점수를 준다(0.5는 못 가름). "
              "ECE는 점수와 실제 정답률의 평균 차이(0에 가까울수록 점수를 믿을 수 있음).", "",
              "| 실행 | 신호 | 항목 | 정답률 | 오답 | AUROC | ECE | 점수 0.99 이상 비율 |", "|---|---|---|---|---|---|---|---|"]
    pooled = {}
    for name, dirs, loaded in groups:
        signals = {}
        for _, out in loaded:
            for sig, pairs in out.items():
                signals.setdefault(sig, []).extend(pairs)
        for sig, pairs in signals.items():
            pooled[(name, sig)] = pairs
            wrong = sum(not c for _, c in pairs)
            au = auroc(pairs)
            lines.append(f"| {name} | {sig} | {len(pairs)} | {sum(c for _, c in pairs) / len(pairs) * 100:.1f}% | {wrong} | "
                         f"{'-' if au is None else f'{au:.3f}'} | {ece(pairs):.3f} | {sum(s >= 0.99 for s, _ in pairs) / len(pairs) * 100:.0f}% |")

    # 3. 구간별 실제 정답률
    lines += ["", "## 3. 점수 구간별 실제 정답률 (3회 합침, 항목 수 / 정답률)", "",
              "| 실행, 신호 | " + " | ".join(f"{lo:.2f}~{min(hi, 1):.2f}" for lo, hi in BINS) + " |",
              "|---|" + "---|" * len(BINS)]
    for (name, sig), pairs in pooled.items():
        cells = []
        for lo, hi in BINS:
            inside = [c for s, c in pairs if lo <= s < hi]
            cells.append(f"{len(inside)} / {sum(inside) / len(inside) * 100:.0f}%" if inside else "-")
        lines.append(f"| {name}, {sig} | " + " | ".join(cells) + " |")

    # 4. 기준별: 확정되는 비율과 그 안의 오답
    lines += ["", "## 4. 기준을 바꾸면 (항목 단위, 3회 합침): 기준 이상 비율 / 그 안의 오답 수", "",
              "| 실행, 신호 | " + " | ".join(f"{t}" for t in THRESHOLDS) + " |", "|---|" + "---|" * len(THRESHOLDS)]
    for (name, sig), pairs in pooled.items():
        cells = []
        for t in THRESHOLDS:
            above = [c for s, c in pairs if s >= t]
            cells.append(f"{len(above) / len(pairs) * 100:.0f}% / {sum(not c for c in above)}")
        lines.append(f"| {name}, {sig} | " + " | ".join(cells) + " |")

    # 5. 흔들림
    lines += ["", "## 5. 같은 입력을 3번 넣었을 때 흔들림", "",
              "| 실행 | 세 번 모두 같은 요청이 나온 질문 | 그중 답이 바뀐 질문 | 자동 확정, 대기 상태가 바뀐 행 |", "|---|---|---|---|"]
    for name, dirs, loaded in groups:
        runs = [dict(s, _lab_dir=d) for d, (s, _) in zip(dirs, loaded)]
        choice = repeat_stability(runs, "phase1", multi_choices)
        state = repeat_stability(runs, "phase1", row_states)
        fmt = lambda pair: "-" if pair is None else f"{pair[0]}" if pair is choice else f"{pair[1]} / {pair[0]}"
        lines.append(f"| {name} | {'-' if choice is None else choice[0]} | "
                     f"{'-' if choice is None else f'{choice[1]} ({choice[1] / max(choice[0], 1) * 100:.1f}%)'} | "
                     f"{'-' if state is None else f'{state[1]} / {state[0]}'} |")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])

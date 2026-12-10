"""Jev vs OpenAI Structured Outputs 비교 결과를 사진(PNG) 3장과 숫자 묶음(JSON)으로 만든다. API는 부르지 않는다.

    python -m structured.final_report --typo ../1205_오타   (오타 원문 d_raw 비교 사진 3장, 발표에 쓰는 판)
    python -m structured.final_report --typo --numbers     (보고서에 옮길 숫자를 JSON으로 출력)

읽는 실행 (output/ 아래):
- 본 비교 오타 원문 4,300행 × 3회: typo2-pp-r*(P, 12-08), typo-a-r*, typo-b-r*, typo2-c-r*, typo2-jev-r*
  (typo-jev, typo-c는 Jev와 C의 앞 3회. 보고서 4절 끝에서 나중 3회와 나란히 비교한다)
- 기준 보정 (깨끗한 원문 초기 구간 3,076행, 기준 0.5, 등록 끔): cal2-a, cal2-b, cal2-c. Jev는 full-jev의 초기 구간을 다시 센다
- 깨끗한 원문 본 비교(full2-*)와 예비 실험은 structured_output/_보관/output_runs로 옮겼다. --typo 없이 돌리려면 full2-*를 output/으로 되돌린다
카드와 오류는 갈래(계약, 기술, 역할) 단위로 thresholds.tally가 센다. 실행 기준에서는 실행 결과와 같다. 정답은 채점에만 쓴다.
"""
import html
import json
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from jev_loop import growth

from .report import repeat_stability, row_states
from .run import luna_cost
from .signals import runs_of
from .thresholds import outcome_at, registrations, scorer, tally

OUT = Path(__file__).resolve().parent.parent / "output"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SUM_KEYS = ("rows", "pending_rows", "cards", "auto_rows", "auto_correct_rows", "client_project_cards", "tech_cards",
            "role_cards", "contract_correct", "wrong_contract", "wrong_tech", "wrong_role", "tech_gold_ids",
            "tech_correct_ids", "role_gold_ids", "role_correct_ids", "logical_calls", "input_tokens", "output_tokens",
            "cached_input_tokens", "seconds")


def mean_sd(values, fmt="{:.1f}", suffix=""):
    """3회 평균만 보인다 (회차 사이 차이는 표 밑에 한 줄로 적는다)."""
    values = [v for v in values if v is not None]
    if not values:
        return "-"
    return fmt.format(statistics.mean(values)) + suffix


def load(prefix):
    dirs = runs_of(OUT / prefix)
    return dirs, [json.loads((d / "lab_summary.json").read_text(encoding="utf-8")) for d in dirs]


def combine(summary, phase):
    if phase != "total":
        return summary.get(phase) or {}
    total = {}
    for key in SUM_KEYS + ("cost_usd",):
        values = [(summary.get(p) or {}).get(key) for p in ("phase1", "phase2")]
        total[key] = None if any(v is None for v in values) else sum(values)
    return total


def latency(dirs, phase=None):
    p50, p95 = [], []
    for d in dirs:
        values = sorted(json.loads(l)["elapsed_ms"] for l in (d / "requests.jsonl").read_text(encoding="utf-8").splitlines()
                        if phase is None or json.loads(l)["phase"] == phase)
        if values:
            p50.append(values[len(values) // 2])
            p95.append(values[min(len(values) - 1, int(len(values) * 0.95))])
    return mean_sd(p50, "{:,.0f}") + " / " + mean_sd(p95, "{:,.0f}") + " ms"


def dictionary_added(dirs):
    initial, final = [], []
    for d in dirs:
        summary = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        initial.append(summary["initial_dictionary"]["added"])
        final.append(summary["final_dictionary_added"])
    return mean_sd(initial, "{:.0f}"), mean_sd([f - i for f, i in zip(final, initial)], "{:.0f}")


# ---------------------------------------------------------------- HTML
STYLE = """
body{margin:0;background:#fff;font-family:'Apple SD Gothic Neo','Pretendard','Noto Sans KR',sans-serif;color:#1f2328}
.page{padding:36px 44px;width:1512px}
h1{font-size:30px;margin:0 0 6px}
.sub{color:#57606a;font-size:17px;margin-bottom:22px;line-height:1.5}
table{border-collapse:collapse;width:100%;font-size:17px}
th{background:#f3f4f6;text-align:left;padding:10px 12px;border-bottom:2px solid #d0d7de;font-weight:700}
td{padding:10px 12px;border-bottom:1px solid #e5e7eb;vertical-align:top;line-height:1.45}
tr.pick td{background:#fff7d6;font-weight:700}
.sd{font-weight:400;color:#8a8f98;font-size:0.85em}
td.num,th.num{text-align:right;white-space:nowrap}
.note{margin-top:16px;color:#57606a;font-size:15.5px;line-height:1.6}
h2{font-size:22px;margin:34px 0 4px}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:14px;background:#eef2ff;color:#3730a3;margin-right:4px}
"""


def page(title, subtitle, body, notes=()):
    note = "".join(f"<div>{html.escape(n)}</div>" for n in notes)
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{STYLE}</style></head><body><div class='page'>"
            f"<h1>{html.escape(title)}</h1><div class='sub'>{html.escape(subtitle)}</div>{body}"
            f"{'<div class=note>' + note + '</div>' if notes else ''}</div></body></html>")


def section(title, subtitle, body, notes=()):
    note = "".join(f"<div>{html.escape(n)}</div>" for n in notes)
    return (f"<h2>{html.escape(title)}</h2><div class='sub'>{html.escape(subtitle)}</div>{body}"
            f"{'<div class=note>' + note + '</div>' if notes else ''}")


def spread_light(text):
    """± 뒤 편차는 굵게 하지 않고 흐리게 보인다."""
    head, sep, tail = text.partition(" ±")
    return head + (f" <span class='sd'>±{tail}</span>" if sep else "")


def table(headers, rows, numeric=(), picks=()):
    head = "".join(f"<th class='{'num' if i in numeric else ''}'>{html.escape(h)}</th>" for i, h in enumerate(headers))
    body = ""
    for index, row in enumerate(rows):
        cells = "".join(f"<td class='{'num' if i in numeric else ''}'>{spread_light(html.escape(str(c)))}</td>" for i, c in enumerate(row))
        body += f"<tr class='{'pick' if index in picks else ''}'>{cells}</tr>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def svg_frontier(series, jev_cards, width=1440, height=560):
    """회당 카드 수(가로) 대 카드 없이 들어간 오류(세로). series: [(이름, 색, [(x, y, 라벨, 고른 점인가)])]."""
    left, bottom, top, right = 80, 64, 20, 40
    xmax = max(x for _, _, pts in series for x, _, _, _ in pts) * 1.06
    ymax = max(y for _, _, pts in series for _, y, _, _ in pts) * 1.12 or 1
    sx = lambda x: left + x / xmax * (width - left - right)
    sy = lambda y: height - bottom - y / ymax * (height - top - bottom)
    out = [f"<svg width='{width}' height='{height}' xmlns='http://www.w3.org/2000/svg' font-family='Apple SD Gothic Neo' font-size='14'>"]
    step = 10 if ymax <= 60 else 20 if ymax <= 150 else 50
    for y in range(0, int(ymax) + 1, step):
        out.append(f"<line x1='{left}' x2='{width - right}' y1='{sy(y):.0f}' y2='{sy(y):.0f}' stroke='#eee'/>"
                   f"<text x='{left - 10}' y='{sy(y) + 5:.0f}' text-anchor='end' fill='#666'>{y}</text>")
    for x in range(0, int(xmax) + 1, 250):
        out.append(f"<text x='{sx(x):.0f}' y='{height - bottom + 22}' text-anchor='middle' fill='#666'>{x:,}</text>")
    out.append(f"<line x1='{sx(jev_cards):.0f}' x2='{sx(jev_cards):.0f}' y1='{top}' y2='{height - bottom}' stroke='#94a3b8' stroke-dasharray='6 6'/>"
               f"<text x='{sx(jev_cards) + 6:.0f}' y='{top + 14}' fill='#64748b'>Jev 0.85의 카드 수 ({jev_cards:,.0f}장)</text>")
    out.append(f"<text x='{width / 2:.0f}' y='{height - 14}' text-anchor='middle' fill='#333'>User2 카드 (회당, 초기 구간 3,076행)</text>")
    out.append(f"<text x='18' y='{height / 2:.0f}' transform='rotate(-90 18 {height / 2:.0f})' text-anchor='middle' fill='#333'>카드 없이 들어간 오류 (회당)</text>")
    for k, (name, color, pts) in enumerate(series):
        path = " ".join(f"{'M' if i == 0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for i, (x, y, _, _) in enumerate(pts))
        out.append(f"<path d='{path}' fill='none' stroke='{color}' stroke-width='3'/>")
        for x, y, label, picked in pts:
            r = 9 if picked else 5
            ring = f" stroke='#111' stroke-width='2.5'" if picked else ""
            # 점 라벨은 고른 기준 근처에서 겹치므로 그리지 않는다. 고른 기준은 아래 표에 있다.
            out.append(f"<circle cx='{sx(x):.1f}' cy='{sy(y):.1f}' r='{r}' fill='{color}'{ring}><title>{html.escape(label)}</title></circle>")
        out.append(f"<rect x='{width - right - 300}' y='{top + 40 + k * 26}' width='16' height='16' fill='{color}'/>"
                   f"<text x='{width - right - 276}' y='{top + 53 + k * 26}' fill='#333'>{html.escape(name)}</text>")
    out.append("</svg>")
    return "".join(out)


def render(target, name, content, height):
    """HTML은 임시 폴더에만 두고 사진(PNG)만 target에 남긴다."""
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / f"{name}.html"
        path.write_text(content, encoding="utf-8")
        subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", f"--window-size=1600,{height}",
                        f"--screenshot={target / (name + '.png')}", f"file://{path}"], capture_output=True)




JUDGES = (("Jev", "full-jev", None), ("A (Jev 구조 흉내)", "full2-a", "cal2-a"),
          ("B (LLM에 맞춘 구조)", "full2-b", "cal2-b"), ("C (B + 지시문 맞춤)", "full2-c", "cal2-c"))
COLORS = {"Jev": "#2563eb", "A": "#7c3aed", "B": "#f59e0b", "C": "#16a34a"}
FILES = {"phase1": "phase1_rows.jsonl", "phase2": "phase2_growth_rows.jsonl"}


def read_rows(d, phase):
    return [json.loads(line) for line in (d / FILES[phase]).read_text(encoding="utf-8").splitlines()]


def counts(rows, gold, t):
    """갈래 단위 카드와 오류. 실행 기준 t에서는 실행 결과 그대로다 (thresholds.outcome_at, 불일치 0으로 확인)."""
    c = {"rows": len(rows), "cards": 0, "pending": 0, "failed": 0, "wrong_contract": 0, "wrong_tech": 0, "wrong_role": 0,
         "missed_tech": 0, "missed_role": 0}
    for result in rows:
        if "error" in result:
            c["failed"] += 1
            c["cards"] += 3
            c["pending"] += 1
            continue
        out = outcome_at(result, gold[result["row_id"]], t)
        c["cards"] += sum(v[0] for v in out.values())
        c["pending"] += any(v[0] for v in out.values())
        for field in ("contract", "tech", "role"):
            c["wrong_" + field] += out[field][1]
            if field != "contract":
                c["missed_" + field] += out[field][2]
    c["wrong"] = c["wrong_contract"] + c["wrong_tech"] + c["wrong_role"]
    c["missed"] = c["missed_tech"] + c["missed_role"]
    c["errors"] = c["wrong"] + c["missed"]
    return c


def sd(values):
    return statistics.stdev(values) if len(values) > 1 else 0.0


def pm(value, spread, pattern="{:,.1f}"):
    """평균 ±표준편차. 표준편차가 없으면 평균만."""
    return fmt(value, pattern) if spread is None else f"{fmt(value, pattern)} ±{pattern.format(spread)}"


def mean_of(items, key):
    return statistics.mean(item[key] for item in items)


def judge_numbers(label, prefix, gold):
    dirs = runs_of(OUT / prefix)
    sums = [json.loads((d / "lab_summary.json").read_text(encoding="utf-8")) for d in dirs]
    settings = sums[0]["settings"]
    t = settings["threshold"]
    per_run = []
    for d, summary in zip(dirs, sums):
        run = {phase: counts(read_rows(d, phase), gold, t) for phase in FILES}
        run["total"] = {k: run["phase1"][k] + run["phase2"][k] for k in run["phase1"]}
        entries = [json.loads(line) for line in (d / "requests.jsonl").read_text(encoding="utf-8").splitlines()]
        run["request_errors"] = Counter(str(e["error"]) for e in entries if e.get("error"))
        for key in ("cost_usd", "input_tokens", "output_tokens", "logical_calls", "seconds"):
            values = []
            for p in ("phase1", "phase2"):
                value = (summary.get(p) or {}).get(key)
                if value is None and key != "seconds":
                    # 연결 실패 요청은 토큰 기록이 없어 실행 요약이 비어 있다. 성공한 요청만으로 다시 센다 (실패 요청은 과금되지 않음).
                    ok = [e for e in entries if e["phase"] == p and e.get("input_tokens") is not None]
                    value = (luna_cost(ok) if key == "cost_usd" and settings.get("signal") != "jev"
                             else sum(e.get(key) or 0 for e in ok) if key != "logical_calls" else None)
                values.append(value)
            run[key] = None if any(v is None for v in values) else sum(values)
        run["cost_phase"] = [(summary.get(p) or {}).get("cost_usd") for p in ("phase1", "phase2")]
        per_run.append(run)
    mean = {phase: {k: mean_of([r[phase] for r in per_run], k) for k in per_run[0][phase]} for phase in ("phase1", "phase2", "total")}
    for key in ("cost_usd", "input_tokens", "output_tokens", "logical_calls", "seconds"):
        values = [r[key] for r in per_run if r[key] is not None]
        mean[key] = statistics.mean(values) if values else None
    runs = [dict(s, _lab_dir=d) for d, s in zip(dirs, sums)]
    stable = repeat_stability(runs, "phase2", row_states)
    d_init, d_op = dictionary_added(dirs)
    return {
        # 행 단위: 1,000행당 비용(4,300행 합 / 4.3), 운영 구간 행 하나 처리 시간(한 건씩 넣으므로 운영 구간 시간 / 행 수)
        "cost_per_1k_rows": None if mean["cost_usd"] is None else mean["cost_usd"] / (mean["total"]["rows"] / 1000),
        "op_seconds_per_row": statistics.mean(s["phase2"]["seconds"] / s["phase2"]["rows"] for s in sums),
        "label": label, "prefix": prefix, "runs": len(dirs), "threshold": t, "register": settings.get("register"),
        "schema": settings.get("schema"), "b_prompt": settings.get("b_prompt"), "mean": mean,
        "spread": {k: statistics.stdev([r["total"][k] for r in per_run]) if len(per_run) > 1 else 0 for k in ("cards", "errors")},
        # 회차 사이 표준편차 (표에 평균 ±로 보인다)
        "sd": {"errors": sd([r["total"]["errors"] for r in per_run]), "phase1_errors": sd([r["phase1"]["errors"] for r in per_run]),
               "phase2_errors": sd([r["phase2"]["errors"] for r in per_run]), "cards": sd([r["total"]["cards"] for r in per_run]),
               "cost_per_1k_rows": None if any(r["cost_usd"] is None for r in per_run) else sd([r["cost_usd"] / (r["total"]["rows"] / 1000) for r in per_run]),
               "op_seconds_per_row": sd([s["phase2"]["seconds"] / s["phase2"]["rows"] for s in sums])},
        "per_run_cost": [r["cost_usd"] for r in per_run], "latency": latency(dirs),
        "per_run_cards": [r["total"]["cards"] for r in per_run],
        "request_errors": [dict(r["request_errors"]) for r in per_run],
        "requests": [r["logical_calls"] for r in per_run],
        "dictionary": {"initial": d_init, "operation": d_op},
        "stability_phase2": None if not stable else {"rows": stable[0], "changed": stable[1]},
    }


LLM_GRID = (0.5, 0.8, 0.9, 0.95, 0.99, 0.999, 0.9999, 0.99999, 0.999999, 0.9999999)
JEV_GRID = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95)


def calibration_numbers(gold, judges):
    """보정 곡선: Jev는 본 비교의 초기 구간 3회, A, B, C는 보정 실행(기준 0.5, 등록 끔) 1회를 기준만 바꿔 다시 센다."""
    curves = {}
    jev_runs = [read_rows(d, "phase1") for d in runs_of(OUT / "full-jev")]
    curves["Jev"] = [{"t": t, **{k: statistics.mean(counts(rows, gold, t)[k] for rows in jev_runs) for k in ("cards", "errors", "wrong", "missed")}}
                     for t in JEV_GRID]
    picks = {"Jev": 0.85}
    registers = {"Jev": []}
    for r in (0.9, 0.95):
        pairs = [registrations(rows, gold, r, scorer(None)) for rows in jev_runs]
        registers["Jev"].append({"r": r, "registered": statistics.mean(x[0] for x in pairs),
                                 "wrong": statistics.mean(x[1] for x in pairs)})
    for label, _, cal in judges[1:]:
        key = label[0]
        rows = read_rows(OUT / cal, "phase1")
        picked = next(j["threshold"] for j in judges_numbers if j["label"] == label)
        grid = sorted(set(LLM_GRID) | {picked})
        curves[key] = [{"t": t, **{k: counts(rows, gold, t)[k] for k in ("cards", "errors", "wrong", "missed")}} for t in grid]
        picks[key] = picked
        registers[key] = [{"r": r, **dict(zip(("registered", "wrong"), registrations(rows, gold, r, scorer(None))))}
                          for r in (0.999, 0.9999, 0.99999, 0.999999, 0.9999999)]
        summary = json.loads((OUT / cal / "lab_summary.json").read_text(encoding="utf-8"))
        curves[key + "_cost"] = summary["phase1"]["cost_usd"]
    return {"curves": curves, "picks": picks, "registers": registers}


judges_numbers = []
# 오타판: A, B는 12-04 오후 3회, Jev와 C는 12-04 저녁에 다시 돌린 3회(typo2-*)를 쓴다
TYPO_PREFIX = {"Jev": "typo2-jev", "A": "typo-a", "B": "typo-b", "C": "typo2-c"}
TYPO_JUDGES = tuple((label, TYPO_PREFIX[label[0] if label != "Jev" else "Jev"], cal) for label, _, cal in JUDGES)
TYPO = False
# P: 일반 프롬프팅(스키마, 확률 없이 모델이 확정/사람 확인을 고름). 기준을 고를 수 없어 보정 곡선에는 없고 본 비교(오타판)에만 있다
P_JUDGE = ("P (일반 프롬프팅)", "typo2-pp", None)
ORDER = "PABCJ"   # 표 순서: 일반 프롬프팅 → Structured Outputs A, B, C → Jev


def collect(gold):
    judges_numbers.clear()
    for label, prefix, _ in JUDGES + ((P_JUDGE,) if TYPO else ()):
        if runs_of(OUT / prefix):
            judges_numbers.append(judge_numbers(label, prefix, gold))
    ready = [j for j in JUDGES if runs_of(OUT / j[1])]
    return {"judges": judges_numbers, "calibration": calibration_numbers(gold, ready)}


def request_error_notes(judges):
    """판정기 요청 실패(카드로 감)를 한 줄로. 로그 확률을 보기 코드에 맞출 수 없던 요청과 연결 실패를 따로 센다."""
    notes = []
    parts = []
    for j in judges:
        missing = [e.get("missing_logprob", 0) for e in j["request_errors"]]
        if any(missing):
            share = sum(missing) / sum(j["requests"]) * 100
            parts.append(f"{j['label'][0]} {share:.1f}%")
    if parts:
        notes.append("로그 확률을 보기 코드 토큰에 맞출 수 없던 OpenAI 요청은 답 없이 카드로 보냈다(요청 중 " + ", ".join(parts) + ").")
    for j in judges:
        for i, errors in enumerate(j["request_errors"], 1):
            if errors.get("connection"):
                others = [c for k, c in enumerate(j["per_run_cards"], 1) if k != i]
                notes.append(f"{j['label'][0]} {i}회차에서 연결 실패 요청 {errors['connection']}건이 카드로 갔다(그 회차 카드 {j['per_run_cards'][i - 1]:,.0f}장, "
                             f"나머지 회차 평균 {statistics.mean(others):,.0f}장). 오류 수에는 거의 영향이 없다.")
    return notes


def fmt(value, pattern="{:,.1f}"):
    return "-" if value is None else pattern.format(value)


def main(arguments):
    global JUDGES, TYPO
    if arguments and arguments[0] == "--typo":
        arguments, JUDGES, TYPO = arguments[1:], TYPO_JUDGES, True
    gold = growth.read_gold()
    numbers = collect(gold)
    if arguments and arguments[0] == "--numbers":
        print(json.dumps(numbers, ensure_ascii=False, indent=1))
        return
    target = Path(arguments[0]).resolve() if arguments else OUT / "final_report"
    target.mkdir(parents=True, exist_ok=True)
    judges, cal = numbers["judges"], numbers["calibration"]
    pages = []

    # ① 비교 방법
    who = [
        *([("P", "B와 같음. 스키마 없이 지시문으로 JSON만 요청하고 보기 이름으로 답함", "흐름에 꼭 필요한 말만 쓴 짧은 지시 (맞춤 규칙 없음)",
            "없음. 모델이 고른 것마다 '확정' 또는 '사람 확인'을 직접 적음")] if TYPO else []),
        ("A", "Jev와 같은 질문 구조", "Jev 지시문을 같은 뜻의 한국어로 옮김", "보기 번호 토큰의 로그 확률"),
        ("B", "칸 하나를 한 번에 묻고, 원문 표현마다 보기 번호 하나", "Jev 조각 질문의 규칙을 그대로 옮김", "항목마다 보기 번호 토큰의 로그 확률"),
        ("C", "B와 같음", "B + LLM에 맞춘 규칙 (B 초기 구간 오류를 보고 씀)", "B와 같음"),
        ("Jev", "칸을 조각으로 잘라 조각마다 묻고, 구분이 깔끔하지 않은 칸은 한 표현씩 루프로 묻는다", "v2.2(기술, 역할), cp4(고객사, 프로젝트), 영어", "보기마다 Jev가 계산한 확률"),
    ]
    same = [
        ("데이터와 엔진", ("d_raw 4,300행(n_data 원문에 인접 키 오타를 칸마다 2% 넣음, 344칸)" if TYPO else "n_data 4,300행") + ", 마스터, 시작 사전 0.3.1, jev_loop 엔진(49aeeb5). 판정기만 바꾼다"),
        ("적재 순서", "2022년까지 시작한 3,076행은 사람별 과거순(초기 적재), 2023년부터 1,224행은 프로젝트 끝난 순서로 한 건씩(운영)"),
        ("판정 규칙", "보기 확률이 기준 이상이면 자동 확정, 아래면 카드. '해당 없음'은 기준 이상이면 버리고 아래면 카드. '목록에 없음', '판단 불가'는 카드"),
        ("User2 흉내", "카드마다 정답으로 답한다. 같은 표기에 같은 답이 두 번이면 사전에 넣고, 엇갈리면 막는다. 등록 금지 표기 목록은 같다"),
        ("확정 기준", "숫자를 같게 두지 않고, 초기 구간에서 카드 수가 Jev(0.85)와 같아지는 기준을 판정기마다 골랐다"
                    + (". P는 기준이 없다. 모델이 '확정'이라 적은 것만 자동 확정하고 사전 자동 등록은 껐다" if TYPO else "")),
        ("등록 기준", "초기 구간에서 틀린 등록이 0인 가장 낮은 값. Jev에 같은 규칙을 쓰면 0.95가 나온다"
                    + (". 오타판은 깨끗한 원문에서 고른 기준을 그대로 썼다" if TYPO else "")),
        *([("오타 표기", "판정기가 등록 기준 이상으로 고른 오타 표기는 그대로 사전에 들어간다. User2와 자주 나온 표기 정리는 오타 표기를 승인만 하고 사전에 넣지 않는다")] if TYPO else []),
        ("평가", "카드 없이 들어간 오류 = 틀린 확정 + 빠뜨린 항목(갈래 단위). 운영 구간은 기준과 지시문을 고를 때 보지 않았다"),
    ]
    body = (section("판정기 다섯" if TYPO else "판정기 넷", "OpenAI는 gpt-6-luna, 한국어. A, B, C는 Structured Outputs(응답을 JSON 스키마로 강제, 보기 번호만 고름)"
                    + (", P는 일반 프롬프팅" if TYPO else ""),
                    table(["판정기", "질문 구조", "지시문", "판정에 쓰는 숫자"], who))
            + section("같게 둔 것", "판정기 말고는 모두 같다", table(["항목", "내용"], same)))
    pages.append(("01_비교방법", page("① 비교를 어떻게 했나", ("일반 프롬프팅, OpenAI Structured Outputs, Jev를 같은 정규화 파이프라인에서 비교 (오타 원문 d_raw)" if TYPO
                                                       else "Jev와 OpenAI Structured Outputs를 같은 정규화 파이프라인에서 비교"), body), 1080 if TYPO else 960))

    # ② 기준 고르기
    curves, picks = cal["curves"], cal["picks"]
    jev_cards = next(p["cards"] for p in curves["Jev"] if p["t"] == 0.85)
    series = []
    for key, name in (("Jev", "Jev (확률)"), ("A", "A (로그 확률)"), ("B", "B (로그 확률)"), ("C", "C (로그 확률)")):
        if key not in curves:
            continue
        pts = [(p["cards"], p["errors"], f"{p['t']}", p["t"] == picks[key]) for p in curves[key]]   # 모든 점을 뺌 없이 그린다
        series.append((name, COLORS[key], pts))
    rows = []
    for key in ("Jev", "A", "B", "C"):
        if key not in curves:
            continue
        p = next(p for p in curves[key] if p["t"] == picks[key])
        reg = next((j["register"] for j in judges if j["label"].startswith(key)), None)
        rows.append([key, f"{picks[key]}", fmt(p["cards"], "{:,.0f}"), fmt(p["errors"]), f"{fmt(p['wrong'])} + {fmt(p['missed'])}", f"{reg}"])
    notes = ["Jev 곡선은 본 비교 초기 구간 3회 평균, A, B, C는 보정 실행 1회(기준 0.5, 자동 등록 끔)를 기준만 바꿔 다시 센 값이다. 판정 흐름이 기준과 무관해 다시 센 값이 실행 결과와 같다(Jev, 지난 A 실행에서 불일치 0).",
             "점은 빼지 않고 모두 그렸다. A, B, C는 같은 기준 목록(0.5, 0.8, 0.9, 0.95, 0.99, 0.999, ..., 0.9999999)에 본 비교 기준만 더했고, Jev는 0.5~0.95를 쟀다. 각 선의 왼쪽 끝이 기준 0.5다.", "LLM 로그 확률은 1.0 근처에 몰려 있어 같은 사람 일을 하려면 0.996~0.999999 같은 기준이 필요하다."]
    body = section("사람 일(카드)과 오류의 교환", "점 하나가 확정 기준 하나, 테두리가 굵은 점이 고른 기준(아래 표). 왼쪽 아래로 갈수록 좋다", svg_frontier(series, jev_cards), notes)
    body += section("고른 기준 (초기 구간)", "", table(["판정기", "확정 기준", "카드 (회당)", "오류", "틀린 확정 + 빠뜨린 항목", "등록 기준"], rows, numeric=(2, 3)))
    pages.append(("02_기준고르기", page("② 확정 기준 고르기", "같은 숫자가 아니라 같은 사람 일(카드 수)이 되는 기준끼리 비교했다", body), 1260))

    # ③ 본 비교
    rows, rows2 = [], []
    for j in sorted(judges, key=lambda j: ORDER.index(j["label"][0])):
        m = j["mean"]
        reg = "끔" if j["register"] == "off" else j["register"]
        thr = "모델이 고름" if j["label"].startswith("P") else j["threshold"]
        d = j["sd"]
        rows.append([j["label"], f"{thr} / {reg}", pm(m["total"]["errors"], d["errors"]),
                     f"{fmt(m['total']['wrong'])} + {fmt(m['total']['missed'])}", pm(m["phase1"]["errors"], d["phase1_errors"]), pm(m["phase2"]["errors"], d["phase2_errors"]),
                     pm(m["total"]["cards"], d["cards"], "{:,.0f}"), pm(j["cost_per_1k_rows"], d["cost_per_1k_rows"], "{:.2f}"),
                     pm(j["op_seconds_per_row"], d["op_seconds_per_row"], "{:.2f}")])
        rows[-1][7] = "$" + rows[-1][7]
        rows[-1][8] = rows[-1][8].replace(" ±", "초 ±") if " ±" in rows[-1][8] else rows[-1][8] + "초"
        st = j["stability_phase2"]
        rows2.append([j["label"], fmt(m["logical_calls"], "{:,.0f}"), fmt((m["input_tokens"] or 0) / 1e6, "{:.1f}M"),
                      fmt((m["output_tokens"] or 0) / 1e6, "{:.2f}M"), j["latency"], j["dictionary"]["initial"], j["dictionary"]["operation"],
                      "-" if not st else f"{st['changed']:,} / {st['rows']:,} ({st['changed'] / st['rows'] * 100:.1f}%)"])
    body = section("정확도와 사람 일 (4,300행 × 3회 평균)", "오류 = 카드 없이 들어간 것. 운영 구간(2023년부터 1,224행)은 기준과 지시문을 고를 때 보지 않은 데이터",
                   table(["판정기", "확정 / 등록 기준", "오류 합", "틀린 확정 + 빠뜨린 항목", "초기 구간", "운영 구간", "카드", "비용 (1,000행당)", "행 하나 처리 시간"],
                         rows, numeric=(2, 4, 5, 6, 7, 8), picks=(len(rows) - 1,)),
                   ["틀린 확정: 정답에 없는 코드로 확정. 빠뜨린 항목: 카드 없는 갈래에서 정답 기술, 역할 ID가 빠진 것(다른 코드로 바꿔 고른 것은 틀린 확정으로만 셈).",
                    "3회 평균, ± 뒤는 회차 사이 표준편차다."])
    body += section("비용, 속도, 사전, 일관성 (4,300행 × 3회)",
                    "비용: Jev 입력 100만 토큰당 $0.042(출력 무료), gpt-6-luna 입력 $0.10, 캐시 입력 $0.01, 출력 $0.50 (2026-11-26 확인)",
                    table(["판정기", "요청 수", "입력 토큰", "출력 토큰", "(참고) 요청 하나 지연 p50 / p95", "초기 사전에 더한 표기", "운영 중 더한 표기", "운영 구간 상태가 바뀐 행 (3회)"],
                          rows2, numeric=(1, 2, 3)),
                    ["비용은 4,300행을 한 번 넣은 비용을 1,000행당으로 나눈 값, 행 하나 처리 시간은 운영 구간(한 건씩 넣음) 처리 시간을 행 수로 나눈 값이다. 행 하나는 고객사와 프로젝트, 기술, 역할 세 갈래를 모두 판정한 것이다. 서버, DB, 네트워크 부하는 넣지 않았다.",
                     *request_error_notes(judges),
                     "OpenAI 비용(1,000행당)은 캐시 적중에 따라 회차마다 다르다(" + ", ".join(
                         f"{j['label'][0]} ${min(j['per_run_cost']) / 4.3:.2f}~${max(j['per_run_cost']) / 4.3:.2f}" for j in judges
                         if j["label"] != "Jev" and None not in j["per_run_cost"]) + "). 표는 3회 평균이다."])
    pages.append(("03_본비교", page("③ 본 비교: 일반 프롬프팅 P, Structured Outputs A, B, C, Jev" if TYPO else "③ 본 비교: Jev와 OpenAI A, B, C", "같은 적재 시뮬레이션에서 판정기만 바꿨다" + (" (오타 원문 d_raw, 기준은 깨끗한 원문에서 고른 값 그대로)" if TYPO else ""), body), 1130 if TYPO else 1000))

    for name, content, height in pages:
        render(target, name, content, height)
    print("\n".join(str(target / (name + ".png")) for name, _, _ in pages))


if __name__ == "__main__":
    main(sys.argv[1:])

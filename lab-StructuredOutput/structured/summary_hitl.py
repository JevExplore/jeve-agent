"""사람 확인 비율 그림 (Jev, 오타 원문). API를 부르지 않음.

python structured/summary_hitl.py <output 폴더> <그림 저장 폴더>
output 폴더 안의 typo2-jev-r1~r3 실행 결과를 읽어 Jev에 넣은 순서대로 비율을 계산함.
"""
import json, subprocess, sys, tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
RUNS = Path(sys.argv[1])
OUT = Path(sys.argv[2])
LOAD = 3076  # 적재 구간 행 수 (2022년까지 시작 + 기간 길이만 적힌 행)


def needs_review(row):
    return any(b.get("is_review_needed") for b in row["branches"].values() if isinstance(b, dict))


runs = []
for r in (1, 2, 3):
    d = RUNS / f"typo2-jev-r{r}"
    rows = [json.loads(l) for f in ("phase1_rows.jsonl", "phase2_growth_rows.jsonl") for l in open(d / f, encoding="utf-8")]
    runs.append([needs_review(x) for x in rows])
TOTAL = len(runs[0])


def rate(a, b):
    return sum(sum(r[a:b]) for r in runs) / len(runs) / (b - a) * 100


# 적재 구간 4묶음, 운영 구간 2묶음 (경계를 걸치는 묶음 없음)
edges = [round(LOAD * i / 4) for i in range(5)] + [LOAD + round((TOTAL - LOAD) * i / 2) for i in (1, 2)]
pts = [((a + b) / 2, rate(a, b)) for a, b in zip(edges, edges[1:])]
la, op = rate(0, LOAD), rate(LOAD, TOTAL)

W, H = 800, 450
L, R, T, B = 60, 30, 80, 85
pw, ph, ymax = W - L - R, H - T - B, 35
X = lambda n: L + n / TOTAL * pw
Y = lambda v: T + ph - v / ymax * ph
s = [
    f'<rect x="{X(0)}" y="{T}" width="{X(LOAD) - X(0)}" height="{ph}" fill="#f6f7f9"/>',
    f'<rect x="{X(LOAD)}" y="{T}" width="{X(TOTAL) - X(LOAD)}" height="{ph}" fill="#eef4fc"/>',
]
for t in range(0, 31, 10):
    s.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t)}" y2="{Y(t)}" stroke="#e3e6ea"/>'
             f'<text x="{L - 10}" y="{Y(t) + 4}" text-anchor="end" class="ax">{t}%</text>')
s.append(f'<line x1="{X(LOAD)}" x2="{X(LOAD)}" y1="{T}" y2="{T + ph}" stroke="#8a929b" stroke-dasharray="4 4"/>')
for cx, name, v in ((LOAD / 2, f"적재 구간 (과거 이력 {LOAD:,}행)", la),
                    ((LOAD + TOTAL) / 2, f"운영 구간 (2023~ {TOTAL - LOAD:,}행)", op)):
    s.append(f'<text x="{X(cx)}" y="{T + 20}" text-anchor="middle" class="seg">{name}</text>'
             f'<text x="{X(cx)}" y="{T + 38}" text-anchor="middle" class="segv">평균 {v:.1f}%</text>')
s.append(f'<line x1="{X(0)}" x2="{X(LOAD)}" y1="{Y(la)}" y2="{Y(la)}" stroke="#59636e" stroke-width="1.2" stroke-dasharray="6 4"/>')
s.append(f'<line x1="{X(LOAD)}" x2="{X(TOTAL)}" y1="{Y(op)}" y2="{Y(op)}" stroke="#59636e" stroke-width="1.2" stroke-dasharray="6 4"/>')
s.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(10)}" y2="{Y(10)}" stroke="#c4c9d0" stroke-dasharray="2 3"/>'
         f'<text x="{W - R - 4}" y="{Y(10) - 6}" text-anchor="end" class="n">목표 10%</text>')
s.append('<polyline points="' + " ".join(f"{X(n)},{Y(v)}" for n, v in pts) + '" fill="none" stroke="#257de0" stroke-width="2.5"/>')
for n, v in pts:
    s.append(f'<circle cx="{X(n)}" cy="{Y(v)}" r="5.5" fill="#257de0" stroke="#fff" stroke-width="2"/>'
             f'<text x="{X(n)}" y="{Y(v) - 13}" text-anchor="middle" class="val">{v:.1f}%</text>')
for n in (0, 1000, 2000, LOAD, TOTAL):
    s.append(f'<text x="{X(n)}" y="{T + ph + 20}" text-anchor="middle" class="ax">{n:,}</text>')
s.append(f'<text x="{L + pw / 2}" y="{T + ph + 46}" text-anchor="middle" class="n">'
         f'Jev에 넣은 순서 (누적 행 수), 적재 구간은 {edges[1]}행씩, 운영 구간은 {edges[5] - edges[4]}행씩 묶음</text>')

css = (".t{font-size:19px;font-weight:700;fill:#1f2328}.s{font-size:13px;fill:#59636e}.ax{font-size:12.5px;fill:#59636e}"
       ".val{font-size:14px;font-weight:700;fill:#1f2328}.n{font-size:12px;fill:#8a929b}.seg{font-size:13px;fill:#59636e}"
       ".segv{font-size:15px;font-weight:700;fill:#1f2328}")
html = (f'<html><head><meta charset="utf-8"><style>body{{margin:0;background:#fff;font-family:"Apple SD Gothic Neo",sans-serif}}{css}</style></head><body>'
        f'<svg width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg">'
        '<text x="20" y="30" class="t">넣을수록 사람 확인으로 가는 행이 줄어듦 (Jev, 오타 원문)</text>'
        '<text x="20" y="52" class="s">카드가 1장 이상 붙은 행 ÷ 묶음 행 수, 3회 평균. 점선은 구간 평균</text>'
        + "".join(s) + "</svg></body></html>")
with tempfile.TemporaryDirectory() as t:
    p = Path(t) / "c.html"
    p.write_text(html, encoding="utf-8")
    subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    f"--window-size={W},{H}", f"--screenshot={OUT / '03_HITL비율.png'}", f"file://{p}"], capture_output=True)
print([round(v, 1) for _, v in pts], f"적재 평균 {la:.1f}%", f"운영 평균 {op:.1f}%")

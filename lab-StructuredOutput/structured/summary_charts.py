import subprocess, tempfile, sys
from pathlib import Path
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT = Path(sys.argv[1])
BLUE, ORANGE, GRAY, T1, T2, GRID = "#257de0", "#f47230", "#c4c9d0", "#191919", "#666666", "#e6e8eb"
FONT = "font-family:'Apple SD Gothic Neo','Pretendard',sans-serif"

def render(name, svg, w, h):
    html = f"<html><body style='margin:0;background:#fff'>{svg}</body></html>"
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "c.html"; p.write_text(html, encoding="utf-8")
        subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                        f"--window-size={w},{h}", f"--screenshot={OUT / name}", f"file://{p}"], capture_output=True)

# 1. 성능: 세 칸 작은 그림 (축 따로)
judges = ["P", "A", "B", "C", "Jev"]   # 일반 프롬프팅 → Structured Outputs A, B, C → Jev
panels = [("잘못 들어간 오류", "회당, 낮을수록 좋음", [81.3, 93.3, 8.7, 1.3, 1.0], lambda v: f"{v:.1f}건"),
          ("행당 처리 시간", "운영 구간, 낮을수록 좋음", [1.21, 2.12, 1.21, 1.22, 0.33], lambda v: f"{v:.2f}초"),
          ("1,000행당 비용", "낮을수록 좋음", [0.25, 0.69, 0.31, 0.30, 0.29], lambda v: f"${v:.2f}")]
W, H = 1200, 380
pw, x0, top, bh, gap = 400, 50, 92, 34, 16
s = [f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">"]
s.append(f"<text x='24' y='36' font-size='22' font-weight='700' fill='{T1}'>일반 프롬프팅(P)은 Jev의 80배 틀린다. 다듬은 C가 Jev만큼 정확하고, Jev는 3.7배 빠르다</text>")
for i, (title, sub, vals, fmt) in enumerate(panels):
    ox = 24 + i * pw
    s.append(f"<text x='{ox}' y='70' font-size='16' font-weight='600' fill='{T1}'>{title}</text>")
    s.append(f"<text x='{ox}' y='88' font-size='13' fill='{T2}' dy='2'>{sub}</text>")
    vmax, span = max(vals), pw - x0 - 90
    for j, (jn, v) in enumerate(zip(judges, vals)):
        y = top + 12 + j * (bh + gap)
        wbar = max(3, v / vmax * span)
        s.append(f"<text x='{ox}' y='{y+bh/2+5}' font-size='15' font-weight='{700 if jn=='Jev' else 400}' fill='{T1}'>{jn}</text>")
        s.append(f"<rect x='{ox+x0}' y='{y}' width='{wbar}' height='{bh}' rx='4' fill='{BLUE if jn=='Jev' else GRAY}'/>")
        s.append(f"<text x='{ox+x0+wbar+8}' y='{y+bh/2+5}' font-size='15' font-weight='{700 if jn=='Jev' else 400}' fill='{T1}'>{fmt(v)}</text>")
    s.append(f"<line x1='{ox+x0}' y1='{top+4}' x2='{ox+x0}' y2='{top+12+len(judges)*(bh+gap)-gap+6}' stroke='{T2}' stroke-width='1'/>")
s.append(f"<text x='24' y='{H-12}' font-size='12' fill='{T2}'>오타 원문 4,300행, 판정기마다 3회 평균. P: 일반 프롬프팅(모델이 확정/사람 확인을 고름), A: Jev 구조 그대로, B: LLM용 구조, C: B + LLM용 지시문.</text>")
s.append("</svg>")
render("01_성능.png", "".join(s), W, H)

# 2. 흔들림: 회차별 카드 수 점
runs = {"Jev": [1021, 1020, 1012, 1014, 1016, 1006], "C": [997, 984, 1048, 1112, 1064, 1192]}
color = {"Jev": BLUE, "C": ORANGE}
W, H = 1200, 300
lo, hi, L, R = 950, 1220, 110, 1120
X = lambda v: L + (v - lo) / (hi - lo) * (R - L)
s = [f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">"]
s.append(f"<text x='24' y='36' font-size='22' font-weight='700' fill='{T1}'>같은 입력 6번: Jev 카드 수는 15장 안, C는 208장 흔들린다</text>")
s.append(f"<text x='24' y='60' font-size='13' fill='{T2}'>회차마다 사람이 볼 카드 수 (오타 원문 4,300행). 점 하나가 실행 한 번.</text>")
for v in range(950, 1221, 50):
    s.append(f"<line x1='{X(v)}' y1='86' x2='{X(v)}' y2='226' stroke='{GRID}'/>")
    s.append(f"<text x='{X(v)}' y='248' font-size='13' fill='{T2}' text-anchor='middle'>{v:,}</text>")
for k, (jn, ys) in enumerate([("Jev", 120), ("C", 190)]):
    vals = runs[jn]
    s.append(f"<text x='24' y='{ys+5}' font-size='16' font-weight='700' fill='{T1}'>{jn}</text>")
    s.append(f"<line x1='{X(min(vals))}' y1='{ys}' x2='{X(max(vals))}' y2='{ys}' stroke='{color[jn]}' stroke-width='2' opacity='0.45'/>")
    for v in vals:
        s.append(f"<circle cx='{X(v)}' cy='{ys}' r='8' fill='{color[jn]}' stroke='#fff' stroke-width='2' opacity='0.9'/>")
    s.append(f"<text x='{X(max(vals))+16}' y='{ys+5}' font-size='14' fill='{T1}'>{min(vals):,}~{max(vals):,} (폭 {max(vals)-min(vals)})</text>")
s.append(f"<text x='24' y='{H-14}' font-size='12' fill='{T2}'>C는 OpenAI가 확률을 빼먹고 돌려준 응답(회당 0~111건)이 카드로 가면서 날마다 흔들린다. Jev는 같은 설정이면 거의 같다.</text>")
s.append("</svg>")
render("02_흔들림.png", "".join(s), W, H)

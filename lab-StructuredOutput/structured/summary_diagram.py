import subprocess, tempfile, sys
from pathlib import Path
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT = Path(sys.argv[1])
T1, T2 = "#191919", "#555b63"
BLUE, BLUE_BG, ORANGE, ORANGE_BG, GRAY_BG, GRAY_LN = "#257de0", "#eaf3fd", "#e0611f", "#fef1ea", "#f4f5f7", "#c4c9d0"
FONT = "font-family:'Apple SD Gothic Neo','Pretendard',sans-serif"
W, H = 1200, 700
s = [f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">",
     "<defs><marker id='a' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
     f"<path d='M0,0 L10,5 L0,10 z' fill='{T2}'/></marker></defs>"]

def box(x, y, w, h, fill, stroke, lines, title=None, tcolor=T1):
    s.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='10' fill='{fill}' stroke='{stroke}' stroke-width='1.5'/>")
    yy = y + 30
    if title:
        s.append(f"<text x='{x+18}' y='{yy}' font-size='17' font-weight='700' fill='{tcolor}'>{title}</text>")
        yy += 30
    for ln in lines:
        bold = ln.startswith("**")
        ln = ln.strip("*")
        s.append(f"<text x='{x+18}' y='{yy}' font-size='14.5' font-weight='{600 if bold else 400}' fill='{T1 if bold else T2}'>{ln}</text>")
        yy += 23

def arrow(x1, y1, x2, y2):
    s.append(f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' stroke='{T2}' stroke-width='1.6' marker-end='url(#a)'/>")

s.append(f"<text x='24' y='38' font-size='22' font-weight='700' fill='{T1}'>파이프라인은 같고, 판정기에 묻는 방식만 다르다</text>")
# 공통 위
box(24, 64, 1152, 92, GRAY_BG, GRAY_LN,
    ["원문 한 행 → 고객사 → 프로젝트 → 기술 칸, 역할 칸 순서로 정규화. 고객사, 프로젝트는 둘 다 '보기 중 하나 고르기' 질문 한 번씩.",
     "칸 원문이나 조각이 사전과 완전히 같으면 판정기를 부르지 않고 바로 확정."], "공통: 사전 먼저, 모르는 것만 판정기에 묻는다")
arrow(320, 156, 320, 194); arrow(880, 156, 880, 194)
# Jev
box(24, 196, 560, 252, BLUE_BG, BLUE,
    ["**묻는 단위: 조각 하나씩",
     "  \"Java, Spring\" → 'Java' 한 번, 'Spring' 한 번 (J1)",
     "  구분이 엉킨 칸은 앞에서부터 한 표현씩 반복 (J2, J3)",
     "**질문: 영어 지시문 v2.2/cp4 + 보기 목록",
     "**답: Jev Choice가 보기 하나와 확률을 바로 돌려준다",
     "  확률은 모델이 글자로 적는 값이 아니라 Jev가 보기마다 매긴 값",
     "**행당 요청 2.7번, 요청 1번 약 0.17초"], "Jev  (jev-1.14.0)", BLUE)
# C
box(616, 196, 560, 252, ORANGE_BG, ORANGE,
    ["**묻는 단위: 칸 전체를 한 번에",
     "  \"Java, Spring\" → 요청 1번에 항목 배열로",
     "  items: [{text:'Java', choice:'012'}, {text:'Spring', ...}]",
     "**질문: 한국어 지시문 + LLM 맞춤 규칙(v5) + strict JSON 스키마",
     "**답: 보기 코드만 받는다 (확신도 칸 없음)",
     "  확률 = 보기 코드 토큰의 로그 확률 (logprob)",
     "  OpenAI가 로그 확률을 빼먹으면 확률 없음 → 카드로",
     "**행당 요청 1.9번, 요청 1번 약 1.0초"], "C  (gpt-6-luna, Structured Outputs)", ORANGE)
arrow(304, 448, 304, 488); arrow(896, 448, 896, 488)
# 공통 아래
box(24, 490, 1152, 160, GRAY_BG, GRAY_LN,
    ["확률 ≥ 확정 기준 → 자동 확정", "확률 < 기준, 목록에 없음, 판단 불가 → 사람이 보는 카드 (User2)",
     "확률 ≥ 등록 기준 → 그 표현을 사전에 등록해서 다음 행부터는 묻지 않음",
     "기준: Jev 0.85 / 0.95, C 0.999999 / 0.9999999 (카드 수가 같아지게 맞춤)"], "공통: 같은 규칙으로 확정, 카드, 사전 등록")
s.append(f"<text x='24' y='{H-22}' font-size='12.5' fill='{T2}'>A는 Jev 질문 구조 그대로 OpenAI만 끼운 판, B는 C에서 맞춤 규칙을 뺀 판이라 그림에서 뺐다.</text>")
s.append("</svg>")
html = f"<html><body style='margin:0;background:#fff'>{''.join(s)}</body></html>"
with tempfile.TemporaryDirectory() as t:
    p = Path(t) / "d.html"; p.write_text(html, encoding="utf-8")
    subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    f"--window-size={W},{H}", f"--screenshot={OUT / '00_구조.png'}", f"file://{p}"], capture_output=True)

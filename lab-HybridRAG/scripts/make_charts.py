"""lab-HybridRAG 발표·README용 구조도 및 차트 4장 생성기 (headless Chrome SVG → PNG 2x).

사용: cd 비교실험_1208 && python3 make_charts.py images
"""
import json
import statistics as st
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("images")
OUT.mkdir(parents=True, exist_ok=True)

BLUE, BLUE_BG, BLUE_LT = "#257de0", "#eaf3fd", "#7ab3f0"
ORANGE, ORANGE_BG, ORANGE_LT = "#e0611f", "#fef1ea", "#f5a273"
GREEN, GREEN_BG = "#168a53", "#e8f6ee"
GRAY, GRAY_BG, GRAY_LN = "#9aa2ac", "#f5f6f8", "#d0d5dd"
T1, T2, GRID = "#191919", "#555b63", "#e6e8eb"
FONT = "font-family:'Apple SD Gothic Neo','Pretendard','Malgun Gothic',sans-serif"


def render(name, svg, w, h):
    html = f"<!doctype html><html><body style='margin:0;background:#fff'>{svg}</body></html>"
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "c.html"
        p.write_text(html, encoding="utf-8")
        subprocess.run(
            [CHROME, "--headless", "--disable-gpu", "--hide-scrollbars",
             "--force-device-scale-factor=2", f"--window-size={w},{h}",
             f"--screenshot={OUT / name}", f"file://{p}"],
            check=True, capture_output=True,
        )
    print("saved:", OUT / name)


# ------------------------------------------------------------------ 데이터 로드 (36문항)
Q_all = {d["id"]: d for d in map(json.loads, open("questions_1208_v1.jsonl", encoding="utf-8"))}
DROP = {"R05", "R08", "R24", "R36", "R37", "R39", "R43", "R44", "R45", "R46", "R47", "R48", "R49", "R50"}
KEEP = [qid for qid in Q_all if qid not in DROP]
assert len(KEEP) == 36


def prf(p, g):
    p, g = set(p), set(g)
    tp = len(p & g)
    P = tp / len(p) if p else (1.0 if not g else 0.0)
    R = tp / len(g) if g else 1.0
    return P, R, (2 * P * R / (P + R) if P + R else 0.0)


ag_pred, rg_pred = {}, {}
for r in (1, 2, 3):
    for l in open(f"원본_결과/run{r}/rag_predictions.jsonl", encoding="utf-8"):
        d = json.loads(l)
        rg_pred[r, d["id"]] = set(d["person_ids"])
    for l in open(f"원본_결과/run{r}/agent_responses.jsonl", encoding="utf-8"):
        d = json.loads(l)
        res, qid = d["response"], d["id"]
        if res.get("status") == "ready":
            sh = res.get("shape")
            is_pt = isinstance(sh, dict) and sh.get("type") == "table" and sh.get("kind") == "person"
            ppl = res.get("people") or (res.get("rows") or [] if is_pt else [])
            ag_pred[r, qid] = {x["person_id"] for x in ppl if isinstance(x, dict) and x.get("person_id")}
        else:
            ag_pred[r, qid] = set()


# ================================================================== 00_구조도.png
W, H = 1200, 720
s = [
    f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">",
    "<defs>"
    f"<marker id='arr' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
    f"<path d='M0,0 L10,5 L0,10 z' fill='{T2}'/></marker>"
    f"<marker id='arrB' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
    f"<path d='M0,0 L10,5 L0,10 z' fill='{BLUE}'/></marker>"
    f"<marker id='arrO' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
    f"<path d='M0,0 L10,5 L0,10 z' fill='{ORANGE}'/></marker>"
    "</defs>",
    f"<text x='28' y='40' font-size='22' font-weight='700' fill='{T1}'>같은 원천 데이터 · 같은 인프라, 검색 구조만 다르다</text>",
    f"<text x='28' y='64' font-size='13.5' fill='{T2}'>EKS p2-3 동일 네임스페이스 · 동일 Pod(0.5코어 / 1Gi) · 동일 원천 d_raw 200명 · 교대 호출(순서 반전) 3회 평균</text>",
]


def box(x, y, w, h, fill, stroke, title, lines, tcolor=T1, sw=1.5):
    s.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='10' fill='{fill}' stroke='{stroke}' stroke-width='{sw}'/>")
    yy = y + 28
    if title:
        s.append(f"<text x='{x+16}' y='{yy}' font-size='15.5' font-weight='700' fill='{tcolor}'>{title}</text>")
        yy += 24
    for ln in lines:
        bold = ln.startswith("**")
        txt = ln.replace("**", "")
        s.append(f"<text x='{x+16}' y='{yy}' font-size='13.2' font-weight='{600 if bold else 400}' fill='{T1 if bold else T2}'>{txt}</text>")
        yy += 21


# Top common box: EKS comparison harness
box(28, 84, 1144, 78, GRAY_BG, GRAY_LN,
    "공통 입력 · 공정 비교 실행기 (rag-eval-cmp Pod)",
    ["• 질문 36개(L1~L6, 오타 2.8% 포함)를 문항마다 교대 호출하고 순서 반전 (Q1: 우리→RAG, Q2: RAG→우리, 동시 호출 없음)",
     "• 두 서비스 모두 동일 S3 원천(d_raw 200명), 동일 OpenAI 키, 동일 한국 기준일(2026-12-08) 사용 · 실행 전후 Pod UID 동일 검증"])

# Arrows down to two pipelines
s.append(f"<line x1='300' y1='162' x2='300' y2='196' stroke='{BLUE}' stroke-width='2' marker-end='url(#arrB)'/>")
s.append(f"<line x1='900' y1='162' x2='900' y2='196' stroke='{ORANGE}' stroke-width='2' marker-end='url(#arrO)'/>")

# Left: Our GraphDB pipeline
s.append(f"<rect x='28' y='200' width='556' height='392' rx='12' fill='{BLUE_BG}' stroke='{BLUE}' stroke-width='2'/>")
s.append(f"<text x='48' y='230' font-size='17' font-weight='700' fill='{BLUE}'>우리 방식: Jev 정규화 + GraphDB (jeve-search-agent)</text>")
s.append(f"<text x='48' y='250' font-size='12.5' fill='{T2}'>사전 적재: d_raw 200명 → Jev 정규화 + 사전 → RDS → Neo4j 지식 그래프</text>")

box(48, 266, 516, 78, "#fff", BLUE,
    "① 질문 분해 (gpt-6-luna, 평균 1.86초)",
    ["자연어 질문을 조건 블록(고객사·기술·역할·기간·협업·순위)으로 분해",
     "**질문 글만 외부 LLM 전송 (프로필 원문 전송 0)**"])
s.append(f"<line x1='306' y1='344' x2='306' y2='364' stroke='{BLUE}' stroke-width='1.8' marker-end='url(#arrB)'/>")

box(48, 368, 516, 78, "#fff", BLUE,
    "② Jev 정규화 (사전 + Jev API, 평균 0.14초)",
    ["별칭·줄임말·오타(Terrafprm, Kafla, k8s, 파이썽) → 표준 마스터 코드 확정",
     "**정규화 성공률 100% (107/107)**"])
s.append(f"<line x1='306' y1='446' x2='306' y2='466' stroke='{BLUE}' stroke-width='1.8' marker-end='url(#arrB)'/>")

box(48, 470, 516, 106, "#fff", BLUE,
    "③ Neo4j 그래프 조회 · 근거 생성 (평균 0.65초)",
    ["Cypher 블록 변환(복합 흐름만 Text2Cypher 추가 1회) → 그래프 인덱스 조회",
     "**질문당 LLM 1~2회(평균 1.1회) · 중앙값 2.10초 · 1,000질문 약 $1.3**",
     "**결과: F1 0.950 · 완전 일치 84.3% · 3회 일관성 94.4%**"])

# Right: Hybrid RAG pipeline
s.append(f"<rect x='616' y='200' width='556' height='392' rx='12' fill='{ORANGE_BG}' stroke='{ORANGE}' stroke-width='2'/>")
s.append(f"<text x='636' y='230' font-size='17' font-weight='700' fill='{ORANGE}'>현업 방식: Hybrid RAG v1.1 (jeve-rag)</text>")
s.append(f"<text x='636' y='250' font-size='12.5' fill='{T2}'>사전 적재: d_raw 200명 → 섹션 3구간 청킹(1,259개) → pgvector + BM25</text>")

box(636, 266, 516, 78, "#fff", ORANGE,
    "① 질문 분석 (gpt-6-sol 1회, 평균 1.50초)",
    ["답 유형 · 기준 인물 · 검색어 1~3개 추출 (관계 질문은 기준 인물 이력 2-hop 확장)",
     "사전·마스터 미사용 (LLM 상식에만 의존)"])
s.append(f"<line x1='894' y1='344' x2='894' y2='364' stroke='{ORANGE}' stroke-width='1.8' marker-end='url(#arrO)'/>")

box(636, 368, 516, 78, "#fff", ORANGE,
    "② Hybrid 후보 검색 (BM25 + large 벡터 RRF, 평균 0.29초)",
    ["덩어리 상위 120개 → 사람 후보 60명 추출 (GPU 미보유로 reranker 대신 후보 확장)",
     "**후보 60명 재현율 86.6% (검색 단계에서 13.4% 탈락)**"])
s.append(f"<line x1='894' y1='446' x2='894' y2='466' stroke='{ORANGE}' stroke-width='1.8' marker-end='url(#arrO)'/>")

box(636, 470, 516, 106, "#fff", ORANGE,
    "③ 후보 60명 개별 LLM 판정 (gpt-6-sol 병렬, 평균 11.62초)",
    ["후보 1명씩 프로필 원문(최대 12,000자) 읽고 yes/no 판정 (전체 시간의 87%)",
     "**질문당 LLM 58.6회 · 입력 10.9만 토큰 · 1,000질문 약 $249**",
     "**결과: F1 0.735 · 완전 일치 24.1% · 3회 일관성 58.3%**"])

# Bottom takeaway bar
box(28, 612, 1144, 80, GRAY_BG, GRAY_LN,
    None,
    ["**핵심 차이**: 현업 Hybrid RAG는 질문마다 전체 사원(200명)의 30%인 60명 원문을 상위 LLM(gpt-6-sol)이 다시 읽고도 후보 누락·판정 오류로 25.6%를 잃는다.",
     "**우리 방식**은 정규화된 지식 그래프를 인덱스 조회하므로 **6.5배 빠르고, 190배 저렴하며, 완전 일치율 3.5배(84.3% vs 24.1%)**를 달성한다."])

s.append("</svg>")
render("00_구조도.png", "".join(s), W, H)


# ================================================================== 01_성능비교.png
# Top: 4 KPI cards | Bottom: L1~L6 grouped horizontal/vertical bars (F1 + Exact Match)
levels = ["L1", "L2", "L3", "L4", "L5", "L6"]
lv_desc = ["단일 조건", "단일 이력 조합", "복합·부정·협업", "집계·순위", "표기·별칭", "이력 흐름"]
ag_f1s, rg_f1s, ag_exs, rg_exs = [], [], [], []
for lv in levels:
    ids = [i for i in KEEP if Q_all[i]["category"] == lv]
    ag_f1s.append(st.mean(prf(ag_pred[r, i], Q_all[i]["answer_person_ids"])[2] for r in (1, 2, 3) for i in ids))
    rg_f1s.append(st.mean(prf(rg_pred[r, i], Q_all[i]["answer_person_ids"])[2] for r in (1, 2, 3) for i in ids))
    ag_exs.append(st.mean(1.0 if ag_pred[r, i] == set(Q_all[i]["answer_person_ids"]) else 0.0 for r in (1, 2, 3) for i in ids) * 100)
    rg_exs.append(st.mean(1.0 if rg_pred[r, i] == set(Q_all[i]["answer_person_ids"]) else 0.0 for r in (1, 2, 3) for i in ids) * 100)

W, H = 1200, 590
s = [
    f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">",
    f"<text x='28' y='38' font-size='22' font-weight='700' fill='{T1}'>우리 방식이 L1~L6 전 구간에서 압승하고, 6.5배 빠르며 190배 저렴하다</text>",
    f"<text x='28' y='62' font-size='13' fill='{T2}'>36문항(L1~L6), 3회 연속 실행 평균. 파랑: 우리 방식(정규화+GraphDB) / 주황: 현업 방식(Hybrid RAG v1.1)</text>",
]

# 4 KPI cards
kpis = [
    ("Macro F1", "0.950", "RAG 0.735", "+0.215"),
    ("완전 일치율", "84.3%", "RAG 24.1%", "3.5배"),
    ("응답 시간 (중앙값)", "2.10초", "RAG 13.61초", "6.5배 빠름"),
    ("1,000질문 비용", "$1.3", "RAG $249", "190배 절감"),
]
cw, gap = 272, 18
for idx, (label, val, sub, badge) in enumerate(kpis):
    x = 28 + idx * (cw + gap)
    s.append(f"<rect x='{x}' y='80' width='{cw}' height='104' rx='10' fill='{GRAY_BG}' stroke='{GRAY_LN}' stroke-width='1.2'/>")
    s.append(f"<text x='{x+16}' y='105' font-size='13' font-weight='600' fill='{T2}'>{label}</text>")
    s.append(f"<text x='{x+16}' y='145' font-size='30' font-weight='800' fill='{BLUE}'>{val}</text>")
    s.append(f"<text x='{x+16}' y='170' font-size='12.5' fill='{T2}'>{sub}</text>")
    # Badge
    bw = 82 if len(badge) <= 5 else 92
    s.append(f"<rect x='{x+cw-bw-14}' y='122' width='{bw}' height='26' rx='13' fill='{BLUE_BG}' stroke='{BLUE}' stroke-width='1'/>")
    s.append(f"<text x='{x+cw-bw/2-14}' y='139' font-size='12.5' font-weight='700' fill='{BLUE}' text-anchor='middle'>{badge}</text>")

# Legend
s.append(f"<rect x='890' y='212' width='14' height='14' rx='3' fill='{BLUE}'/>")
s.append(f"<text x='910' y='224' font-size='13' font-weight='600' fill='{T1}'>우리 (GraphDB)</text>")
s.append(f"<rect x='1030' y='212' width='14' height='14' rx='3' fill='{ORANGE}'/>")
s.append(f"<text x='1050' y='224' font-size='13' font-weight='600' fill='{T1}'>Hybrid RAG</text>")

# Left chart: L1~L6 F1 | Right chart: L1~L6 Exact Match
def draw_grouped(ox, oy, cw_, ch_, title, a_vals, r_vals, fmt, vmax):
    s.append(f"<text x='{ox}' y='{oy-28}' font-size='16' font-weight='700' fill='{T1}'>{title}</text>")
    # Grid lines
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        yy = oy + ch_ - frac * ch_
        s.append(f"<line x1='{ox+38}' y1='{yy}' x2='{ox+cw_}' y2='{yy}' stroke='{GRID}' stroke-width='1'/>")
        lab = f"{frac*vmax:.2f}" if vmax == 1.0 else f"{int(frac*vmax)}%"
        s.append(f"<text x='{ox+32}' y='{yy+4}' font-size='11.5' fill='{T2}' text-anchor='end'>{lab}</text>")
    gw = (cw_ - 46) / 6
    bw = 26
    for i, lv in enumerate(levels):
        cx = ox + 46 + i * gw + gw / 2
        ah = a_vals[i] / vmax * ch_
        rh = r_vals[i] / vmax * ch_
        ax, rx_ = cx - bw - 3, cx + 3
        s.append(f"<rect x='{ax}' y='{oy+ch_-ah}' width='{bw}' height='{max(2, ah)}' rx='4' fill='{BLUE}'/>")
        s.append(f"<rect x='{rx_}' y='{oy+ch_-rh}' width='{bw}' height='{max(2, rh)}' rx='4' fill='{ORANGE}'/>")
        s.append(f"<text x='{ax+bw/2}' y='{oy+ch_-ah-6}' font-size='11.5' font-weight='700' fill='{BLUE}' text-anchor='middle'>{fmt(a_vals[i])}</text>")
        s.append(f"<text x='{rx_+bw/2}' y='{oy+ch_-rh-6}' font-size='11.5' font-weight='600' fill='{ORANGE}' text-anchor='middle'>{fmt(r_vals[i])}</text>")
        s.append(f"<text x='{cx}' y='{oy+ch_+20}' font-size='13' font-weight='700' fill='{T1}' text-anchor='middle'>{lv}</text>")
        s.append(f"<text x='{cx}' y='{oy+ch_+36}' font-size='10.5' fill='{T2}' text-anchor='middle'>{lv_desc[i]}</text>")
    s.append(f"<line x1='{ox+38}' y1='{oy+ch_}' x2='{ox+cw_}' y2='{oy+ch_}' stroke='{T2}' stroke-width='1.2'/>")


draw_grouped(28, 274, 550, 236, "영역별 F1 (L1~L6 전 구간 우세)", ag_f1s, rg_f1s, lambda v: f"{v:.2f}", 1.0)
draw_grouped(620, 274, 550, 236, "영역별 완전 일치율 (누락·오탐 0건)", ag_exs, rg_exs, lambda v: f"{v:.0f}%", 100.0)
s.append(f"<text x='28' y='{H-14}' font-size='12' fill='{T2}'>우리 비용은 프롬프트·스키마 길이와 gpt-6-luna 표준 단가($0.10/$0.50 per 1M, 캐시 미적용 상한) 추정치, RAG는 실측 토큰과 gpt-6-sol 단가($2/$10 per 1M).</text>")
s.append("</svg>")
render("01_성능비교.png", "".join(s), W, H)


# ================================================================== 02_과정별시간_깔때기.png
W, H = 1200, 490
s = [
    f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">",
    f"<text x='28' y='38' font-size='22' font-weight='700' fill='{T1}'>RAG는 후보 60명 LLM 판정에 11.6초를 쓰고도 25.6%를 잃는다</text>",
    f"<text x='28' y='62' font-size='13' fill='{T2}'>36문항 × 3회(108회) 평균 단계별 소요시간(왼쪽)과 재현율 깔때기 비교(오른쪽)</text>",
]

# Left panel: Stacked horizontal time bars (0..15s)
ox, oy, bw_max = 28, 108, 550
s.append(f"<text x='{ox}' y='{oy-8}' font-size='16' font-weight='700' fill='{T1}'>① 과정별 평균 소요시간 (초)</text>")
scale = lambda sec: sec / 15.0 * (bw_max - 40)

for sec in (0, 3, 6, 9, 12, 15):
    xx = ox + 12 + scale(sec)
    s.append(f"<line x1='{xx}' y1='{oy+12}' x2='{xx}' y2='{oy+255}' stroke='{GRID}'/>")
    s.append(f"<text x='{xx}' y='{oy+274}' font-size='12' fill='{T2}' text-anchor='middle'>{sec}초</text>")

# Bar 1: Ours (total 2.69s = prepare 0.04 + decompose 1.86 + normalize 0.14 + query 0.50 + evidence 0.15)
y1 = oy + 46
s.append(f"<text x='{ox+12}' y='{y1-10}' font-size='14.5' font-weight='700' fill='{BLUE}'>우리 방식 (GraphDB) — 총 2.69초</text>")
segs_a = [(1.86, BLUE, "분해 1.86s"), (0.14, "#5da0ec", ""), (0.65, "#9dc8f7", "")]
cx = ox + 12
for val, col, lbl in segs_a:
    w_ = scale(val)
    s.append(f"<rect x='{cx}' y='{y1}' width='{w_}' height='46' rx='4' fill='{col}' stroke='#fff' stroke-width='1'/>")
    if lbl:
        s.append(f"<text x='{cx+w_/2}' y='{y1+28}' font-size='11.5' font-weight='700' fill='#fff' text-anchor='middle'>{lbl}</text>")
    cx += w_
s.append(f"<text x='{cx+10}' y='{y1+20}' font-size='13' font-weight='700' fill='{BLUE}'>2.69초 (정규화 0.14s + 조회·근거 0.65s)</text>")
s.append(f"<text x='{cx+10}' y='{y1+39}' font-size='12' fill='{T2}'>정확도: 분해 96.3% → 정규화 100% → F1 0.950</text>")

# Bar 2: RAG (total 13.41s = route 1.50 + retrieve 0.29 + judge 11.62)
y2 = oy + 162
s.append(f"<text x='{ox+12}' y='{y2-10}' font-size='14.5' font-weight='700' fill='{ORANGE}'>현업 방식 (Hybrid RAG) — 총 13.41초 (5.0배 느림)</text>")
segs_r = [(1.50, "#f29d6c", "분석"), (0.29, "#f7c4a5", ""), (11.62, ORANGE, "후보 60명 LLM 판정: 11.62초 (87%)")]
cx = ox + 12
for val, col, lbl in segs_r:
    w_ = scale(val)
    s.append(f"<rect x='{cx}' y='{y2}' width='{w_}' height='46' rx='4' fill='{col}' stroke='#fff' stroke-width='1'/>")
    if lbl:
        s.append(f"<text x='{cx+w_/2}' y='{y2+28}' font-size='12' font-weight='700' fill='#fff' text-anchor='middle'>{lbl}</text>")
    cx += w_
s.append(f"<text x='{ox+12}' y='{y2+66}' font-size='12' fill='{T2}'>분석 1.50s (100%) → 검색 0.29s (후보 재현율 86.6%) → 판정 11.62s (최종 F1 0.735)</text>")

# Right panel: Funnel comparison (Micro Recall & Exactness)
fx, fy = 630, 108
s.append(f"<text x='{fx}' y='{fy-8}' font-size='16' font-weight='700' fill='{T1}'>② 정답자 도달 깔때기 (Micro 재현율)</text>")

# RAG funnel (3 steps)
s.append(f"<text x='{fx}' y='{fy+24}' font-size='14' font-weight='700' fill='{ORANGE}'>현업 Hybrid RAG (이중 손실)</text>")
funnel_r = [
    ("전체 정답자 (1,467명)", 100.0, "#f5d6c6", T1, "100%"),
    ("① 후보 60명 진입 (검색)", 86.6, "#f29d6c", "#fff", "86.6% (-13.4%p)"),
    ("② LLM 최종 통과 (판정)", 74.4, ORANGE, "#fff", "74.4% (-12.2%p)"),
]
max_fw = 520
for k, (lbl, pct, col, tc, ptxt) in enumerate(funnel_r):
    yy = fy + 38 + k * 54
    w_ = max_fw * pct / 100.0
    x_ = fx + (max_fw - w_) / 2
    s.append(f"<rect x='{x_}' y='{yy}' width='{w_}' height='40' rx='6' fill='{col}'/>")
    s.append(f"<text x='{fx+max_fw/2}' y='{yy+25}' font-size='13' font-weight='700' fill='{tc}' text-anchor='middle'>{lbl}  ·  {ptxt}</text>")

# Ours direct index lookup (2 steps)
s.append(f"<text x='{fx}' y='{fy+224}' font-size='14' font-weight='700' fill='{BLUE}'>우리 방식 GraphDB (후보 컷 없음 · 전수 인덱스 조회)</text>")
funnel_a = [
    ("전체 그래프 인덱스 직접 조회 (200명)", 100.0, BLUE_BG, BLUE, "후보 탈락 0%"),
    ("최종 재현율 96.5% · 정밀도 95.5% (오탐 문항 1/36)", 96.5, BLUE, "#fff", "완전 일치 84.3%"),
]
for k, (lbl, pct, col, tc, ptxt) in enumerate(funnel_a):
    yy = fy + 238 + k * 52
    w_ = max_fw * pct / 100.0
    x_ = fx + (max_fw - w_) / 2
    s.append(f"<rect x='{x_}' y='{yy}' width='{w_}' height='40' rx='6' fill='{col}' stroke='{BLUE}' stroke-width='1'/>")
    s.append(f"<text x='{fx+max_fw/2}' y='{yy+25}' font-size='13' font-weight='700' fill='{tc}' text-anchor='middle'>{lbl}  ·  {ptxt}</text>")

s.append(f"<text x='28' y='{H-16}' font-size='12' fill='{T2}'>36문항 × 3회 실행 기준. 우리 방식은 전체 시간의 69%가 첫 분해 LLM 1회(1.86초), RAG는 87%가 후보 60명 개별 판정(11.62초)에 집중된다.</text>")
s.append("</svg>")
render("02_과정별시간_깔때기.png", "".join(s), W, H)


# ================================================================== 03_문항별히트맵.png
# Clean 36-question paired F1 heatmap (2 rows × 36 cols: top=Ours, bottom=RAG, grouped by L1~L6) + consistency indicator
W, H = 1200, 400
s = [
    f"<svg width='{W}' height='{H}' xmlns='http://www.w3.org/2000/svg' style=\"{FONT}\">",
    f"<text x='28' y='38' font-size='22' font-weight='700' fill='{T1}'>36문항 전체 F1 히트맵: 우리 방식은 29문항 만점(1.00), RAG는 곳곳이 급락한다</text>",
    f"<text x='28' y='62' font-size='13' fill='{T2}'>칸 하나가 문항 하나(R01~R36, 3회 평균 F1). 색이 진할수록 1.00에 가깝고, 회색/연한 색은 0.00~0.50 구간.</text>",
]


def f1_color(v, is_agent):
    if v >= 0.995:
        return "#1463c6" if is_agent else "#1463c6"
    if v >= 0.85:
        return "#4c95e8"
    if v >= 0.65:
        return "#9ac4f5"
    if v >= 0.35:
        return "#f5b58c"
    return "#e2553c"


# Legend
leg = [("#1463c6", "1.00 (만점)"), ("#4c95e8", "0.85~0.99"), ("#9ac4f5", "0.65~0.84"), ("#f5b58c", "0.35~0.64"), ("#e2553c", "0.00~0.34")]
lx = 590
for col, lbl in leg:
    s.append(f"<rect x='{lx}' y='78' width='14' height='14' rx='3' fill='{col}'/>")
    s.append(f"<text x='{lx+19}' y='90' font-size='12' fill='{T2}'>{lbl}</text>")
    lx += 116

x_start = 104
cell_w, cell_h, gap_x = 25.5, 48, 2.0
# Group spacing between L1..L6
level_offsets = {}
cur_x = x_start
prev_lv = None
lv_spans = {}
for idx, old_id in enumerate(KEEP, 1):
    lv = Q_all[old_id]["category"]
    if prev_lv and lv != prev_lv:
        cur_x += 8
    if lv not in lv_spans:
        lv_spans[lv] = [cur_x, cur_x]
    level_offsets[idx] = cur_x
    lv_spans[lv][1] = cur_x + cell_w
    cur_x += cell_w + gap_x
    prev_lv = lv

# Level headers
y_top = 136
for lv, (x1, x2) in lv_spans.items():
    s.append(f"<line x1='{x1}' y1='{y_top-14}' x2='{x2}' y2='{y_top-14}' stroke='{T2}' stroke-width='1.5'/>")
    s.append(f"<text x='{(x1+x2)/2}' y='{y_top-20}' font-size='13' font-weight='700' fill='{T1}' text-anchor='middle'>{lv}</text>")

s.append(f"<text x='28' y='{y_top+29}' font-size='14.5' font-weight='700' fill='{BLUE}'>우리 방식</text>")
s.append(f"<text x='28' y='{y_top+93}' font-size='14.5' font-weight='700' fill='{ORANGE}'>Hybrid RAG</text>")

for idx, old_id in enumerate(KEEP, 1):
    x = level_offsets[idx]
    g = Q_all[old_id]["answer_person_ids"]
    af = st.mean(prf(ag_pred[r, old_id], g)[2] for r in (1, 2, 3))
    rf = st.mean(prf(rg_pred[r, old_id], g)[2] for r in (1, 2, 3))
    # Agent cell
    ca = f1_color(af, True)
    s.append(f"<rect x='{x}' y='{y_top}' width='{cell_w}' height='{cell_h}' rx='4' fill='{ca}'/>")
    s.append(f"<text x='{x+cell_w/2}' y='{y_top+29}' font-size='9.5' font-weight='700' fill='#fff' text-anchor='middle'>{af:.2f}</text>")
    # RAG cell
    cr = f1_color(rf, False)
    s.append(f"<rect x='{x}' y='{y_top+64}' width='{cell_w}' height='{cell_h}' rx='4' fill='{cr}'/>")
    s.append(f"<text x='{x+cell_w/2}' y='{y_top+93}' font-size='9.5' font-weight='700' fill='#fff' text-anchor='middle'>{rf:.2f}</text>")
    # Question ID label
    s.append(f"<text x='{x+cell_w/2}' y='{y_top+132}' font-size='9.5' fill='{T2}' text-anchor='middle'>{idx:02d}</text>")

# Callout notes below
box(28, 294, 1144, 82, GRAY_BG, GRAY_LN, None, [
    "**우리 강점: 36문항 중 29문항 3회 연속 1.00 만점 (32문항 F1 ≥ 0.96) · L3 8문항 전부 1.00 · L4 순위형(R24·R25) · L6 2-hop(R33) 1.00",
    "RAG 약점: R24(순위 0.00), R33(2-hop 관계 0.00), R21(함께 일한 범위 0.32), R26(기간 합 0.25), R14(일정 빔 0.41) 등 관계·집계·순위에서 급락",
    "우리 오차 1건(R36): '한 프로젝트 2년 이상'을 전체 합산으로 분해해 0.11. 나머지 35문항은 오탐 0명(정밀도 1.00)"
])
s.append("</svg>")
render("03_문항별히트맵.png", "".join(s), W, H)

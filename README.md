<h1 align="center">lab-StructuredOutput</h1>

<p align="center">
  <img src="https://img.shields.io/badge/Python%203.10%2B-3776AB?style=flat&amp;logoColor=white&amp;logo=python" alt="Python 3.10+" height="20">
  <img src="https://img.shields.io/badge/Jev%20jev--1.14.0-1F2937?style=flat&amp;logoColor=white" alt="Jev jev-1.14.0" height="20">
  <img src="https://img.shields.io/badge/gpt--6--luna-412991?style=flat&amp;logoColor=white" alt="gpt-6-luna" height="20">
  <img src="https://img.shields.io/badge/Structured%20Outputs-412991?style=flat&amp;logoColor=white" alt="Structured Outputs" height="20">
</p>

이력 정규화 판정기를 Jev 대신 범용 LLM(OpenAI `gpt-6-luna`)으로 바꿔도 되는지 본 실험입니다. 일반 프롬프팅(P)에서 시작해 Structured Outputs(A, B, C)까지 단계별로 다듬어 Jev와 비교했습니다. 2026-11-26부터 12-08까지 돌렸고, 옆 키 오타를 섞은 원문(`d_raw`) 판이 최종입니다.

일반 프롬프팅(P, 모델이 확정과 사람 확인을 직접 고름)은 회당 **81.3건**이 사람 확인 없이 틀린 채 들어갔습니다(Jev 1.0건의 약 80배). Structured Outputs로 확률을 받아 거르고 질문 구조와 지시문까지 다듬은 C에서야 Jev와 비슷해졌습니다(**1.3건 대 1.0건**). 대신 C는 돌릴 때마다 카드 수가 크게 흔들리고(±65장 대 ±5장) 행당 3.7배 느렸습니다. 판정기는 Jev로 유지했습니다.

이 브랜치는 `main`에 머지하지 않고 실험 기록만 둡니다. 파일은 모두 `lab-StructuredOutput/` 안에 있습니다.

[결과](#결과) · [사람 확인 비율](#사람-확인-비율-jev) · [판정기](#판정기) · [실행 환경](#실행-환경) · [다시 돌리기](#다시-돌리기) · [폴더](#폴더)

## 결과

<p align="center">
  <img src="lab-StructuredOutput/Jev_vs_StrOutput/00_구조.png" alt="판정기 비교 구조" width="1120">
</p>

오타 원문 4,300행, 3회 평균입니다.

<div align="center">

| | P | A | B | C | Jev |
|:---:|:---:|:---:|:---:|:---:|:---:|
| 방식 | 일반 프롬프팅 | Structured Outputs, Jev 구조 | Structured Outputs, LLM 구조 | B + 지시문 맞춤 | 결정 모델 |
| 카드 없이 잘못 들어간 오류 (회당) | 81.3 | 93.3 | 8.7 | 1.3 | **1.0** |
| 그중 운영 구간 | 11.0 | 24.3 | 0.7 | **0** | 1.0 |
| 사람이 볼 카드 (회당) | 821 ±12 | 1,014 ±8 | 971 ±5 | 1,123 ±65 | 1,012 ±5 |
| 행당 처리 시간 (운영 구간) | 1.21초 | 2.12초 | 1.21초 | 1.22초 | **0.33초** |
| 1,000행당 비용 | $0.25 | $0.69 | $0.31 | $0.30 | $0.29 |
| 3회 결과가 달라진 행 (운영 구간) | 4.0% | 5.3% | 2.2% | 9.8% | **2.1%** |

</div>

<p align="center">
  <img src="lab-StructuredOutput/Jev_vs_StrOutput/01_성능.png" alt="판정기 성능" width="1120">
</p>

<p align="center">
  <img src="lab-StructuredOutput/Jev_vs_StrOutput/02_흔들림.png" alt="회차별 흔들림" width="1120">
</p>

- P는 고른 것의 93%를 스스로 '확정'이라 적었고, 틀린 것도 확정했습니다. 오류는 대부분 하는 일을 적은 역할('sql튜너' 등)을 '해당 없음'으로 확정한 것입니다. 기준이 없으니 사람 일을 늘려 오류를 줄일 방법도 없습니다.
- P, A, B는 오류가 많아 탈락했습니다. Jev와 C는 오류 1건 안팎으로 정확도 차이가 없습니다.
- C는 OpenAI가 로그 확률을 빼고 준 응답(회당 0~111건)이 카드로 가면서 회차마다 카드 수가 흔들렸습니다.
- P의 비용 $0.25는 회차별 $0.32, $0.21, $0.22의 평균입니다. 2, 3회차를 같은 시각에 돌려 캐시 덕을 본 것으로 보여 비용 우위로 보지 않았습니다.
- 자세한 방법, 오류 목록, 한계는 [보고서 1211 (P 포함)](lab-StructuredOutput/report/structured_output_보고서_1211_P.md)에 있습니다. P가 없는 이전 판은 [1205 오타 보고서](lab-StructuredOutput/report/structured_output_보고서_1205_오타.md)입니다.

## 사람 확인 비율 (Jev)

Jev에 이력을 넣을수록 사람 확인(User2 카드)으로 가는 행이 줄어듭니다. 사전에 표현이 쌓이기 때문입니다.

<p align="center">
  <img src="lab-StructuredOutput/Jev_vs_StrOutput/03_HITL비율.png" alt="사람 확인 비율" width="1120">
</p>

<div align="center">

| 구간 | 묶음별 비율 | 구간 평균 |
|:---:|:---:|:---:|
| 적재 (과거 이력 1~3,076행, 769행씩) | 27.8% → 25.9% → 22.8% → 19.3% | **24.0%** |
| 운영 (2023년~ 3,077~4,300행, 612행씩) | 16.2% → 14.9% | **15.5%** |

</div>

- 비율은 카드가 1장 이상 붙은 행 ÷ 묶음 행 수이고, Jev 오타 원문 3회 평균입니다. 전체로는 4,300행 중 928행(21.6%)입니다. 위 결과 표의 카드 1,012장은 갈래(고객사/프로젝트, 기술, 역할)별 장 수라 행 수와 다릅니다.
- 순서는 Jev에 넣은 순서입니다. 적재 구간은 이력서 순서(V0001부터)라 연도가 섞여 있고, 운영 구간은 날짜순입니다. 적재 구간에 2023년 이후 시작한 프로젝트는 없습니다.
- 목표 10%에는 아직 못 미칩니다.
- 프로젝트 시작 연도로 나누면 2023 18.2%, 2024 13.7%, 2025 12.7%, 2026 18.9%로 흔들립니다. 연도마다 행이 245~351개뿐이라, 반복되는 표현("사업관리", "팀장", 새 연도 프로젝트명) 몇 장으로도 크게 움직입니다.

## 판정기

<div align="center">

| 이름 | 질문 구조 | 지시문 | 확정 / 등록 기준 |
|:---:|:---:|:---:|:---:|
| P | B와 같음. 스키마 없이 "JSON만 출력"만 지시하고 보기 이름으로 답함 | 흐름에 꼭 필요한 말만 쓴 짧은 지시 (plain) | 없음. 고른 것마다 '확정' 또는 '사람 확인'을 모델이 적음 / 끔 |
| A | Jev와 같음 | Jev 지시문 한국어 번역 | 0.996 / 0.99999 |
| B | 칸 하나를 한 번에, 표현마다 보기 코드 하나 | Jev 조각 질문 규칙 그대로 (v4) | 0.99996 / 0.999999 |
| C | B와 같음 | B + LLM 맞춤 규칙 (v5) | 0.999999 / 0.9999999 |
| Jev | 조각마다 한 번 묻기, 엉킨 칸은 한 표현씩 반복 | 영어 v2.2(기술, 역할), cp4(고객사, 프로젝트) | 0.85 / 0.95 |

</div>

- P는 확률이 없습니다. '확정'을 1.0, 그 밖을 0.0으로 엔진에 넘기고 기준 0.5로 돌렸습니다. 등록 기준을 정할 수 없어 판정기 자동 등록은 끄고 User2 등록만 썼습니다.
- A, B, C는 보기 코드(001~999, 토큰 하나)만 답하게 하고 그 토큰의 로그 확률로 판정했습니다. 모델이 적는 확신도는 쓰지 않았습니다.
- 기준은 오타 없는 원문의 초기 구간 3,076행에서 카드 수가 Jev(0.85, 785장)와 같아지도록 판정기마다 골랐습니다(`cal2-*`, `full-jev-*`). 오타 원문에도 그대로 썼습니다.

## 실행 환경

- 로컬 노트북(macOS, Python 3.10 이상)에서 돌렸습니다. 판정만 API를 부르고, 나머지(사전, 분기, User2 흉내, 채점)는 로컬에서 처리합니다.
- 데이터: n_data 4,300행에 옆 키 오타를 칸마다 2% 넣은 `d_raw`(344칸). 2022년까지 시작한 3,076행은 초기 적재, 2023년부터 1,224행은 운영(한 건씩)으로 넣었습니다.
- 엔진: `jeve-jev`의 `jev_loop` (커밋 `49aeeb5`), 시작 사전 0.3.1, 기준일 20261201, 초기 구간 동시 처리 12
- Jev: `jev-1.14.0`. 회당 요청 약 11,600번(행당 2.7번), 요청당 입력 약 2,600토큰, 요청 p50 약 0.17초
- C: `gpt-6-luna`, `reasoning_effort=none`, strict JSON 스키마, 로그 확률 켬. 회당 요청 약 8,000번(행당 1.9번), 요청당 입력 약 1,800토큰, 요청 p50 약 1.0초
- P: 요청 약 8,100번(행당 1.9번), 요청당 입력 약 1,500토큰, 요청 p50 약 1.0초. 12-08에 돌림 (나머지는 12-04)
- 비용은 기록된 토큰 × 2026-11-26 표준 요금입니다. 4,300행 한 번에 Jev 약 $1.25, C 약 $1.3입니다.
- 같은 설정으로 Jev와 C는 3회를 두 번(`typo-*`, `typo2-*`), P, A, B는 한 번 돌렸습니다. 보고서 표는 Jev와 C의 나중 3회입니다.

## 다시 돌리기

코드는 `jeve-jev` 작업 트리 루트에 `structured/`를 두고 돌립니다(`jev_loop`를 import함).

```bash
cd jeve-jev && git checkout 49aeeb5
cp -r <이 레포>/lab-StructuredOutput/structured ./structured
python3 -m venv output/.venv && source output/.venv/bin/activate
pip install -r structured/requirements.txt
export TYPESAFE_API_KEY=... OPENAI_API_KEY=...   # .env로 넣어도 됨, 커밋 금지
export JEVE_DATA_DIR=<n_data 폴더>
```

`--data-dir`에는 raw만 `d_raw`로 바꾼 폴더를 줍니다(raw → `n_data/d_raw`, master, normalized, after는 n_data 그대로 링크).

```bash
# Jev 3회 (약 $3.8)
python -m structured.run --provider jev --data-dir <d_raw 폴더> --typos <n_data>/after/gold/d_raw_typos.jsonl \
  --threshold 0.85 --register 0.95 --runs 3 --name typo2-jev
# C 3회 (약 $2.7~4.5)
python -m structured.run --provider openai --lang ko --mode b --b-prompt v5 --choice-only --signal logprob --logprobs \
  --data-dir <d_raw 폴더> --typos <n_data>/after/gold/d_raw_typos.jsonl \
  --threshold 0.999999 --register 0.9999999 --runs 3 --name typo2-c
```

A는 `--mode a`에 `--b-prompt` 없이 기준 0.996 / 0.99999, B는 `--b-prompt v4`에 기준 0.99996 / 0.999999입니다. P는 아래처럼 돌립니다(3회 약 $3.2). 돌리면 비용이 드니 필요할 때만 실행합니다.

```bash
# P 3회 (일반 프롬프팅, 모델이 확정/사람 확인을 고름)
python -m structured.run --provider openai --lang ko --mode direct --signal self \
  --data-dir <d_raw 폴더> --typos <n_data>/after/gold/d_raw_typos.jsonl \
  --threshold 0.5 --no-auto-register --runs 3 --name typo2-pp
```

보고서 그림과 숫자는 API를 부르지 않습니다(`output/`에 실행 결과가 있어야 함).

```bash
PYTHONPATH=. python -m structured.final_report --typo <그림 저장 폴더>
PYTHONPATH=. python -m structured.final_report --typo --numbers
python -m unittest discover -s structured -p "test_*.py"
```

보고서 1211의 그림 `P_01_비교방법.png`, `P_03_본비교.png`는 `final_report --typo`가 P 실행(`typo2-pp-r*`)까지 있을 때 그린 것입니다. 발표 그림 중 구조, 성능, 흔들림은 `lab-StructuredOutput/structured/summary_charts.py`, `lab-StructuredOutput/structured/summary_diagram.py`(숫자를 코드에 적어 둔 그림, 저장 폴더를 인자로 줌)로 만듭니다. 사람 확인 비율은 `python structured/summary_hitl.py <output 폴더> <저장 폴더>`(`typo2-jev-r1~r3` 실행 결과에서 계산)입니다. 그림은 headless Chrome으로 찍습니다(macOS Chrome 경로가 코드에 있음).

## 폴더

<div align="center">

| 위치 | 내용 |
|:---:|:---:|
| [`lab-StructuredOutput/Jev_vs_StrOutput.md`](lab-StructuredOutput/Jev_vs_StrOutput.md) | 발표용 요약. 결론, 말할 거리, 예상 질문 |
| [`lab-StructuredOutput/Jev_vs_StrOutput/`](lab-StructuredOutput/Jev_vs_StrOutput/) | 발표 그림 4장: 구조, 성능, 흔들림, 사람 확인 비율 |
| [`lab-StructuredOutput/report/`](lab-StructuredOutput/report/) | 보고서 1211(P 포함)과 1205(md, docx), 보고서 그림 (`P_`로 시작하는 것이 1211용) |
| [`lab-StructuredOutput/structured/`](lab-StructuredOutput/structured/) | 실험 코드: 판정기 P, A, B, C, 실행, 채점, 그림 |
| [`lab-StructuredOutput/results/numbers.json`](lab-StructuredOutput/results/numbers.json) | 보고서 표에 쓴 숫자 (`final_report --typo --numbers` 출력, P 포함) |
| [`lab-StructuredOutput/results/runs.json`](lab-StructuredOutput/results/runs.json) | 실행 27개의 설정, 모델, 요청 수, 걸린 시간 |

</div>

실행 원본(요청, 응답 기록, 회당 20~45MB, 전체 약 700MB)은 용량 때문에 올리지 않았습니다. 숫자는 그 기록에서 다시 계산한 것이고, 필요하면 따로 공유합니다.

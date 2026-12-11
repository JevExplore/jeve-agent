<h1 align="center">lab-HybridRAG</h1>

<p align="center">
  <img src="https://img.shields.io/badge/Neo4j-4581C3?style=flat&amp;logoColor=white&amp;logo=neo4j" alt="Neo4j" height="20">
  <img src="https://img.shields.io/badge/Jev%20(System%20One)-1F2937?style=flat&amp;logoColor=white" alt="Jev" height="20">
  <img src="https://img.shields.io/badge/gpt--6--luna-412991?style=flat&amp;logoColor=white" alt="gpt-6-luna" height="20">
  <br>
  <img src="https://img.shields.io/badge/BM25%20%2B%20pgvector-4169E1?style=flat&amp;logoColor=white&amp;logo=postgresql" alt="BM25 + pgvector" height="20">
  <img src="https://img.shields.io/badge/gpt--6--sol-412991?style=flat&amp;logoColor=white" alt="gpt-6-sol" height="20">
  <img src="https://img.shields.io/badge/Amazon%20EKS-FF9900?style=flat&amp;logoColor=white&amp;logo=amazoneks" alt="Amazon EKS" height="20">
</p>

자유기술 인재 프로필에서 사람을 찾을 때, JevE 방식(Jev 정규화 + GraphDB)이 현업 검색 방식(Hybrid Search + LLM 적합도 판정)보다 얼마나 정확하고 빠르고 저렴한지 검증한 실험입니다. 옆 키 오타를 2% 섞은 프로필 원문(`d_raw`, 200명)과 질문 40개(L1~L6)로, 2026-12-10에 EKS `p2-3`의 같은 자원에서 3회 연속 돌렸습니다.

40문항 3회 평균에서 JevE 방식이 모든 영역에서 앞섰습니다. F1은 **0.961 대 0.693**, 완전 일치율은 **80.8% 대 21.7%**, 응답 시간 중앙값은 **2.61초 대 14.92초**입니다. 1,000질문당 LLM 비용은 **약 \$1.7 대 \$243**이고, 프로필 원문을 외부 LLM에 보내지 않습니다.

이 브랜치는 `main`에 머지하지 않고 실험 기록만 둡니다. 파일은 모두 `lab-HybridRAG/` 안에 있습니다. 실험에 쓴 서비스와 실행기는 [`main`](https://github.com/JevExplore/jeve-agent)에 있습니다.

[결과](#결과) · [과정별 정확도와 시간](#과정별-정확도와-시간) · [영역별 결과](#영역별-결과) · [Hybrid RAG 설계](#hybrid-rag-설계) · [실행 환경](#실행-환경) · [한계](#한계와-확장성) · [폴더](#폴더)

## 결과

<p align="center">
  <img src="lab-HybridRAG/images/00_구조도.png" alt="두 검색 방식의 구조" width="1120">
</p>

<div align="center">

| 지표 (3회 평균 ±표준편차) | 정규화 + GraphDB | Hybrid RAG v1.1 | 차이 |
|:---:|:---:|:---:|:---:|
| **Macro F1** | **0.961** ±0.014 | 0.693 ±0.007 | **+0.268** |
| 정밀도 / 재현율 | **0.969 / 0.956** | 0.769 / 0.694 | +0.200 / +0.262 |
| **완전 일치율** (누락·오탐 0건) | **80.8%** ±1.4%p | 21.7% ±1.4%p | **3.7배** |
| 3회 답 동일 | **97.5%** (39/40) | 57.5% (23/40) | +40.0%p |
| 오탐 발생 문항 | **1 / 40** | 18 / 40 | 18배 적음 |
| **응답 시간** (중앙값 / p95) | **2.61초** ±0.76 / **6.53초** | 14.92초 ±0.12 / 16.88초 | **5.7배 빠름** |
| 질문당 LLM 호출 | `gpt-6-luna` **평균 1.1회** | `gpt-6-sol` 58.5회 | 53배 적음 |
| **LLM 비용** (40문항 1회 / 1,000질문) | **약 \$0.07 / \$1.7** | 약 \$9.70 / \$243 | **약 140배 절감** |
| 프로필 원문 외부 전송 | **없음** (질문 글만) | 매 질문 후보 60명 원문 | |

</div>

### 회차별 결과

[`results/runs.json`](lab-HybridRAG/results/runs.json)에 남은 3회 실행 값입니다. 위 표는 이 세 값의 평균입니다. 응답 시간은 워밍업 1문항(`R01`)을 뺀 39문항 기준입니다.

<div align="center">

| 회차 (UTC) | GraphDB F1 | RAG F1 | GraphDB 완전 일치 | RAG 완전 일치 | GraphDB 중앙값 / p95 | RAG 중앙값 / p95 | RAG LLM 호출 | RAG 비용 |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 1회 (12-10 07:20) | 0.977 | 0.693 | 82.5% | 22.5% | 3.49초 / 7.08초 | 14.86초 / 17.07초 | 2,344 | \$9.68 |
| 2회 (12-10 07:33) | 0.952 | 0.685 | 80.0% | 20.0% | 2.13초 / 6.61초 | 15.06초 / 16.62초 | 2,345 | \$9.70 |
| 3회 (12-10 07:45) | 0.952 | 0.700 | 80.0% | 22.5% | 2.22초 / 5.89초 | 14.84초 / 16.96초 | 2,332 | \$9.72 |
| **평균** | **0.961** | **0.693** | **80.8%** | **21.7%** | **2.61초 / 6.53초** | **14.92초 / 16.88초** | **2,340** | **\$9.70** |

</div>

두 방식 모두 3회 동안 실패한 요청은 없습니다.

- GraphDB 쪽은 질문 분해 LLM을 한 번만 부릅니다. 이력 흐름을 따라가는 3문항(R33, R34, R35)만 Text2Cypher로 한 번 더 부릅니다.
- RAG 비용은 실측 토큰(40문항 1회 평균 입력 421만, 출력 12.8만) × `gpt-6-sol` 단가(\$2/\$10 per 1M)입니다. GraphDB 쪽은 API가 토큰을 남기지 않아, 실제 프롬프트·스키마 길이 × `gpt-6-luna` 단가(\$0.10/\$0.50 per 1M, 캐시 미적용 상한)로 추정했습니다.

<p align="center">
  <img src="lab-HybridRAG/images/01_성능비교.png" alt="성능 비교" width="1120">
</p>

## 과정별 정확도와 시간

<p align="center">
  <img src="lab-HybridRAG/images/02_과정별시간_깔때기.png" alt="과정별 시간과 후보 깔때기" width="1120">
</p>

**정규화 + GraphDB**

<div align="center">

| | ① 질문 분해 | ② Jev 정규화 | ③ Neo4j 조회·근거 | 합계 |
|:---:|:---:|:---:|:---:|:---:|
| 정확도 | **95.8%** (115/120) | **100.0%** (118/118) | 조회 성공 **100.0%** (분해가 맞으면 F1 0.989) | **F1 0.961** (완전 일치 80.8%) |
| 시간 (평균) | **2.17초** (67%) | **0.13초** (4%) | **0.51초** (조회 0.42 + 근거 0.09) | **3.23초** (중앙값 2.61초) |

</div>

검색은 질문마다 정해 둔 템플릿이 아니라, 조건 블록을 Cypher로 바꾸는 범용 변환기(`build_cypher`)를 씁니다. 일반 조건 조합(92%, 109/118회)은 LLM을 더 부르지 않고 코드가 Cypher를 만들어 **조회가 평균 0.03초**(중앙값 0.011초)에 끝납니다. 조건 블록으로 담기 어려운 복합 이력 흐름(8%, 9/118회)만 Text2Cypher(`gpt-6-luna` 한 번 추가, 조회 평균 5.23초)로 넘깁니다.

**Hybrid RAG v1.1**

<div align="center">

| | ① 질문 분석 | ② Hybrid 후보 검색 | ③ 후보 60명 LLM 판정 | 합계 |
|:---:|:---:|:---:|:---:|:---:|
| 정확도 | **100.0%** (120/120) | 후보 60명 재현율 **88.0%** (-12.0%p) | 후보 통과율 **82.7%** (-15.3%p 추가 손실) | **F1 0.693** (완전 일치 21.7%) |
| 시간 (평균) | **1.61초** (11%) | **0.31초** (2%) | **12.98초** (87%) | **14.91초** (중앙값 14.92초) |

</div>

## 영역별 결과

<p align="center">
  <img src="lab-HybridRAG/images/03_문항별히트맵.png" alt="문항별 히트맵" width="1120">
</p>

<div align="center">

| 영역 | 문항 | 질문 예 | GraphDB F1 (완전 일치) | RAG F1 (완전 일치) | 격차 |
|:---:|:---:|:---:|:---:|:---:|:---:|
| **L1** 단일 조건 | 6 | `Terrafprm 써 본 사람 있어?`, `DB관리자 해 본 사람 있어?` | **0.995** (83%) | 0.802 (17%) | +0.193 |
| **L2** 단일 이력 조합 | 8 | `SKT 프로젝트에서 Kafla 써 본 사람`, `18~20년 SK이노베이션` | **0.912** (79%) | 0.821 (33%) | +0.091 |
| **L3** 복합·부정·협업 | 8 | `PMO는 해 봤는데 PM은 안 해 본`, `강혜경님이랑 하이닉스 같이` | **1.000** (100%) | 0.706 (25%) | +0.294 |
| **L4** 집계·순위 | 5 | `국민은행 제일 많이 한 2명`, `자바 경력 합쳐서 5년 이상` | **0.993** (80%) | 0.566 (0%) | **+0.427** |
| **L5** 표기, 별칭, 넓은 말 | 9 | `통신 TA로 k8s`, `KT 차세대 플랫폼 하려는데 백엔드 인재` | **0.962** (67%) | 0.647 (22%) | +0.315 |
| **L6** 이력 흐름 | 4 | `KEPLA 4차 미참여 + 4차 멤버 협업 + 스파크`, `최근 프로젝트 PM` | **0.882** (75%) | 0.505 (25%) | **+0.377** |

</div>

질문의 오타는 일부러 넣은 것입니다. L5 중 분야를 넓게 묻는 4문항(R37~R40, "클라우드 개발자", "백엔드 인재")은 GraphDB **0.953** 대 RAG **0.278**로 격차가 가장 큽니다. 40문항 전체 질문, 점수표, 오차 분석은 [상세 보고서](lab-HybridRAG/report/hybrid_rag_보고서.md)에 있습니다.

## Hybrid RAG 설계

현업 멘토 자문("Hybrid Search로 러프하게 거르고, LLM에게 적합도 판단을 맡기며, 청킹은 개인 프로필의 섹션 하나 수준이 가장 나았다")을 그대로 구현했습니다. 일부러 약하게 만들지 않도록 로컬 사전 실험(`rag_baseline`)으로 가장 나은 구성을 골라 고정했습니다.

<div align="center">

| 항목 | 구성 (v1.1) | 고른 이유 |
|:---:|:---:|:---:|
| 청킹 | 사람당 섹션 5~7개 (수행 이력은 최근 5년 / 5~10년 / 10년 이전 3구간) | 수행 이력 전체는 1.6만 자로 임베딩 한도를 넘음. 실제 표본 구조대로 3구간으로 나누고 표 형태 텍스트(`row_id`)로 둠 |
| 검색 | BM25(단어 + 2-gram) + `text-embedding-3-large`(1536차원), RRF(60) | 띄어쓰기 차이를 2-gram으로 보완하고, 한국어 품질이 높은 large 임베딩 사용 |
| 후보 수 | 덩어리 120개 → 사람 후보 60명 (reranker 없음) | 클러스터에 GPU가 없어 reranker를 끄는 대신 후보를 60→120개, 40→60명으로 늘림. 후보 재현율 0.822 → 0.884 (reranker 0.838보다 높음) |
| 판정 LLM | `gpt-6-sol` (후보 1명씩 병렬) | `gpt-6-luna`는 기간·가용 추론에서 무너져 상위 모델 사용. 관계 질문은 기준 인물 이력으로 2-hop 확장 |

</div>

## 실행 환경

- 인프라: EKS `skala-pg` / `p2-3` 같은 네임스페이스. 두 서비스 모두 Pod 1개, CPU 0.5코어, 메모리 1Gi
- 데이터와 기준: 같은 S3 `d_raw` 200명(2% 옆 키 오타), 같은 OpenAI 키, 같은 기준일(`2026-12-10`, 한국 시간)
- 호출 방식: 클러스터 안 비교 Pod(`rag-eval-cmp`)에서 문항마다 두 서비스를 교대로 부르고 순서도 바꿈(동시 호출 없음). 3회 연속 실행하고, 실행 전후 서비스 Pod UID와 재시작 수가 같은지 확인
- 단계별 시간: `X-Eval-Timings: 1` 헤더가 있는 요청에만 기록 (평소 동작은 같음)

## 한계와 확장성

- **인원이 늘 때**: 지금 후보 60명은 전체 200명의 30%를 모두 판정한 결과입니다. 사원이 5,000명으로 늘면 60명 컷은 재현율이 크게 떨어지고, 30% 비율을 지키면 비용과 지연이 25배로 늘어납니다. GraphDB는 색인 조회라 인원이 늘어도 속도와 비용이 거의 그대로입니다.
- **그래프에 없는 정보**: 자격증, 포상, 자유서술 업무 내용처럼 그래프에 넣지 않은 원천 필드는 RAG가 강한 영역입니다. 스키마를 넓히거나 두 방식을 섞어 보완할 수 있습니다.

## 폴더

<div align="center">

| 위치 | 내용 |
|:---:|:---:|
| [`lab-HybridRAG/GraphDB_vs_HybridRAG.md`](lab-HybridRAG/GraphDB_vs_HybridRAG.md) | 발표용 1페이지 요약, 말할 거리, 예상 질문 |
| [`lab-HybridRAG/images/`](lab-HybridRAG/images/) | 발표 그림 4장: 구조도, 성능 비교, 과정별 시간·깔때기, 문항별 히트맵 |
| [`lab-HybridRAG/report/hybrid_rag_보고서.md`](lab-HybridRAG/report/hybrid_rag_보고서.md) | 전체 비교 보고서 (현업 자문, 설계 근거, 실행 환경, 40문항 상세표, 오차 분석) |
| [`lab-HybridRAG/results/numbers.json`](lab-HybridRAG/results/numbers.json) | 보고서와 그림에 쓴 40문항 집계 수치 (익명화) |
| [`lab-HybridRAG/results/runs.json`](lab-HybridRAG/results/runs.json) | 회차별 F1, 완전 일치, 응답 시간, 토큰·비용 |
| [`lab-HybridRAG/scripts/make_charts.py`](lab-HybridRAG/scripts/make_charts.py) | `numbers.json`으로 발표 그림 4장을 만드는 스크립트 (headless Chrome SVG → PNG) |
| [`compare/`](compare/) | 비교 실행기(`run.py`), 변환기(`to_predictions.py`), 40문항 질문 파일(`questions_only.jsonl`) |

</div>

실행 원본 응답(`agent_responses.jsonl`, `rag_responses.jsonl`)에는 가상 인물 이름이 들어 있어 올리지 않고, 집계 수치(`numbers.json`, `runs.json`)만 둡니다.

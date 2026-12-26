<h1 align="center">jeve-agent</h1>

<p align="center">
  <a href="https://github.com/JevExplore/jeve-agent/actions/workflows/ci.yml"><img src="https://github.com/JevExplore/jeve-agent/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" height="20"></a>
  <a href="https://github.com/JevExplore/jeve-agent/actions/workflows/deploy.yml"><img src="https://github.com/JevExplore/jeve-agent/actions/workflows/deploy.yml/badge.svg?branch=main" alt="Deploy" height="20"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python%203.12-3776AB?style=flat&amp;logoColor=white&amp;logo=python" alt="Python 3.12" height="20">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat&amp;logoColor=white&amp;logo=fastapi" alt="FastAPI" height="20">
  <img src="https://img.shields.io/badge/pgvector-4169E1?style=flat&amp;logoColor=white&amp;logo=postgresql" alt="pgvector" height="20">
  <img src="https://img.shields.io/badge/BM25%20%2B%20RRF-555555?style=flat&amp;logoColor=white" alt="BM25 + RRF" height="20">
  <br>
  <img src="https://img.shields.io/badge/OpenAI%20API-412991?style=flat&amp;logoColor=white" alt="OpenAI API" height="20">
  <img src="https://img.shields.io/badge/Structured%20Outputs-412991?style=flat&amp;logoColor=white" alt="Structured Outputs" height="20">
  <img src="https://img.shields.io/badge/Jev%20(System%20One)-1F2937?style=flat&amp;logoColor=white" alt="Jev" height="20">
  <img src="https://img.shields.io/badge/Amazon%20EKS-FF9900?style=flat&amp;logoColor=white&amp;logo=amazoneks" alt="Amazon EKS" height="20">
</p>

JevE가 고른 방식(Jev 정규화 + GraphDB 지식 그래프)을 다른 방법과 같은 데이터, 같은 조건으로 비교한 실험 저장소입니다. "정규화하고 그래프를 만드는 수고를 들일 만한가", "판정을 Jev 대신 범용 LLM에 맡기면 안 되는가"라는 두 질문에 수치로 답하려고 만들었습니다.

`main`에는 실험을 돌리는 코드(현업 검색 방식 비교 서비스 `jeve-rag`, 비교 실행기 `compare/`)가 있습니다. 실험 하나의 결과, 보고서, 그림은 `lab-<이름>` 브랜치에 두고 `main`에 머지하지 않습니다.

[실험](#실험) · [검색 방식 비교](#검색-방식-비교) · [판정기 비교](#판정기-비교) · [jeve-rag](#jeve-rag) · [전체 구성](#전체-구성)

## 실험

<div align="center">

| 실험 | 비교 대상 | 결론 | 브랜치 |
|:---:|:---:|:---:|:---:|
| 검색 방식 비교 | 정규화 + GraphDB 대 Hybrid RAG | 정확도, 속도, 비용 모두 앞섬 | [`lab-HybridRAG`](https://github.com/JevExplore/jeve-agent/tree/lab-HybridRAG) |
| 판정기 비교 | Jev 대 일반 프롬프팅, OpenAI Structured Outputs | 판정기는 Jev 유지 | [`lab-StructuredOutput`](https://github.com/JevExplore/jeve-agent/tree/lab-StructuredOutput) |

</div>

두 실험 모두 옆 키 오타를 칸마다 2% 섞은 같은 원천(`d_raw`, 가상 프로필 200명, 이력 4,300행)을 쓰고, 3회씩 돌려 평균과 흔들림을 봤습니다.

## 검색 방식 비교

<p align="center">
  <img src="https://github.com/JevExplore/jeve-agent/blob/lab-HybridRAG/lab-HybridRAG/images/01_%EC%84%B1%EB%8A%A5%EB%B9%84%EA%B5%90.png?raw=true" alt="검색 방식 성능 비교" width="1120">
</p>

현업에서 쓰는 방식(BM25와 벡터로 후보를 고르고 LLM이 한 명씩 판정)을 구현해, 같은 EKS 네임스페이스와 같은 Pod 자원에서 질문 40개(L1~L6)를 교대로 호출했습니다.

<div align="center">

| 지표 (3회 평균) | 정규화 + GraphDB | Hybrid RAG |
|:---:|:---:|:---:|
| Macro F1 | **0.961** | 0.693 |
| 완전 일치율 | **80.8%** | 21.7% |
| 3회 결과 동일 | **97.5%** | 57.5% |
| 응답 시간 중앙값 | **2.61초** | 14.92초 |
| 질문당 LLM 호출 | **평균 1.1회** | 58.5회 |
| 1,000질문당 LLM 비용 | **약 $1.7** | 약 $243 |

</div>

F1, 완전 일치율, 응답 시간은 `lab-HybridRAG/results/runs.json`에 남은 3회 실행(2026-12-10)의 평균입니다. 회차별 F1은 GraphDB 0.977, 0.952, 0.952, RAG 0.693, 0.685, 0.700이었습니다.

GraphDB 쪽은 LLM을 질문 분해에만 한 번 쓰고, 사람을 고르는 일은 그래프 조회가 합니다. Hybrid RAG는 후보 60명마다 LLM을 불러야 해서 시간의 87%를 판정에 씁니다. 프로필 원문도 외부 LLM에 보내지 않습니다. 영역별 결과, 과정별 시간, 한계는 [`lab-HybridRAG`](https://github.com/JevExplore/jeve-agent/tree/lab-HybridRAG)에 있습니다.

## 판정기 비교

<p align="center">
  <img src="https://github.com/JevExplore/jeve-agent/blob/lab-StructuredOutput/lab-StructuredOutput/Jev_vs_StrOutput/01_%EC%84%B1%EB%8A%A5.png?raw=true" alt="판정기 성능 비교" width="1120">
</p>

이력 정규화에서 애매한 값을 고르는 Jev를 `gpt-6-luna`로 바꿔도 되는지 봤습니다. 일반 프롬프팅(P)에서 시작해 Structured Outputs(A, B, C)까지 단계별로 다듬어 비교했습니다.

<div align="center">

| | P | A | B | C | Jev |
|:---:|:---:|:---:|:---:|:---:|:---:|
| 방식 | 일반 프롬프팅 | Jev 질문 구조 | LLM 질문 구조 | B + 지시문 맞춤 | 결정 모델 |
| 검토 없이 잘못 들어간 오류 (회당) | 81.3 | 93.3 | 8.7 | 1.3 | **1.0** |
| 검토 카드 (회당) | 821 ±12 | 1,014 ±8 | 971 ±5 | 1,123 ±65 | 1,012 ±5 |
| 행당 처리 시간 (운영 구간) | 1.21초 | 2.12초 | 1.21초 | 1.22초 | **0.33초** |
| 1,000행당 비용 | $0.25 | $0.69 | $0.31 | $0.30 | $0.29 |

</div>

C에 와서야 오류가 Jev와 비슷해졌지만, 돌릴 때마다 카드 수가 크게 흔들리고 행당 3.7배 느렸습니다. 판정기는 Jev로 유지했습니다. 판정기별 설정과 다시 돌리는 방법은 [`lab-StructuredOutput`](https://github.com/JevExplore/jeve-agent/tree/lab-StructuredOutput)에 있습니다.

## jeve-rag

검색 비교에 쓴 현업 방식 서비스입니다. EKS `p2-3`에 `jeve-rag`(클러스터 안 `http://jeve-rag:8100`)로 배포합니다.

<div align="center">

| 단계 | 처리 |
|:---:|:---:|
| 적재 | 사람마다 섹션 5~7개 덩어리로 나눠 `text-embedding-3-large`(1536차원)로 임베딩, RDS `rag` 스키마(pgvector)에 저장 |
| 검색 | BM25(단어, 글자 2-gram)와 벡터 검색을 RRF로 합쳐 덩어리 120개 → 후보 60명 |
| 판정 | 후보마다 `gpt-6-sol`을 한 번씩 불러 질문에 맞는지 판정 |

</div>

GPU가 없어 reranker는 끄고, 대신 후보 수를 늘려 재현율을 맞췄습니다. 저장소 이름은 배포 권한(OIDC 신뢰 정책)이 저장소 이름에 묶여 있어 `jeve-agent`를 그대로 쓰고, 쿠버네티스 리소스 이름만 `jeve-rag`로 둡니다.

배포 설정, API, 적재 방법, 비교 실행기 사용법은 [docs/jeve-rag.md](docs/jeve-rag.md)와 [compare/README.md](compare/README.md)에 있습니다.

```bash
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --port 8100   # RAG_STORE_BACKEND를 비우면 로컬 SQLite
ruff check . && python -m pytest tests   # OpenAI, RDS 호출 없음
```

PR마다, 그리고 `main`에 머지된 뒤에 CI가 ruff와 테스트를 돌립니다. 배포는 프로젝트 기간에는 `main`에 머지될 때마다 돌았고, 지금은 수동 실행만 남겨 뒀습니다.

## 전체 구성

<p align="center">
  <img src="assets/readme/architecture.png" alt="JevE 전체 기술 아키텍처" width="1120">
</p>

<div align="center">

| 저장소 | 맡은 일 | 기술 |
|:---:|:---:|:---:|
| [jeve-client](https://github.com/JevExplore/jeve-client) | 검색 화면, 관리자 화면, 관계 그래프 | React 19, TypeScript, Vite |
| [jeve-server](https://github.com/JevExplore/jeve-server) | 로그인·권한, 기준 정보, 검색·검토 중계, 질문 기록 | Spring Boot 4.1, Java 21 |
| [jeve-jev](https://github.com/JevExplore/jeve-jev) | 프로필 이력 정규화 워커, 검토 API | FastAPI, Python 3.12 |
| [jeve-graphdb](https://github.com/JevExplore/jeve-graphdb) | Neo4j 그래프 적재, 검색 에이전트 | FastAPI, Python 3.11, Neo4j 5.26 |
| **jeve-agent** | 비교 실험 (Hybrid RAG, Structured Outputs) | FastAPI, pgvector |

</div>

## 팀

<div align="center">

| 이름 | 역할 | 담당 |
|:---:|:---:|:---:|
| 김영환 | PM, AI/Data | 작업 조율, 가상 데이터 생성, 정규화 파이프라인 |
| 문준석 | TL, Infra | 시스템 아키텍처 설계, 클라우드 인프라 구성 |
| 박세현 | AI/Data, BE | 인재 검색 파이프라인 설계와 구현 |
| 손기훈 | FE, BE, Data | 프로젝트 기반 설계, 정규화, 화면 구상과 설계 |
| 황윤희 | AI/Data, BE | Neo4j 모델링과 적재, 그래프 탐색 기반 질의 처리 |

</div>

2026.11.02 ~ 2026.12.18

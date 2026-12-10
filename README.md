# jeve-agent

JevE의 **실험 저장소**. 우리 방식(Jev 정규화 + GraphDB 지식 그래프)을 고를 때 "다른 방법이면 안 되나?"를 같은 데이터와 같은 조건으로 직접 비교해 본 기록을 모은다.

- **`main`**: 실험을 돌리는 데 필요한 코드. 현업 검색 방식 비교 서비스 `jeve-rag`(배포)와 비교 실행기 `compare/`가 있다. 인프라 담당은 이 브랜치로 실험을 돌린다
- **`lab-<이름>` 브랜치**: 실험 하나의 결과와 보고서, 그림. 브랜치 맨 위 `README.md`가 그 실험의 설명서다. main에 머지하지 않는다

## 실험 목록

| 실험 | 왜 했나 | 결론 | 들어가기 |
|---|---|---|---|
| **정규화 판정기 비교** (Jev 대 OpenAI Structured Outputs) | 이력 정규화에서 애매한 값을 판정하는 Jev를 범용 LLM의 구조화 출력(gpt-6-luna)으로 바꿔도 되는지. 정확도만이 아니라 사람이 볼 검토 카드 수, 속도, 비용, 돌릴 때마다 결과가 흔들리는 정도까지 봄 | 잘 다듬은 구조화 출력도 오류는 Jev와 비슷하지만(회당 1.3건 대 1.0건) 카드 수가 크게 흔들리고(±65장 대 ±5장) 행당 3.7배 느림. **판정기는 Jev 유지** | [`lab-StructuredOutput`](https://github.com/JevExplore/jeve-agent/tree/lab-StructuredOutput) |
| **검색 방식 비교** (정규화 + GraphDB 대 Hybrid RAG) | 정규화해서 그래프를 만드는 수고를 들일 만한지. 현업에서 쓰는 방식(BM25와 벡터로 후보를 고르고 LLM이 한 명씩 판정)을 멘토 자문대로 구현해 같은 인프라에서 같은 질문으로 비교 | 40문항 3회: F1 0.961 대 0.693, 완전 일치 80.8% 대 21.7%, 응답 시간 중앙값 2.6초 대 14.9초, 1,000질문 비용 약 $1.7 대 $243. **우리 방식이 L1~L6 전 구간에서 앞섬** | [`lab-HybridRAG`](https://github.com/JevExplore/jeve-agent/tree/lab-HybridRAG) |

두 실험 모두 오타가 섞인 같은 원천(`d_raw`, 200명)을 쓰고, 3회 돌려 평균과 흔들림을 본다.

---

## `jeve-rag` 서비스 (main)

현업 검색 방식(Hybrid RAG) 비교 서비스 `jeve-rag`를 배포한다. 관련 작업은 `JevExplore/jeve-jev#83`에서 관리함.

### 저장소 이름을 `jeve-agent`로 유지하는 이유

- EKS 배포용 GitHub OIDC 신뢰 정책이 사전에 등록된 6개 저장소의 `main` 브랜치에만 허용됨
- 저장소 이름을 `jeve-rag`로 바꾸거나 새 저장소를 만들면 OIDC subject가 달라져 배포 권한을 받을 수 없음
- 일회성 비교용 배포라 저장소 이름은 `jeve-agent`를 유지하고, 쿠버네티스 리소스(Deployment, Service, ConfigMap) 이름만 `jeve-rag`로 둠
- 클러스터 내부 호출 주소는 `http://jeve-rag:8100`

### 코드 및 배포 구조

- 서비스 코드는 `app/`, 이미지는 루트 `Dockerfile`. 정규화 파트 로컬 `rag_baseline`에서 옮겨 옴
- `Dockerfile`은 숫자 UID(`USER 10001:10001`)로 둠. `runAsNonRoot: true`라 `USER app`처럼 이름만 두면 kubelet이 비루트 여부를 확인하지 못해 컨테이너 시작을 거부함
- 저장소는 이미지 기본값 `RAG_STORE_BACKEND=pgvector`로 RDS `rag` 스키마를 씀. 접속 정보는 `rag-rds` 시크릿의 `PG*` 값. 테이블(`rag.document`, `rag.chunk`)은 서비스가 처음 뜰 때 직접 만듦
- `Dockerfile`이 없는 상태에서는 `deploy.yml`이 빌드·배포를 건너뛰도록 가드해 둠
- 이미지 태그: `rag-<commit_sha>-<run_id>-<run_attempt>`
- 컨테이너 시작 시 `initContainer`(`fetch-raw`)가 S3 `n_data/n_raw/` 원천 파일만 `/data/n_raw`에 동기화하고 (경로 이름은 n_raw지만 jeve-jev와 같은 곳이고 내용은 오타 판 d_raw), 앱 컨테이너는 읽기 전용으로 마운트함
- 팀 CPU limits 쿼터(8코어) 여유를 맞추기 위해 `replicas: 1`, `strategy: Recreate`, `requests: 200m / 512Mi`, `limits: 500m / 1Gi`로 설정함

### 배포 전 필요한 설정

1. GitHub 저장소 변수(Settings -> Variables -> Actions): `AWS_ROLE_ARN`
2. EKS(`p2-3`) 기존 리소스: `s3-access` ServiceAccount, `s3-config` ConfigMap, `app-secrets` Secret(`INTERNAL_API_TOKEN`)
3. EKS(`p2-3`) 신규 Secret: `rag-openai`(`OPENAI_API_KEY`, 운영 키와 분리한 테스트용 키), `rag-rds`(`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSSLMODE=require`)
4. RDS: `rag` 스키마 및 전용 계정(`p23_rag_app`, `CONNECTION LIMIT 5`, `search_path = rag, public`)

### 서비스 구성

| 단계 | 내용 |
|---|---|
| 적재 | 원천 d_raw(`/data/n_raw`에 받은 S3 파일)를 사람마다 섹션 5~7개 덩어리로 나눔 → `text-embedding-3-large`(1536차원) → `rag.chunk` |
| 검색 | 질문에서 검색어 1~3개 → BM25(단어, 글자 2-gram) + 벡터(`<#>`)를 RRF로 합침 → 덩어리 상위 120개 → 후보 60명 |
| 판단 | 후보마다 `gpt-6-sol` 한 번(요약 + 걸린 덩어리, 최대 12,000자). 동시 호출 수는 `RAG_WORKERS` |
| 날짜 | LLM 프롬프트 끝에 요청마다 오늘 날짜(한국 시간)를 붙임. LLM은 오늘을 몰라 '지금', '최근', '내년'을 잘못 읽기 때문. 평가에서 고정하려면 `RAG_TODAY=YYYYMMDD` |
| reranker | 쓰지 않음(GPU 없음). 코드는 남아 있지만 이미지에 의존성을 넣지 않아 꺼진 상태 |

`/rag/*`는 `X-Internal-Token` 헤더가 `app-secrets`의 `INTERNAL_API_TOKEN`과 같아야 함(틀리면 401). 토큰이 비어 있으면 서비스가 시작하지 않음. 기본 `/health`는 인증 없이 확인하고, 모델을 예열하는 `/health?warm=true`는 같은 내부 인증을 사용함

| API | 내용 |
|---|---|
| `GET /health` | 상태, 모델, 적재된 사람 수와 덩어리 수. `data`는 저장소에 실제로 있는 내용의 버전(`data_hash`가 검색·평가 기준, `source_hash`는 그 적재가 읽은 원천 폴더 해시, 임베딩 모델·차원, 청킹 버전, 기준일, 전체/부분). `last_failure`는 마지막 성공 뒤에 실패한 적재의 상태·시각·오류 유형만(오류 문장은 `rag.ingest_run`에만 있음), 없으면 null |
| `POST /rag/ingest` | 본문이 없거나 `{}`면 전부 적재, `{"only": ["V0201"]}`면 그 사람만. 원천·청크·청킹 버전·임베딩 설정·적재 기준일이 같은 사람은 건너뜀. 바뀐 사람의 임베딩이 모두 끝난 뒤에 저장소를 한 트랜잭션으로 바꾸므로 중간에 실패하면 이전 적재가 그대로 남고 `rag.ingest_run`에 `failed`로만 기록함. 원천에 없는 사람은 기본으로 남겨 두고 `missing`으로 세어 줌(S3 동기화가 일부만 되어도 지워지지 않게). 지우려면 전체 적재에 `{"prune": true}`. 원천 프로필이 하나도 없거나 읽을 수 없거나 `only`에 원천에 없는 ID가 있으면 400 |
| `POST /rag/search` | `{"question": "..."}`. 답(`people`, `count`, `answer_text`), 후보별 판단과 근거 행, 단계별 시간(`timings`), 토큰(`usage`), 이 답이 읽은 적재 버전(`data_version`). 요청마다 적재 세대를 고정하고, 다른 곳에서 적재가 바뀌었으면 새로 불러와 한 번 다시 시도함. 그래도 바뀌는 중이면 503이라 잠시 뒤 다시 요청 |

`rag.ingest_run`은 처음 뜰 때 만들어지는 새 표이고 기존 표는 바뀌지 않음. 이 변경 전에 적재된 데이터는 적재 기록이 없어 `data`가 null이며, 청킹 버전이 적재 키에 들어가서 다음 전체 적재 때 한 번 전부 다시 임베딩됨(200명 약 1분).

첫 배포 직후에는 `rag` 스키마가 비어 있어 `/health`가 `people: 0`으로 뜸. 적재는 한 번 직접 부름(200명 약 1분)

```bash
# INTERNAL_API_TOKEN을 app-secrets에서 주입한 curl pod 안에서
curl -sS -X POST http://jeve-rag:8100/rag/ingest -H "X-Internal-Token: ${INTERNAL_API_TOKEN}"
curl -sS http://jeve-rag:8100/health
```

로컬 실행은 `.env.example`을 `.env`로 복사해 채우고 `uvicorn app.main:app --port 8100`. `RAG_STORE_BACKEND`를 비우면 로컬 SQLite(`output/rag.sqlite`)를 씀

## 검색 비교 실행기 (`compare/`)

실행 절차는 아래와 [`compare/README.md`](compare/README.md) "실행 가이드"에 있다. 결과와 해석은 [`lab-HybridRAG`](https://github.com/JevExplore/jeve-agent/tree/lab-HybridRAG) 브랜치에 정리한다.

`compare/`에 우리 검색 방식(검색 에이전트)과 현업 검색 방식(`jeve-rag`)을 같은 질문 40개(검증셋, L1~L6)로 부르는 실행기와 질문을 둠. 질문은 `compare/질문_생성양식.md` 규칙대로 만들었고, 정답과 채점기는 정규화 파트 로컬에만 있음. 실행 방법은 [compare/README.md](compare/README.md)

`jeve-rag`는 현업 방식을 간소화한 구현이라 비교에서 더 고치지 않음 (12-07). 알려진 한계: 동명이인 기준 인물은 소속 팀으로만 가림(팀이 없으면 사람 코드 순 첫 사람), 순위 질문은 따로 줄 세우지 않음, 적재 중 검색이나 모델 교체 뒤 재적재는 고려하지 않음

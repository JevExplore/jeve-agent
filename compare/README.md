# 검색 비교 (우리 검색 방식 vs 현업 검색 방식)

같은 질문 50개로 우리 검색 방식(검색 에이전트 `jeve-search-agent`)과 현업 검색 방식(`jeve-rag`)을 부르고 응답과 시간을 모은다. 범위는 **자연어 질문 → 사람 목록**까지. Spring은 거치지 않는다(RDS `search` 질문 기록이 섞이지 않게).

| 파일 | 내용 |
|---|---|
| `질문_생성양식.md` | 질문을 만든 규칙. 사람 말투, 사전 별칭, 옆 키 오타 2%, 단계 L1~L7과 칸, 고르게 나누는 축, 정답 기준(실제 고객사), 검증 두 가지, 평가 규칙(3회 평균) |
| `questions_only.jsonl` | 질문 50개 (`id` R01~R50, `question`만). 정답은 올리지 않음 |
| `run.py` | 질문마다 두 서비스를 번갈아 부르고 (순서는 질문마다 뒤집음) `results/<폴더>/agent_responses.jsonl`, `rag_responses.jsonl`, `meta.json`(시간 중앙값, p95) 저장. 표준 라이브러리만 씀 |
| `to_predictions.py` | 응답을 채점기 예측 꼴로 바꿈 (로컬에서) |

검증셋은 이 50문항으로 통일함(12-07). 질문과 정답은 정규화 파트 `n_data/scripts/search_eval_50.py`가 양식대로 만들고(100문항 후보에서 팀원 초안 JevExplore/jeve-graphdb#172의 단계 L1~L7 칸마다 하나), `search_eval_50_check.py`가 따로 짠 코드로 정답을 다시 계산해 검증함. 검색 데이터와 정답 모두 d_raw 200명 기준. 정답 파일과 채점기(`score.py`)는 정규화 파트 로컬에만 둠.

## 같은 조건인지 (12-08, k8s 설정과 코드 기준)

| 항목 | 검색 에이전트 (jev) | `jeve-rag` | 같음 |
|---|---|---|---|
| 클러스터, 네임스페이스 | EKS `skala-pg`, `p2-3` | 같음 | 같음 |
| pod | 1개, CPU 요청 0.2 한도 0.5코어, 메모리 한도 1Gi | 같음 | 같음 |
| 노드 | 지정 없음 | 지정 없음 | 다를 수 있음. 실행 전에 `-o wide`로 노드를 적어 둠 |
| 부르는 곳 | 비교 pod에서 클러스터 안 주소로, 한 번에 한 요청 | 같음 | 같음 |
| 원천 | S3 `n_data/n_raw/`(내용은 d_raw) → jeve-jev 정규화 → RDS → Neo4j | 같은 S3 → RDS `rag` (pgvector) | 같은 d_raw |
| OpenAI 키 | 운영 키 (`app-secrets`) | 같은 키 | 같음 |
| LLM | `gpt-6-luna` (질문 분해, Text2Cypher) | `gpt-6-sol` (질문 분석, 후보마다 판단) | **다름**. RAG는 luna로 판단이 무너져 sol로 정함(12-04). 결과표에 적음 |
| 날짜 | 그래프 `Meta.base_date` (없으면 오늘) | 한국 시간 오늘 | 다를 수 있으나 50문항 정답은 12-01~12-08 기준이 모두 같음(12-08 확인) |
| 그 밖에 부르는 곳 | Jev API, Neo4j, Redis | RDS | 방식이 달라서 생기는 차이 (비교하려는 것) |

자원, 네트워크, 키, 원천, 부르는 방식은 같게 맞춤. 다른 것은 LLM 모델과 검색 방식 자체이고, 둘 다 결과표에 적는다.

## 실행 가이드 (하루에 한 번에)

**원칙**
- 실행일 하루, 한 시간대에 3회 연속 (run1 → run2 → run3, 1회 30분 안팎, 모두 1시간 반 정도)
- 한 회 안에서는 질문마다 두 서비스를 번갈아 부르고 순서를 뒤집음 (Q1 jev → rag, Q2 rag → jev …). `run.py` 기본값. `--parallel`은 쓰지 않음 (같은 OpenAI 키에 동시에 몰려 한도에 걸릴 수 있음)
- 같은 질문을 연달아 3번 부르지 않음 (OpenAI 캐시로 2, 3회째가 빨라지고, 검색 에이전트 세션이 이어질 수 있음)

**0. 전날까지**
- `jeve-rag` 배포. 배포 워크플로는 `main`에서만 돎
- RDS `rag` 스키마, `rag-rds` 시크릿 (인프라)
- 첫 적재: `/rag/ingest` 한 번, `/health`에서 `people: 200`, `llm: gpt-6-sol`
- 그래프 쪽: d_raw 200명 적재가 끝났는지
- 팀에 OpenAI 키를 실행 시간대에 많이 쓴다고 알림 (RAG만 3회 약 $38)

**1. 시작 전 기록 (결과표에 같이 씀)**

```bash
# 두 서비스 pod 상태, 재시작 수(RESTARTS), 노드(NODE)
kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)' -o wide
```
- 시작 시각, 검토 대기 카드 수 (미확정 카드가 많을수록 그래프가 불리)

**2. 비교 pod 띄우고 상태 확인**

```bash
# 0.2코어 / 128Mi, root 아님, 4시간 뒤 스스로 끝남. 토큰은 app-secrets에서
kubectl --context p2-3 -n p2-3 run rag-eval-cmp --restart=Never --image=python:3.12-slim \
  --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"rag-eval-cmp","image":"python:3.12-slim","command":["sleep","14400"],"env":[{"name":"INTERNAL_API_TOKEN","valueFrom":{"secretKeyRef":{"name":"app-secrets","key":"INTERNAL_API_TOKEN"}}}],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},"resources":{"requests":{"cpu":"50m","memory":"64Mi"},"limits":{"cpu":"200m","memory":"128Mi"}}}]}}'
kubectl --context p2-3 -n p2-3 wait --for=condition=Ready pod/rag-eval-cmp --timeout=120s

# 비교 pod 안에서 두 서비스 확인 (RAG people 200, llm gpt-6-sol / 에이전트 ready ok)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- python3 -c "import urllib.request as u; print(u.urlopen('http://jeve-rag:8100/health').read()[:300]); print(u.urlopen('http://jeve-search-agent:8000/ready').read())"
```

**3. 3회를 한 번에 실행** (pod 안에서 백그라운드. 노트북 연결이 끊겨도 계속 돎)

예전 결과가 섞이지 않게 두 가지를 지킴.
- 폴더를 통째로 복사하지 않고 git에 커밋된 파일만 보냄 (`git archive`). `compare/results/`는 커밋하지 않으니 로컬의 예전 결과가 따라가지 않음
- pod 안에 `results`가 이미 있으면 시작하지 않음. `run.py`는 기존 결과가 있는 폴더면 요청 없이 끝나는데, 이때 반복도 바로 멈춤 (`sh -e`)

```bash
# jeve-agent 레포 맨 위에서, 실행할 커밋이 체크아웃된 상태로
git archive HEAD compare | kubectl --context p2-3 -n p2-3 exec -i rag-eval-cmp -- tar -xf - -C /tmp

kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c '
  cd /tmp/compare && mkdir results || { echo "results가 이미 있음. pod를 새로 띄우거나 지우고 다시"; exit 1; }
  nohup sh -ec "
    for r in 1 2 3; do
      python3 run.py questions_only.jsonl --out results/run\$r > results/run\$r.log 2>&1
    done
    date > results/complete
  " </dev/null >/dev/null 2>&1 &
'

# 진행 확인 (질문마다 한 줄, 회가 끝나면 마지막 줄이 서비스별 시간 요약)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "tail -n 2 /tmp/compare/results/run*.log; ls /tmp/compare/results"
```
- 세 회가 다 끝나면 `results/complete`가 생김. 이 파일이 없는데 반복이 멈췄으면 마지막 로그의 오류를 보고, 그 회부터 새 이름(`run2b` 등)으로 다시 돌림

**4. 실패한 질문** (같은 날 바로)
- 로그에서 상태가 200이 아닌 줄, 또는 채점 변환(`to_predictions.py`)이 알려 준 질문만 다시 돌림. 3회가 다 끝난 뒤에

```bash
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "cd /tmp/compare && python3 run.py questions_only.jsonl --targets rag --only R12,R30 --out results/run1_retry"
```

**5. 끝나고**

```bash
# complete가 있어야 가져옴 (없으면 아직 돌고 있거나 중간에 멈춘 것)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- cat /tmp/compare/results/complete && \
  kubectl --context p2-3 -n p2-3 cp rag-eval-cmp:/tmp/compare/results compare/results/$(date +%m%d)
kubectl --context p2-3 -n p2-3 delete pod rag-eval-cmp
# 재시작 수가 1의 기록과 같은지. 실행 중 재시작한 서비스가 있으면 그 회는 다시 돌림
kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)' -o wide
```
- 로컬에는 날짜 폴더(`compare/results/1208/run1` 등)로 받음. 리허설이나 예전 결과와 섞이지 않음. 채점 명령의 경로도 이 폴더로 바꿔 씀

**잰 것과 남는 것**
- 회마다 `results/runN/`에 `agent_responses.jsonl`, `rag_responses.jsonl` (질문, HTTP 상태, 걸린 초, 응답 원문), `meta.json` (질문 목록, 시작과 끝 시각, 서비스별 중앙값, p95, 평균, 실패 수)
- 시간은 비교 pod가 요청을 보내고 응답을 다 받을 때까지 (사용자가 기다리는 시간). 맨 앞 질문 1개는 빼고, 두 서비스가 모두 정상인 질문끼리만 셈
- RAG 응답에는 단계별 시간(질문 분석, 검색, 후보 판단), LLM 호출 수와 토큰, 후보 목록, 근거 행도 있음
- `results/`는 커밋하지 않음 (응답에 이름이 들어 있음)
- 아래 `--context p2-3`은 각자 kubeconfig의 context 이름으로 바꿈

## 채점 (로컬)

```bash
# 변환이 실패하면(시간 초과, 오류, 형식이 다른 응답, 빠진 질문, 문장이 다른 질문) 멈추고 질문 ID를 알려 줌. && 로 이어 실패하면 채점도 안 돎
# 그 질문만 다시 돌린 폴더는 뒤에 붙임: python3 compare/to_predictions.py compare/results/1208/run1 compare/results/1208/run1_retry
python3 compare/to_predictions.py compare/results/1208/run1 && \
  python3 n_data/after/search_eval/score.py compare/results/1208/run1/agent_predictions.jsonl n_data/after/search_eval_50/questions.jsonl && \
  python3 n_data/after/search_eval/score.py compare/results/1208/run1/rag_predictions.jsonl n_data/after/search_eval_50/questions.jsonl
```

- 우리 방식이 되묻기나 안내(`status: end`)로 끝난 질문은 빼지 않고 "답 없음"으로 채점
- 단계(L1~L7)별 F1을 먼저 보고 전체 Macro F1은 그다음. 단계마다 유리한 쪽이 다름 (양식 3장). 3회 평균만 표에 적음 (양식 8장)
- 시간은 `meta.json`의 중앙값과 p95 (맨 앞 질문 1개는 빼고 셈)

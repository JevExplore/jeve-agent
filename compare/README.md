# 검색 비교 (우리 검색 방식 vs 현업 검색 방식)

같은 질문 40개(L1~L6)로 우리 검색 방식(검색 에이전트 `jeve-search-agent`)과 현업 검색 방식(`jeve-rag`)을 부르고 응답과 시간을 모은다. 범위는 **자연어 질문 → 사람 목록**까지. Spring은 거치지 않는다(RDS `search` 질문 기록이 섞이지 않게).

| 파일 | 내용 |
|---|---|
| `질문_생성양식.md` | 질문을 만든 규칙. 사람 말투, 사전 별칭, 옆 키 오타, 단계 L1~L6과 칸, 고르게 나누는 축, 정답 기준(실제 고객사), 검증 두 가지, 평가 규칙(3회 평균) |
| `questions_only.jsonl` | 질문 40개 (`id` R01~R40, `question`만). 정답은 올리지 않음 |
| `run.py` | 질문마다 두 서비스를 번갈아 부르고 (순서는 질문마다 뒤집음) `results/<폴더>/agent_responses.jsonl`, `rag_responses.jsonl`, `meta.json`(시간 중앙값, p95) 저장. 표준 라이브러리만 씀 |
| `to_predictions.py` | 응답을 채점기 예측 꼴로 바꿈 (로컬에서) |

검증셋은 40문항(L1~L6, R01~R40, `n_data/after/search_eval_40/questions.jsonl`)으로 통일함(12-10). R37~R40은 넓은 말 질문으로 L5에 넣음(`질문_생성양식.md` 9장). 검색 데이터와 정답 모두 d_raw 200명 기준. 정답 파일과 채점기(`score.py`)는 정규화 파트 로컬에만 둠.

## 같은 조건인지 (12-08, k8s 설정과 코드 기준)

| 항목 | 검색 에이전트 (jev) | `jeve-rag` | 같음 |
|---|---|---|---|
| 클러스터, 네임스페이스 | EKS `skala-pg`, `p2-3` | 같음 | 같음 |
| pod | 1개, CPU 요청 0.2 한도 0.5코어, 메모리 한도 1Gi | 같음 | 같음 |
| 노드 | 지정 없음 | 지정 없음 | 다를 수 있음. 실행 전에 `-o wide`로 노드를 적어 둠 |
| 부르는 곳 | 비교 pod에서 클러스터 안 주소로, 한 번에 한 요청 | 같음 | 같음 |
| 원천 | S3 `n_data/n_raw/`(내용은 d_raw) → jeve-jev 정규화 → RDS → Neo4j | 같은 S3 → RDS `rag` (pgvector) | 같은 d_raw |
| OpenAI 키 | 운영 키 (`app-secrets`) | 테스트 키 (`rag-openai`, 12/10부터) | **다름**. 모델은 같아도 키(프로젝트)마다 속도 제한이 다를 수 있음. 12/08 결과는 같은 키 |
| LLM | `gpt-6-luna` (질문 분해, Text2Cypher) | `gpt-6-sol` (질문 분석, 후보마다 판단) | **다름**. RAG는 luna로 판단이 무너져 sol로 정함(12-04). 결과표에 적음 |
| 날짜 | 한국 시간 오늘 (jeve-graphdb #173부터) | 한국 시간 오늘 | 같음. 40문항 정답은 기준일 2026-12-01~12-31 어느 날이어도 같음(12-10 확인) |
| 그 밖에 부르는 곳 | Jev API, Neo4j, Redis | RDS | 방식이 달라서 생기는 차이 (비교하려는 것) |

자원, 네트워크, 원천, 부르는 방식은 같게 맞춤. 다른 것은 LLM 모델, OpenAI 키(12/10부터), 검색 방식 자체이고, 모두 결과표에 적는다.

## 실행 가이드 (하루에 한 번에)

**원칙**
- 실행일 하루, 한 시간대에 3회 연속 (run1 → run2 → run3, 40문항 1회 약 11~15분, 3회 약 40분)
- 한 회 안에서는 질문마다 두 서비스를 번갈아 부르고 순서를 뒤집음 (Q1 jev → rag, Q2 rag → jev …). `run.py` 기본값. `--parallel`은 쓰지 않음 (같은 OpenAI 키에 동시에 몰려 한도에 걸릴 수 있음)
- 같은 질문을 연달아 3번 부르지 않음 (OpenAI 캐시로 2, 3회째가 빨라지고, 검색 에이전트 세션이 이어질 수 있음)

**0. 전날까지**
- `jeve-rag` 배포. 배포 워크플로는 `main`에서만 돎
- RDS `rag` 스키마, `rag-rds` 시크릿 (인프라)
- 첫 적재: `/rag/ingest` 한 번, `/health`에서 `people: 200`, `llm: gpt-6-sol`
- 그래프 쪽: d_raw 200명 적재가 끝났는지
- RAG 쪽: `/health`의 `data`(원천 해시, 모델, 기준일)가 의도한 적재인지, `last_failure`가 null인지. 실행기가 시작 때 두 서비스 `/health`와 질문 파일 해시를 `meta.json`(`services`, `questions_sha256`)에 남기고, RAG 응답마다 `data_version`이 붙음. 실험 중에 재적재하면 응답의 `data_version`이 섞여서 `to_predictions.py`가 멈춤
- 팀에 OpenAI 키를 실행 시간대에 많이 쓴다고 알림 (40문항 3회에 RAG만 약 $30)
- **실행일 확인 (3단계 직전마다):** 두 서비스 모두 한국 시간 실행일을 기준일로 씀. 실행일이 2026-12-01~12-31 안이면 지금 정답을 씀(이 기간은 40문항 정답이 같다고 12-10에 확인함). 밖이면 실행일로 정답을 다시 계산함. 두 정답이 다르면 공통 정답이 없으니 실행하지 않고, 같으면 그 파일을 채점의 `gold`로 씀

**1. 시작 전 기록 (결과표에 같이 씀)**

```bash
# 두 서비스 pod 상태, 재시작 수(RESTARTS), 노드(NODE)
kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)' -o wide

# pod 이름, UID, 재시작 수를 BEFORE에 남김. 배포로 pod가 바뀌면 재시작 수는 0 그대로라 UID로 봄 (5단계에서 비교)
state() { kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)' --sort-by=.metadata.name --no-headers \
  -o 'custom-columns=NAME:.metadata.name,UID:.metadata.uid,RESTARTS:.status.containerStatuses[*].restartCount'; }
BEFORE=$(state) && test -n "$BEFORE" && echo "$BEFORE"   # 아무것도 안 나오면 조회 실패. 다시 실행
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

예전 결과나 다른 실행과 섞이지 않게, 실행마다 이름(`RUN`)을 하나 정해 pod 안 폴더, 완료 표시, 로컬 폴더에 모두 씀.
- git에 커밋된 파일만 보냄 (`git archive`). `compare/results/`는 커밋하지 않으니 로컬의 예전 결과가 따라가지 않음
- pod 안에 새 폴더 `/tmp/$RUN`을 만들고 거기에만 풂. 같은 이름이 이미 있으면 풀기 전에 멈춤. 그래서 3단계를 실수로 다시 쳐도 돌고 있는 실행의 파일은 바뀌지 않음
- `run.py`가 오류로 끝나면 반복도 바로 멈춤 (`sh -e`). 3회가 다 끝나야 `results/complete`에 `RUN`이 적힘

```bash
# jeve-agent 레포 맨 위에서, 실행할 커밋이 체크아웃된 상태로. RUN 값은 적어 둠 (터미널을 새로 열면 RUN을 다시 설정하고 1단계의 state 함수 정의도 다시 실행)
RUN=$(date +%m%d_%H%M); echo $RUN
# 1단계의 BEFORE를 파일로도 남김 (터미널을 새로 열어도 5단계에서 씀)
mkdir -p compare/results && test -n "$BEFORE" && echo "$BEFORE" > compare/results/$RUN.before && \
git archive HEAD compare | kubectl --context p2-3 -n p2-3 exec -i rag-eval-cmp -- sh -ec "mkdir /tmp/$RUN && tar -xf - -C /tmp/$RUN" && \
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -ec "
  cd /tmp/$RUN/compare && mkdir results
  nohup sh -ec '
    for r in 1 2 3; do
      python3 run.py questions_only.jsonl --out results/run\$r > results/run\$r.log 2>&1
    done
    echo $RUN > results/complete
  ' </dev/null >/dev/null 2>&1 &
"

# 진행 확인 (질문마다 한 줄, 회가 끝나면 마지막 줄이 서비스별 시간 요약)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "tail -n 2 /tmp/$RUN/compare/results/run*.log; ls /tmp/$RUN/compare/results"
```
- **어떤 회를 다시 돌려야 할 때** (반복이 중간에 멈춤, 4단계에서 시간 초과 발견. 서비스 pod가 바뀐 경우는 5단계 안내대로 새 RUN으로 3회 전부): `FROM`에 그 회 번호를 넣고 아래를 실행함. 완료 표시를 지우고, 그 회부터 run3까지의 결과, 로그, 재시도를 `results/failed_시각/`로 옮긴 뒤 그 회부터 끝까지 다시 돌림. 끝나면 `complete`가 다시 생기고 4단계부터 다시 함

```bash
FROM=2
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -ec "
  cd /tmp/$RUN/compare
  rm -f results/complete
  old=results/failed_\$(date +%H%M%S); mkdir \$old
  for r in \$(seq $FROM 3); do for f in results/run\$r results/run\$r.log results/run\${r}_*; do [ -e \$f ] && mv \$f \$old/; done; done
  nohup sh -ec '
    for r in \$(seq $FROM 3); do
      python3 run.py questions_only.jsonl --out results/run\$r > results/run\$r.log 2>&1
    done
    echo $RUN > results/complete
  ' </dev/null >/dev/null 2>&1 &
"
```

**4. pod 안에서 세 회 모두 확인하고, 실패한 질문만 다시** (pod를 지우기 전에)
- HTTP 200이어도 형식이 깨진 응답, 빠진 질문은 로그만으로는 안 보임. 채점 변환(`to_predictions.py`)을 pod 안에서 먼저 돌려 확인함. 통과하면 예측 파일이 각 회 폴더에 생기고 5단계에서 같이 가져옴

```bash
# 세 회가 다 끝났는지(complete가 이번 RUN인지), 로그 전체에 시간 초과나 연결 오류(None)가 없는지 먼저 봄. 그다음 세 회 변환
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "cd /tmp/$RUN/compare && test \"\$(cat results/complete 2>/dev/null)\" = $RUN || { echo '아직 안 끝남. 세 회가 다 끝난 뒤 다시'; exit 1; }; for r in 1 2 3; do if grep -Eq '^R[0-9]+ +(agent|rag) +None ' results/run\$r.log; then echo \"run\$r 로그에 시간 초과나 연결 오류(None)가 있음. run\$r부터 다시 돌림\"; exit 1; fi; done; rc=0; for r in 1 2 3; do echo run\$r; python3 to_predictions.py results/run\$r || rc=1; done; exit \$rc"
```
- 로그(`results/runN.log`)에 상태가 `None`인 줄(시간 초과, 연결 오류)이 있으면 그 질문만 재시도하지 않고 **그 회부터 다시 돌림** (3단계 끝의 "어떤 회를 다시 돌려야 할 때", 서버에 남은 요청이 끝난 뒤). 끊긴 요청이 서버에서 계속 돌아 뒤 질문의 시간까지 늘었을 수 있어서. 상태가 200이 아닌 HTTP 오류나 형식 오류만 아래처럼 질문 단위로 재시도
- 실패한 질문이 나오면 그 서비스, 그 질문만 다시 돌리고, 원래 폴더 뒤에 재시도 폴더를 붙여 다시 변환함. 세 회 모두 통과해야 5단계로

```bash
# 한 서비스만 실패한 경우 (RAG의 R12, R30). 변환에는 실제로 만든 재시도 폴더만 붙임
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -ec "cd /tmp/$RUN/compare
  python3 run.py questions_only.jsonl --targets rag --only R12,R30 --out results/run1_retry_rag_01
  python3 to_predictions.py results/run1 results/run1_retry_rag_01"

# 두 서비스 모두 실패한 경우 (RAG R12, 에이전트 R21)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -ec "cd /tmp/$RUN/compare
  python3 run.py questions_only.jsonl --targets rag --only R12 --out results/run1_retry_rag_01
  python3 run.py questions_only.jsonl --targets agent --only R21 --out results/run1_retry_agent_01
  python3 to_predictions.py results/run1 results/run1_retry_rag_01 results/run1_retry_agent_01"
```
- 재시도가 또 실패하면 번호를 올린 새 폴더(`_02`)로 다시 돌리고, 변환에는 앞의 재시도 폴더 뒤에 이어 붙임
- 재시도 로그나 출력에 `None`(시간 초과, 연결 오류)이 있으면 그 재시도 폴더는 변환에 붙이지 않음. 끊긴 요청이 서버에서 계속 돌며 같은 폴더의 다른 질문 시간과 결과에 영향을 줬을 수 있어서. 서버 요청이 끝난 뒤 새 번호로 다시 돌림


**5. 끝나고**

```bash
# 아래가 모두 맞을 때만 가져오고 pod를 지움
# 두 서비스 pod가 1단계와 같음(UID, 재시작 수) / 로컬에 같은 이름 폴더 없음 / complete가 이번 RUN / 예측 파일 6개 있음 / 복사 성공
BEFORE=$(cat compare/results/$RUN.before) && AFTER=$(state) && test -n "$BEFORE" && test "$AFTER" = "$BEFORE" && \
  test ! -e compare/results/$RUN && \
  test "$(kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- cat /tmp/$RUN/compare/results/complete)" = "$RUN" && \
  kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -ec "cd /tmp/$RUN/compare/results && for r in 1 2 3; do test -f run\$r/agent_predictions.jsonl; test -f run\$r/rag_predictions.jsonl; done" && \
  mkdir -p compare/results && \
  kubectl --context p2-3 -n p2-3 cp rag-eval-cmp:/tmp/$RUN/compare/results compare/results/$RUN && \
  test -f compare/results/$RUN/complete && \
  kubectl --context p2-3 -n p2-3 delete pod rag-eval-cmp && echo "가져옴: compare/results/$RUN"
```
- 첫 줄에서 멈추면 실행 중에 서비스 pod가 재시작했거나 바뀐 것(또는 조회 실패). `echo "$BEFORE"; state`로 비교해 언제 바뀌었는지 보고, 0단계의 실행일 확인(새 pod의 그래프 기준일 포함)과 1단계의 `BEFORE=$(state) ...` 줄을 다시 한 뒤, 새 `RUN`으로 3단계부터 3회를 다시 돌림
- 로컬에는 `compare/results/$RUN/run1` 등으로 받음. 실행마다 폴더가 달라 리허설이나 같은 날 다른 실행과 섞이지 않음
- 중간에 하나라도 실패하면 pod는 남아 있음. 복사가 도중에 끊겨 `compare/results/$RUN`이 일부만 생겼으면 그 폴더를 휴지통으로 옮기고 위 명령을 다시 실행함

**잰 것과 남는 것**
- 회마다 `results/$RUN/runN/`에 `agent_responses.jsonl`, `rag_responses.jsonl` (질문, HTTP 상태, 걸린 초, 응답 원문), `meta.json` (질문 목록, 시작과 끝 시각, 서비스별 중앙값, p95, 평균, 실패 수)
- 시간은 비교 pod가 요청을 보내고 응답을 다 받을 때까지 (사용자가 기다리는 시간). 맨 앞 질문 1개는 빼고, 두 서비스가 모두 정상인 질문끼리만 셈
- RAG 응답에는 단계별 시간(질문 분석, 검색, 후보 판단), LLM 호출 수와 토큰, 후보 목록, 근거 행도 있음
- `results/`는 커밋하지 않음 (응답에 이름이 들어 있음)
- 아래 `--context p2-3`은 각자 kubeconfig의 context 이름으로 바꿈

## 채점 (로컬)

```bash
# 예측 파일은 4단계에서 pod 안에서 만들어 같이 가져옴 (재시도 폴더까지 합친 것). 세 회, 두 서비스 모두 채점
# jeve-agent 레포 맨 위에서. n_data는 레포 옆 폴더(JevE/n_data)
gold=../n_data/after/search_eval_40/questions.jsonl   # 0단계에서 정답을 다시 계산했다면 그 파일로 바꿈
# 정답 파일의 ID와 질문 문장이 세 회에서 실제로 실행한 질문(각 회 meta.json)과 같은지 먼저 봄
python3 -c "
import json, sys
gold = sorted((r['id'], r['question']) for r in map(json.loads, filter(str.strip, open(sys.argv[1], encoding='utf-8'))))
for r in (1, 2, 3):
    meta = json.load(open(f'{sys.argv[2]}/run{r}/meta.json', encoding='utf-8'))
    if sorted(meta['questions_by_id'].items()) != gold:
        sys.exit(f'run{r}: 실행한 질문과 정답 파일의 ID나 질문 문장이 다름')
" $gold compare/results/$RUN && \
( for r in 1 2 3; do for t in agent rag; do
  echo "run$r $t"
  python3 ../n_data/after/search_eval/score.py compare/results/$RUN/run$r/${t}_predictions.jsonl $gold || exit 1
done; done ) || echo "채점 실패. 위 메시지 확인"
```

- 우리 방식이 되묻기나 안내(`status: end`)로 끝난 질문은 빼지 않고 "답 없음"으로 채점
- 단계(L1~L7)별 F1을 먼저 보고 전체 Macro F1은 그다음. 단계마다 유리한 쪽이 다름 (양식 3장). 3회 평균만 표에 적음 (양식 8장)
- 시간은 `meta.json`의 중앙값과 p95 (맨 앞 질문 1개는 빼고 셈)

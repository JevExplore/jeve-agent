# 검색 비교 (우리 검색 방식 vs 현업 검색 방식)

같은 질문 50개로 우리 검색 방식(검색 에이전트 `jeve-search-agent`)과 현업 검색 방식(`jeve-rag`)을 부르고 응답과 시간을 모은다. 범위는 **자연어 질문 → 사람 목록**까지. Spring은 거치지 않는다(RDS `search` 질문 기록이 섞이지 않게).

| 파일 | 내용 |
|---|---|
| `질문_생성양식.md` | 질문을 만든 규칙. 사람 말투, 사전 별칭, 옆 키 오타 2%, 단계 L1~L7과 칸, 고르게 나누는 축, 정답 기준(실제 고객사), 검증 두 가지, 평가 규칙(3회 평균) |
| `questions_only.jsonl` | 질문 50개 (`id` R01~R50, `question`만). 정답은 올리지 않음 |
| `run.py` | 질문마다 두 서비스를 번갈아(`--parallel`이면 동시에) 부르고 `results/<폴더>/agent_responses.jsonl`, `rag_responses.jsonl`, `meta.json`(시간 중앙값, p95) 저장. 표준 라이브러리만 씀 |
| `to_predictions.py` | 응답을 채점기 예측 꼴로 바꿈 (로컬에서) |

검증셋은 이 50문항으로 통일함(12-07). 질문과 정답은 정규화 파트 `n_data/scripts/search_eval_50.py`가 양식대로 만들고(100문항 후보에서 팀원 초안 JevExplore/jeve-graphdb#172의 단계 L1~L7 칸마다 하나), `search_eval_50_check.py`가 따로 짠 코드로 정답을 다시 계산해 검증함. 검색 데이터와 정답 모두 d_raw 200명 기준. 정답 파일과 채점기(`score.py`)는 정규화 파트 로컬에만 둠.

## 클러스터에서 돌리기

`jeve-rag` 적재가 끝난 뒤(`/health`에 `people: 200`), 사용자가 적은 시간에.

| | 검색 에이전트 | 현업 방식 `jeve-rag` |
|---|---|---|
| 클러스터 안 주소 | `http://jeve-search-agent:8000` | `http://jeve-rag:8100` |
| pod | 1개, CPU 0.5코어, 메모리 1Gi 한도 | 같음 (k8s 설정이 같아 자원 조건이 같음) |
| LLM | 운영 OpenAI 키 | 같은 키. 후보 판단을 동시에 8개(`RAG_WORKERS`) |
| 날짜 | 실행 당일 | 실행 당일 (프롬프트에 한국 시간 오늘) |

- 두 서비스 모두 ClusterIP라 노트북에서는 부를 수 없음. 같은 네임스페이스에 비교 pod를 띄우고 그 안에서 부름. 노트북 네트워크가 시간에 섞이지 않음
- 비교 pod는 0.2코어 (team-quota limits.cpu 8코어가 빠듯함). 다른 pod처럼 root가 아닌 사용자로 띄움
- **동시 평가(`--parallel`, 권장)**: 질문마다 두 서비스를 같은 순간에 부르고 둘 다 끝나면 다음 질문. 서로 다른 pod라 CPU가 겹치지 않고, 같은 순간의 OpenAI 상태를 함께 겪어 시간 비교가 더 공정함. 한 서비스에는 여전히 한 번에 한 질문만 감. 1회 걸리는 시간이 두 서비스 합에서 느린 쪽 정도로 줄어듦 (50문항 15분 안팎). 옵션을 빼면 한 번에 하나씩 번갈아 부름 (30분 안팎)
- 3회는 **한 번에 하나씩** (run1이 끝나면 run2). 세 회를 동시에 돌리면 0.5코어 pod 하나와 공유 OpenAI 키에 요청이 몰려 시간이 부풀음
- `kubectl exec`를 그대로 붙잡고 돌리면 노트북이 잠들거나 연결이 끊길 때 실행도 죽음. pod 안에서 `nohup`으로 돌리고 로그로 확인
- 아래 `--context p2-3`은 각자 kubeconfig의 context 이름으로 바꿈

```bash
# 0) 시작 전: 두 서비스 pod가 Running인지, 재시작 수(RESTARTS)를 적어 둠
kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)'

# 1) 비교 pod (0.2코어 / 128Mi, root 아님, 4시간 뒤 스스로 끝남. 토큰은 app-secrets에서)
kubectl --context p2-3 -n p2-3 run rag-eval-cmp --restart=Never --image=python:3.12-slim \
  --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"rag-eval-cmp","image":"python:3.12-slim","command":["sleep","14400"],"env":[{"name":"INTERNAL_API_TOKEN","valueFrom":{"secretKeyRef":{"name":"app-secrets","key":"INTERNAL_API_TOKEN"}}}],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},"resources":{"requests":{"cpu":"50m","memory":"64Mi"},"limits":{"cpu":"200m","memory":"128Mi"}}}]}}'
kubectl --context p2-3 -n p2-3 wait --for=condition=Ready pod/rag-eval-cmp --timeout=120s

# 2) 비교 pod 안에서 두 서비스 상태 확인 (RAG는 people 200, llm gpt-6-sol)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- python3 -c "import urllib.request as u; print(u.urlopen('http://jeve-rag:8100/health').read()[:300]); print(u.urlopen('http://jeve-search-agent:8000/health').read()[:300])"

# 3) 실행기와 질문을 넣고 pod 안에서 백그라운드로 실행. run1이 끝나면 run2, run3으로 같은 줄을 다시
kubectl --context p2-3 -n p2-3 cp compare rag-eval-cmp:/tmp/compare
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "cd /tmp/compare && mkdir -p results && nohup python3 run.py questions_only.jsonl --parallel --out results/run1 > results/run1.log 2>&1 &"

# 진행 확인. 끝나면 마지막 줄이 서비스별 시간 요약(JSON)
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- tail -n 3 /tmp/compare/results/run1.log

# 4) 세 회가 다 끝나면 결과 가져오고 pod 지움. 재시작 수가 0)과 같은지 확인
kubectl --context p2-3 -n p2-3 cp rag-eval-cmp:/tmp/compare/results compare/results
kubectl --context p2-3 -n p2-3 delete pod rag-eval-cmp
kubectl --context p2-3 -n p2-3 get pod -l 'app in (jeve-rag,jeve-search-agent)'
```

시간을 어떻게 재나

- 잰 시간은 비교 pod가 요청을 보내고 응답을 다 받을 때까지. 사용자가 기다리는 시간과 같음. 클러스터 안 통신은 몇 ms라 무시
- 맨 앞 질문 1개는 시간에서 뺌(콜드 스타트, 응답은 채점에 씀). 두 서비스가 모두 정상 응답한 질문끼리만 중앙값과 p95를 냄 (`meta.json`)
- RAG는 응답에 단계별 시간(`timings`: 질문 분석, 검색, 후보 판단)도 있어 어디서 시간이 드는지 나눠 볼 수 있음

실행할 때 적어 둘 것 (결과 표에 같이 씀)

- 실행 시각. 세 회는 비슷한 시간대에 (OpenAI 응답 속도가 시간대마다 다름)
- 검토 대기 카드 수 (미확정 카드가 많을수록 우리 쪽 그래프가 불리)
- 두 서비스 재시작 수가 실행 전후로 같은지. 실행 중에 재시작했으면 그 회는 시간이 틀어지므로 다시 돌림
- 실행 중 다른 작업이 같은 OpenAI 키를 많이 쓰지 않게 팀에 미리 알림. 한도(429)에 걸리면 RAG는 기다렸다 다시 부르므로 시간이 늘어남
- 두 서비스 모두 실행 당일 날짜로 '지금', '최근', '내년'을 해석함. 정답 기준일(2026-12-01)과 실행일이 다르면 정답을 실행일로 다시 계산해 바뀌는 문항이 없는지 확인. RAG만 `RAG_TODAY`로 고정하면 두 서비스 날짜가 어긋나므로 고정하지 않음
- `results/`는 커밋하지 않음 (응답에 이름이 들어 있음)
- 새 실행과 재시도는 각각 새 `--out` 경로를 사용. 이전 응답이나 `meta.json`이 있으면 해당 경로에 다시 쓰지 않음.

## 채점 (로컬)

```bash
# 변환이 실패하면(시간 초과, 오류, 형식이 다른 응답, 빠진 질문, 문장이 다른 질문) 멈추고 질문 ID를 알려 줌. && 로 이어 실패하면 채점도 안 돎
# 그 질문만 다시 돌린 폴더는 뒤에 붙임: python3 compare/to_predictions.py compare/results/run1 compare/results/run1_retry
python3 compare/to_predictions.py compare/results/run1 && \
  python3 n_data/after/search_eval/score.py compare/results/run1/agent_predictions.jsonl n_data/after/search_eval_50/questions.jsonl && \
  python3 n_data/after/search_eval/score.py compare/results/run1/rag_predictions.jsonl n_data/after/search_eval_50/questions.jsonl
```

- 우리 방식이 되묻기나 안내(`status: end`)로 끝난 질문은 빼지 않고 "답 없음"으로 채점
- 단계(L1~L7)별 F1을 먼저 보고 전체 Macro F1은 그다음. 단계마다 유리한 쪽이 다름 (양식 3장). 3회 평균만 표에 적음 (양식 8장)
- 시간은 `meta.json`의 중앙값과 p95 (맨 앞 질문 1개는 빼고 셈)

# 검색 비교 (우리 검색 방식 vs 현업 검색 방식)

같은 질문 50개로 우리 검색 방식(검색 에이전트 `jeve-search-agent`)과 현업 검색 방식(`jeve-rag`)을 부르고 응답과 시간을 모은다. 범위는 **자연어 질문 → 사람 목록**까지. Spring은 거치지 않는다(RDS `search` 질문 기록이 섞이지 않게).

| 파일 | 내용 |
|---|---|
| `질문_생성양식.md` | 질문을 만든 규칙. 사람 말투, 사전 별칭, 옆 키 오타 2%, 단계 L1~L7과 칸, 고르게 나누는 축, 정답 기준(실제 고객사), 검증 두 가지, 평가 규칙(3회 평균) |
| `questions_only.jsonl` | 질문 50개 (`id` R01~R50, `question`만). 정답은 올리지 않음 |
| `run.py` | 질문마다 두 서비스를 번갈아 부르고 `results/<폴더>/agent_responses.jsonl`, `rag_responses.jsonl`, `meta.json`(시간 중앙값, p95) 저장. 표준 라이브러리만 씀 |
| `to_predictions.py` | 응답을 채점기 예측 꼴로 바꿈 (로컬에서) |

검증셋은 이 50문항으로 통일함(12-07). 질문과 정답은 정규화 파트 `n_data/scripts/search_eval_50.py`가 양식대로 만들고(100문항 후보에서 팀원 초안 JevExplore/jeve-graphdb#172의 단계 L1~L7 칸마다 하나), `search_eval_50_check.py`가 따로 짠 코드로 정답을 다시 계산해 검증함. 검색 데이터와 정답 모두 d_raw 200명 기준. 정답 파일과 채점기(`score.py`)는 정규화 파트 로컬에만 둠.

## 클러스터에서 돌리기

`jeve-rag` 적재가 끝난 뒤(`/health`에 `people: 200`), 사용자가 적은 시간에. 두 서비스가 운영 OpenAI 키를 같이 씀.

```bash
# 1) 비교 pod (limits 200m / 128Mi, 토큰은 app-secrets에서)
kubectl --context p2-3 -n p2-3 run rag-eval-cmp --restart=Never --image=python:3.12-slim \
  --overrides='{"spec":{"containers":[{"name":"rag-eval-cmp","image":"python:3.12-slim","command":["sleep","7200"],"env":[{"name":"INTERNAL_API_TOKEN","valueFrom":{"secretKeyRef":{"name":"app-secrets","key":"INTERNAL_API_TOKEN"}}}],"resources":{"requests":{"cpu":"50m","memory":"64Mi"},"limits":{"cpu":"200m","memory":"128Mi"}}}]}}'
kubectl --context p2-3 -n p2-3 wait --for=condition=Ready pod/rag-eval-cmp --timeout=120s

# 2) 실행기와 질문 넣고 실행 (질문 50개 × 두 서비스, 30분 안팎). 3회 돌리므로 --out을 run1, run2, run3으로
kubectl --context p2-3 -n p2-3 cp compare rag-eval-cmp:/tmp/compare
kubectl --context p2-3 -n p2-3 exec rag-eval-cmp -- sh -c "cd /tmp/compare && python3 run.py questions_only.jsonl --out results/run1"

# 3) 결과 가져오고 pod 지움
kubectl --context p2-3 -n p2-3 cp rag-eval-cmp:/tmp/compare/results/run1 compare/results/run1
kubectl --context p2-3 -n p2-3 delete pod rag-eval-cmp
```

- 두 서비스 모두 실행 당일 날짜로 '지금', '최근', '내년'을 해석함 (RAG는 프롬프트에 한국 시간 오늘, 검색 에이전트도 당일). 정답 기준일(2026-12-01)과 실행일이 다르면 정답을 실행일로 다시 계산해 바뀌는 문항이 없는지 확인. RAG만 `RAG_TODAY`로 고정하면 두 서비스 날짜가 어긋나므로 고정하지 않음
- 실행 직전에 검토 대기 카드 수를 적어 둠 (결과 표에 같이 씀. 미확정 카드가 많을수록 우리 쪽 그래프가 불리)
- `results/`는 커밋하지 않음 (응답에 이름이 들어 있음)

## 채점 (로컬)

```bash
python3 compare/to_predictions.py compare/results/run1
# 시간 초과, 오류, 형식이 다른 응답, 빠진 질문(중간에 끊김), 문장이 다른 질문이 있으면 멈추고 질문 ID를 알려 줌. 그 질문만 다시 돌린 폴더를 뒤에 붙임
# python3 compare/to_predictions.py compare/results/run1 compare/results/run1_retry
python3 n_data/after/search_eval/score.py compare/results/run1/agent_predictions.jsonl n_data/after/search_eval_50/questions.jsonl
python3 n_data/after/search_eval/score.py compare/results/run1/rag_predictions.jsonl n_data/after/search_eval_50/questions.jsonl
```

- 우리 방식이 되묻기나 안내(`status: end`)로 끝난 질문은 빼지 않고 "답 없음"으로 채점
- 단계(L1~L7)별 F1을 먼저 보고 전체 Macro F1은 그다음. 단계마다 유리한 쪽이 다름 (양식 3장). 3회 평균만 표에 적음 (양식 8장)
- 시간은 `meta.json`의 중앙값과 p95 (맨 앞 질문 1개는 빼고 셈)

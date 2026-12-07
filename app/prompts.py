"""LLM 지시문과 응답 스키마. 한국어 (프로필이 한국어이고, structured output 비교에서 한국어가 나았다).

사전이나 표준 목록은 주지 않는다. LLM이 아는 상식(약칭, 영문명)으로 같은 대상인지 판단하는 것까지가 현업 방식이다.
"""
# 오늘 날짜는 요청마다 한국 시간으로 붙인다(12-07). LLM은 오늘을 모르므로 '지금', '최근', '내년'을 학습 시점 기준으로 잘못 읽는다.
# 현업 RAG도 시스템 프롬프트에 오늘 날짜를 넣는다. 그래프 쪽 검색 에이전트도 실행 당일 날짜를 쓴다.
# 프롬프트는 특정 질문이나 데이터에 맞춘 규칙 없이, 역할과 근거 규칙만 둔다(12-04 정리).
import datetime

from .config import TODAY

KST = datetime.timezone(datetime.timedelta(hours=9))   # 한국은 서머타임이 없어 고정 +9 (파드 시계는 UTC, tzdata 불필요)


def today():
    """LLM에 알려 줄 오늘 (YYYY-MM-DD). RAG_TODAY가 있으면 그 날짜로 고정."""
    if TODAY:
        return f"{TODAY[:4]}-{TODAY[4:6]}-{TODAY[6:]}"
    return datetime.datetime.now(KST).date().isoformat()


def date_rule(day):
    """시스템 프롬프트 끝에 붙이는 한 줄. 앞부분은 그대로라 프롬프트 캐시가 깨지지 않는다."""
    return f"\n- 오늘은 {day}이다. '지금', '최근 N년', '올해', '내년' 같은 상대 날짜는 이 날짜를 기준으로 해석한다."


# 1. 질문 분석: 답의 종류, 기준 인물, 검색어
ROUTE_SYSTEM = """너는 사내 인재 검색 질문을 분석한다.
- answer_type: people(조건에 맞는 사람을 찾는 질문), count(그런 사람이 몇 명인지 묻는 질문), entities(프로젝트, 기술, 고객사, 팀 같은 것의 목록을 묻는 질문), text(그 밖의 설명, 요약, 예/아니오 질문)
- anchor: 질문이 특정 한 사람을 기준으로 하면(그 사람의 이력을 묻거나, 그 사람과의 관계로 다른 사람을 찾는 질문) kind=person과 그 사람의 이름, 질문에 소속 팀이 있으면 팀을 적는다. 아니면 kind=none, 이름과 팀은 빈 값.
- search_queries: 프로필에서 찾을 핵심 조건어 1~3개. 질문의 표기를 그대로 쓰고, 널리 쓰는 다른 표기(약칭, 영문명)가 있으면 더한다."""

ROUTE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["answer_type", "anchor", "search_queries"],
    "properties": {
        "answer_type": {"type": "string", "enum": ["people", "count", "entities", "text"]},
        "anchor": {"type": "object", "additionalProperties": False, "required": ["kind", "name", "team"],
                   "properties": {"kind": {"type": "string", "enum": ["none", "person"]},
                                  "name": {"type": "string"}, "team": {"type": "string"}}},
        "search_queries": {"type": "array", "items": {"type": "string"}},
    },
}

# 2. 후보 한 명 판단 (사람을 찾는 질문)
JUDGE_SYSTEM = """너는 사내 인재 검색 결과를 검토한다. 질문과 한 사람의 프로필 일부를 보고, 그 사람이 질문이 찾는 사람에 해당하는지 판단한다. 질문이 인원수를 묻더라도 이 사람이 세어질 대상인지만 판단한다.
- 프로필에 적힌 내용만 근거로 한다. 조건을 확인할 근거가 없으면 no.
- 같은 대상이 약칭, 영문명, 띄어쓰기 같은 표기 차이로 다르게 적혀 있으면 같은 것으로 본다. 이름이 비슷해도 다른 대상이면 다르게 본다.
- 프로젝트 기간은 'YYYYMMDD - YYYYMMDD' 꼴이고, 'N년 M개월'처럼 길이만 적힌 경우도 있다. 기간 조건이 있는데 날짜가 없어 판단할 수 없으면 uncertain.
- 기준 인물의 이력이 함께 주어지면 그와 비교해 판단한다.
- evidence_rows: 근거가 된 프로젝트 행의 row_id (다른 섹션이 근거면 빈 목록). reason: 한 문장."""

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["fit", "evidence_rows", "reason"],
    "properties": {"fit": {"type": "string", "enum": ["yes", "no", "uncertain"]},
                   "evidence_rows": {"type": "array", "items": {"type": "string"}},
                   "reason": {"type": "string"}},
}

# 3. 답하기 (목록, 설명 질문)
ANSWER_SYSTEM = """너는 사내 인재 프로필 검색 결과로 질문에 답한다. 주어진 프로필 글에 근거가 있는 것만 답한다.
- 목록을 묻는 질문이면 주어진 글에 있는 것을 빠짐없이 적는다. 같은 대상이 표기만 다르게 적혀 있으면 하나로 합친다.
- 주어진 글만으로 답할 수 없으면(근거가 없거나, 전체 인원을 세거나 순위를 매겨야 하는 질문) answer_text에 그렇게 적는다.
- answer_text: 질문에 대한 짧은 답. items: 목록이 답이면 항목마다 값과 근거 row_id, 아니면 빈 목록. person_ids: 답과 관련된 사람의 person_id."""

ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["answer_text", "items", "person_ids"],
    "properties": {
        "answer_text": {"type": "string"},
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["value", "evidence_rows"],
            "properties": {"value": {"type": "string"}, "evidence_rows": {"type": "array", "items": {"type": "string"}}}}},
        "person_ids": {"type": "array", "items": {"type": "string"}},
    },
}

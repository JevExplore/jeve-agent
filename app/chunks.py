"""사람 한 명의 raw JSON → 프로필 섹션 덩어리 (README 5-2).

원천 글자는 고치지 않는다. JSON을 사람이 보는 표 꼴 글로 펼치기만 한다 (데이터 파일은 바꾸지 않음).
머리말에는 이름을 넣지 않고 person_id만 넣는다. 이름은 프로필 요약 덩어리 본문에만 있다 (외부로 나가는 개인정보를 줄임).
"""
import datetime
import hashlib
import json
import re

from .config import AS_OF, MAX_CHUNK_CHARS

PERIOD = re.compile(r"(\d{8})\s*-\s*(\d{8})")
# 덩어리를 나누는 규칙을 바꾸면 올린다. 적재 키에 들어가서 같은 원천이어도 다시 적재된다
CHUNK_VERSION = "1"


def years_before(date8, years):
    d = datetime.date(int(date8[:4]), int(date8[4:6]), int(date8[6:]))
    return d.replace(year=d.year - years).strftime("%Y%m%d")


RECENT, MIDDLE = years_before(AS_OF, 5), years_before(AS_OF, 10)
BUCKETS = ("최근 5년", "5~10년 전", "10년 이전")


def cell(value):
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text.replace("|", "/")).strip()


def current_team(profile):
    history = profile.get("career_history") or []
    now = next((h for h in history if h.get("end_date") == "현재"), None)
    return (now or (history[0] if history else {})).get("team_name", "")


def content_hash(profile):
    return hashlib.sha256(json.dumps(profile, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def project_bucket(rows):
    """행마다 구간. 기간이 'N년 M개월'뿐인 행은 과거순으로 바로 앞 행의 구간을 따른다 (앞 행이 없으면 다음 행)."""
    ends = [(PERIOD.search(r.get("period") or "") or [None, None, None])[2] for r in rows]
    filled, last = [], None
    for end in ends:
        last = end or last
        filled.append(last)
    nxt = next((e for e in ends if e), AS_OF)
    filled = [e or nxt for e in filled]
    return ["최근 5년" if e >= RECENT else "5~10년 전" if e >= MIDDLE else "10년 이전" for e in filled]


def project_text(rows):
    head = "| row_id | 프로젝트 | 고객사 | 도메인 | 역할 | 기술 | 기간 | 주요성과 |\n|---|---|---|---|---|---|---|---|"
    lines = [f"| {r['row_id']} | {cell(r.get('project_name'))} | {cell(r.get('client'))} | {cell(r.get('domain'))} | "
             f"{cell(r.get('role'))} | {cell(r.get('tech'))} | {cell(r.get('period'))} | {cell(r.get('achievement'))} |"
             for r in rows]
    return head + "\n" + "\n".join(lines)


def person_chunks(profile):
    """→ 덩어리 목록. 덩어리: chunk_id, person_id, section, part, header, text, row_ids, period_from, period_to."""
    pid, team = profile["person_id"], current_team(profile)
    chunks = []

    def add(section, part, body, row_ids=(), period=(None, None)):
        label = section + (f", {part}" if part else "")
        header = f"[{pid}, {team}, {label}]"
        chunks.append(dict(chunk_id=f"{pid}#{len(chunks) + 1}", person_id=pid, section=section, part=part or "",
                           header=header, text=header + "\n" + body, row_ids=list(row_ids),
                           period_from=period[0], period_to=period[1]))

    jobs = "\n".join(f"- 직무 {cell(j.get('job'))} ({cell(j.get('job_grade'))}), 스킬셋 {cell(j.get('skillset'))} "
                     f"{cell(j.get('skillset_level'))}, 직무 경력 {cell(j.get('job_career'))}"
                     for j in profile.get("job_profile") or [])
    add("프로필 요약", "", f"이름: {profile.get('person_name', '')}\n현재 팀: {team}\n"
        f"입사(경력 시작): {profile.get('start_year', '')}, 회사 입사: {profile.get('ax_start_year', '')}\n"
        f"{jobs}\n핵심역량:\n{profile.get('core_competency') or '-'}")

    history = "\n".join(f"- {cell(h.get('team_name'))} | {h.get('start_date', '')} ~ {h.get('end_date', '')} | "
                        f"{(h.get('context') or '').strip()}" for h in profile.get("career_history") or [])
    add("경력", "", history or "-")

    rows = profile.get("project") or []
    buckets = project_bucket(rows)
    for bucket in BUCKETS:
        part_rows = [r for r, b in zip(rows, buckets) if b == bucket]
        if not part_rows:
            continue
        groups, current = [], []
        for r in part_rows:   # 너무 길면 행 단위로 나눈다
            if current and len(project_text(current + [r])) > MAX_CHUNK_CHARS:
                groups.append(current)
                current = []
            current.append(r)
        groups.append(current)
        for i, group in enumerate(groups, 1):
            dates = [m.groups() for m in (PERIOD.search(r.get("period") or "") for r in group) if m]
            span = (min(d[0] for d in dates), max(d[1] for d in dates)) if dates else (None, None)
            part = bucket + (f" {i}/{len(groups)}" if len(groups) > 1 else "")
            add("프로젝트 수행이력", part, project_text(group), [r["row_id"] for r in group], span)

    techs = "\n".join(f"- {cell(t.get('category'))} | {cell(t.get('tech'))} | 숙련도 {cell(t.get('proficiency'))}"
                      for t in profile.get("held_tech") or [])
    certs = "\n".join(f"- {cell(c.get('cert_name'))} ({cell(c.get('issuer'))}, {c.get('acquired_date', '')})"
                      for c in profile.get("certifications") or [])
    add("보유기술과 자격", "", f"보유기술:\n{techs or '-'}\n자격증:\n{certs or '-'}")

    activity = "\n".join(x for x in (profile.get("expert_activities"), profile.get("awards")) if x)
    if activity.strip():
        add("활동과 포상", "", activity)
    return chunks

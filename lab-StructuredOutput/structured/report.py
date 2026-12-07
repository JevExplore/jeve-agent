"""Score Jev-compatible row results and render a comparison of saved runs."""

import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path


CONTRACT_KEYS = ("client_id", "project_id", "pre_hire")
ID_FIELDS = ("tech", "role")
BRANCHES = ("client_project", *ID_FIELDS)


def rate(numerator, denominator):
    return numerator / denominator if denominator else None


def summarize_rows(results, gold):
    """Score each requested row before User2, including pending/error rows in recall denominators."""
    counts = Counter()
    for result in results:
        answer = gold[result["row_id"]]
        counts["rows"] += 1
        for field in ID_FIELDS:
            counts[f"{field}_gold_ids"] += len(set(answer[f"{field}_ids"]))

        if "error" in result:
            counts["errors"] += 1
            continue

        branches = result["branches"]
        cards = [key for key in BRANCHES if branches[key]["issues"]]
        counts["pending_rows"] += bool(cards)
        counts["cards"] += len(cards)
        for key in cards:
            counts[f"{key}_cards"] += 1

        contract = branches["client_project"]
        contract_correct = all(contract[key] == answer[key] for key in CONTRACT_KEYS)
        if not contract["issues"]:
            counts["contract_auto"] += 1
            counts["contract_correct"] += contract_correct
            counts["wrong_contract"] += not contract_correct

        exact = contract_correct
        for field in ID_FIELDS:
            expected = set(answer[f"{field}_ids"])
            confirmed = {item["id"] for item in branches[field]["confirmed"]}
            counts[f"{field}_confirmed_ids"] += len(confirmed)
            counts[f"{field}_correct_ids"] += len(confirmed & expected)
            counts[f"wrong_{field}"] += len(confirmed - expected)
            exact = exact and confirmed == expected

            issues = branches[field]["issues"]
            if issues:
                candidates = {item["id"] for issue in issues for item in issue.get("candidates", [])}
                candidates.update(issue["picked"]["id"] for issue in issues if issue.get("picked"))
                missing = expected - confirmed
                counts[f"{field}_card_missing_ids"] += len(missing)
                counts[f"{field}_card_found_ids"] += len(missing & candidates)

        if not cards:
            counts["auto_rows"] += 1
            counts["auto_correct_rows"] += exact

    fields = (
        "rows", "errors", "pending_rows", "cards", "auto_rows", "auto_correct_rows",
        "client_project_cards", "tech_cards", "role_cards", "contract_auto", "contract_correct",
        "wrong_contract", "wrong_tech", "wrong_role", "tech_gold_ids", "role_gold_ids",
        "tech_confirmed_ids", "role_confirmed_ids", "tech_correct_ids", "role_correct_ids",
        "tech_card_missing_ids", "role_card_missing_ids", "tech_card_found_ids", "role_card_found_ids",
    )
    metrics = {field: counts[field] for field in fields}
    metrics.update(
        auto_coverage=rate(counts["auto_rows"], counts["rows"]),
        auto_exact_precision=rate(counts["auto_correct_rows"], counts["auto_rows"]),
        exact_auto_rate=rate(counts["auto_correct_rows"], counts["rows"]),
        pending_rate=rate(counts["pending_rows"], counts["rows"]),
        contract_precision=rate(counts["contract_correct"], counts["contract_auto"]),
        contract_recall=rate(counts["contract_correct"], counts["rows"]),
        wrong=sum(counts[key] for key in ("wrong_contract", "wrong_tech", "wrong_role")),
    )
    for field in ID_FIELDS:
        metrics[f"{field}_id_precision"] = rate(counts[f"{field}_correct_ids"], counts[f"{field}_confirmed_ids"])
        metrics[f"{field}_id_recall"] = rate(counts[f"{field}_correct_ids"], counts[f"{field}_gold_ids"])
        metrics[f"{field}_card_id_recall"] = rate(
            counts[f"{field}_card_found_ids"], counts[f"{field}_card_missing_ids"]
        )
    return metrics


METRIC_TABLE = (
    ("대상 행", "rows", "count"),
    ("처리 오류 행", "errors", "count"),
    ("자동 확정 행", "auto_rows", "count"),
    ("자동 확정률", "auto_coverage", "percent"),
    ("자동 확정 중 행 일치율", "auto_exact_precision", "percent"),
    ("전체 행 중 자동 확정 및 일치", "exact_auto_rate", "percent"),
    ("오확정 합계", "wrong", "count"),
    ("계약 오확정", "wrong_contract", "count"),
    ("기술 ID 오확정", "wrong_tech", "count"),
    ("역할 ID 오확정", "wrong_role", "count"),
    ("계약 정밀도", "contract_precision", "percent"),
    ("계약 재현율", "contract_recall", "percent"),
    ("기술 ID 정밀도", "tech_id_precision", "percent"),
    ("기술 ID 재현율", "tech_id_recall", "percent"),
    ("역할 ID 정밀도", "role_id_precision", "percent"),
    ("역할 ID 재현율", "role_id_recall", "percent"),
    ("User2 검토 대기 행", "pending_rows", "count"),
    ("User2 검토 대기율", "pending_rate", "percent"),
    ("User2 카드", "cards", "count"),
    ("기술 카드 후보 재현율", "tech_card_id_recall", "percent"),
    ("역할 카드 후보 재현율", "role_card_id_recall", "percent"),
    ("구간 처리 시간(초)", "seconds", "decimal"),
    ("논리 호출 수", "logical_calls", "count"),
    ("관측 API 시도 수", "attempts", "count"),
    ("호출 지연 p50(ms)", "latency_p50_ms", "decimal"),
    ("호출 지연 p95(ms)", "latency_p95_ms", "decimal"),
    ("입력 토큰", "input_tokens", "count"),
    ("출력 토큰", "output_tokens", "count"),
    ("캐시 입력 토큰", "cached_input_tokens", "count"),
    ("캐시 기록 토큰", "cache_write_tokens", "count"),
    ("표준 단가 기준 API 비용(USD)", "cost_usd", "usd"),
)


def confidence_bins(entries, gold, provider):
    """Score selected project, tech and role IDs against the corresponding row gold."""
    bins = defaultdict(lambda: [0, 0, 0.0])
    code_pattern = re.compile(r"([PSR][0-9]+)(?:\s|$)")
    for entry in entries:
        scores = entry.get("question_scores", {})
        for kind, verdict in (entry.get("answers") or {}).items():
            if kind in ("client", "count"):
                continue
            verdict = verdict or {}
            observed = scores.get(kind, {})
            label = observed.get("choice") or verdict.get("choice")
            match = code_pattern.match(label) if isinstance(label, str) else None
            if match is None:
                continue
            code = match[1]
            answer = gold[entry["row_id"]]
            correct = code == answer["project_id"] if code.startswith("P") else code in (
                answer["tech_ids"] if code.startswith("S") else answer["role_ids"]
            )
            signals = ({"jev": verdict.get("probabilities", {}).get(label)} if provider == "jev"
                       else {key: observed.get(key) for key in ("self", "logprob")})
            for signal, score in signals.items():
                if type(score) not in (int, float) or not 0 <= score <= 1:
                    continue
                key = (signal, min(int(score * 10), 9))
                values = bins[key]
                values[0] += 1
                values[1] += int(correct)
                values[2] += score
    records = defaultdict(list)
    for (signal, tenth), (count, correct, total) in sorted(bins.items()):
        records[signal].append({"min": tenth / 10, "count": count, "correct": correct,
                                "accuracy": correct / count, "average_score": total / count})
    return dict(records)


def load_runs(paths):
    files = {}
    for path in map(Path, paths):
        if path.is_file():
            matches = [path]
        elif (path / "lab_summary.json").is_file():
            matches = [path / "lab_summary.json"]
        else:
            matches = sorted(path.glob("*/lab_summary.json"))
        if not matches:
            raise ValueError(f"실험 요약 파일을 찾을 수 없습니다. {path}")
        files.update((file.resolve(), None) for file in matches)
    return [dict(json.loads(file.read_text(encoding="utf-8")), _lab_dir=file.parent) for file in files]


def format_repeats(values, unit):
    measured = [value for value in values if value is not None]
    if not measured:
        return "미측정"
    scale = 100 if unit == "percent" else 1
    mean = statistics.mean(measured) * scale
    digits = 4 if unit == "usd" else 2
    average = f"{mean:,.{digits}f}"
    if len(measured) > 1:
        average += f" ± {statistics.stdev(measured) * scale:,.{digits}f}"
    if unit == "percent":
        average += "%"
    if len(measured) != len(values):
        average += f" ({len(measured)}/{len(values)}회)"
    return average


def repeat_choices(directory, phase):
    if directory is None:
        return None
    path = directory / "requests.jsonl"
    if not path.is_file():
        return None
    choices = {}
    occurrences = Counter()
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["phase"] != phase:
            continue
        for question, answer in (entry["answers"] or {}).items():
            signature = (entry["row_id"], entry["request_sha256"], question)
            occurrences[signature] += 1
            choices[(*signature, occurrences[signature])] = (answer or {}).get("choice")
    return choices


def row_states(directory, phase):
    if directory is None:
        return None
    path = directory / ("phase1_rows.jsonl" if phase == "phase1" else "phase2_growth_rows.jsonl")
    if not path.is_file():
        return None
    states = {}
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            if "error" in row:
                state = "error"
            else:
                has_issues = any(branch["issues"] for branch in row["branches"].values())
                state = "pending" if has_issues else "automatic"
            states[row["row_id"]] = state
    return states


def repeat_stability(runs, phase, read_outcomes=repeat_choices):
    if len(runs) < 2:
        return None
    outcomes = [read_outcomes(run.get("_lab_dir"), phase) for run in runs]
    if any(outcome is None for outcome in outcomes):
        return None
    comparable = set(outcomes[0]).intersection(*outcomes[1:])
    changed = sum(len({outcome[key] for outcome in outcomes}) > 1 for key in comparable)
    return len(comparable), changed


SHARED_SETTINGS = (
    "engine_commit", "dataset_sha256", "base_dictionary_sha256", "cutoff",
    "as_of", "language", "initial_workers", "limit", "pilot", "prompt_versions",
)
REPEAT_SETTINGS = ("signal", "threshold", "register", "reasoning_effort", "logprobs")


def check_shared_settings(runs):
    reference = runs[0]["settings"]
    for key in SHARED_SETTINGS:
        if any(run["settings"].get(key) != reference.get(key) for run in runs[1:]):
            raise ValueError(f"공통 설정 {key} 값이 다릅니다.")


def comparison_markdown(summaries, phase="phase2"):
    comparable = [run for run in summaries
                  if run["mode"] == "live" and run.get("complete", True) and run.get(phase) is not None]
    if not comparable:
        return "이 구간의 실제 API 실행 결과가 없습니다. 무호출과 재생 실행은 흐름 확인용입니다."

    groups = defaultdict(list)
    for run in comparable:
        groups[run["provider"]].append(run)
    check_shared_settings(comparable)
    if len({run[phase]["rows"] for run in comparable}) > 1:
        raise ValueError("평가 행 수가 다른 실행이 있습니다.")
    for provider, runs in groups.items():
        for key in REPEAT_SETTINGS:
            if len({run["settings"].get(key) for run in runs}) > 1:
                raise ValueError(f"{provider} 반복 실행의 {key} 값이 다릅니다.")
        models = {run.get("served_model") or run.get("requested_model") or run.get("model") for run in runs}
        models.discard(None)
        if len(models) > 1:
            raise ValueError(f"{provider} 반복 실행의 모델이 다릅니다.")

    providers = sorted(groups, key=lambda name: (name != "jev", name))
    phase_label = "초기 구간" if phase == "phase1" else "운영 구간"
    header = [f"{provider} ({len(groups[provider])}회)" for provider in providers]
    lines = [
        f"## {phase_label} 정규화 비교",
        "",
        "| 지표 | " + " | ".join(header) + " |",
        "|---|" + "---:|" * len(providers),
    ]
    for label, field, unit in METRIC_TABLE:
        columns = [format_repeats([run[phase].get(field) for run in groups[provider]], unit) for provider in providers]
        lines.append(f"| {label} | " + " | ".join(columns) + " |")

    stability = [repeat_stability(groups[provider], phase) for provider in providers]
    seen = ["미측정" if result is None else f"{result[0]:,}" for result in stability]
    changed = [
        "미측정" if result is None or not result[0] else f"{result[1]:,} ({result[1] / result[0]:.2%})"
        for result in stability
    ]
    lines.append("| 반복에서 공통으로 관측한 질문 | " + " | ".join(seen) + " |")
    lines.append("| 반복에서 선택이 달라진 질문 | " + " | ".join(changed) + " |")

    states = [repeat_stability(groups[provider], phase, row_states) for provider in providers]
    counts = [f"{result[1]:,}/{result[0]:,}" if result is not None else "미측정" for result in states]
    lines.append("| 반복에서 자동 확정, 대기, 오류 상태가 달라진 행 | " + " | ".join(counts) + " |")

    lines += [
        "",
        "반복 실행은 평균과 표본 표준편차를 표시했습니다. 한 번 실행한 지표는 관측값을 표시했습니다.",
        "행 일치는 고객사, 프로젝트, 입사 전 여부와 기술 및 역할 ID 집합이 모두 정답과 같은 경우입니다.",
        "기술과 역할 재현율은 맞게 확정한 ID 수를 전체 평가 행의 정답 ID 수로 나눕니다. 대기와 오류 행도 분모에 들어갑니다.",
        "카드 후보 재현율은 해당 갈래가 검토 대기인 행에서 미확정 정답 ID 중 카드 후보에 담긴 비율입니다.",
        "오확정 합계는 계약 오류 행 수와 기술 및 역할의 오확정 ID 수를 합한 기존 집계 방식입니다.",
        "판단 일관성은 한 판정기의 모든 반복에 공통으로 나온 질문을 비교합니다. 질문 내용과 후보, 동일 질문의 회차는 같고, 응답 없음도 선택 상태로 셉니다.",
    ]
    skipped = len(summaries) - len(comparable)
    if skipped:
        lines.append(f"선택한 구간의 실제 API 실행만 집계했습니다. 그 밖의 실행은 {skipped}개입니다.")
    if any(run[phase].get("confidence_bins") for run in comparable):
        lines += [
            "", "### 확신도 구간별 정답률", "",
            "| 판정기 | 신호 | 점수 구간 | 선택 수 | 평균 점수 | 실제 정답률 |",
            "|---|---|---|---:|---:|---:|",
        ]
        for provider in providers:
            pooled = defaultdict(lambda: [0, 0, 0.0])
            for run in groups[provider]:
                for signal, records in run[phase].get("confidence_bins", {}).items():
                    for item in records:
                        values = pooled[(signal, item["min"])]
                        values[0] += item["count"]
                        values[1] += item["correct"]
                        values[2] += item["count"] * item["average_score"]
            for (signal, lower), (count, correct, total) in sorted(pooled.items()):
                lines.append(f"| {provider} | {signal} | {lower:.1f}–{lower + 0.1:.1f} | "
                             f"{count:,} | {total / count:.1%} | {correct / count:.1%} |")
        lines.append("범위는 선택된 프로젝트, 기술, 역할 ID입니다. 종료, 개수, 중간 고객사 질문은 제외했습니다.")
    if len(providers) < 2:
        lines.append("현재 한 판정기 결과가 있습니다. 두 판정기를 실행하면 대응하는 비교 열이 표시됩니다.")
    return "\n".join(lines)


def choose_threshold(summaries):
    """Find an OpenAI setting with the fewest pending rows under the Jev false-confirmation budget."""
    usable = [run for run in summaries if run.get("phase1") and run["settings"].get("pilot") is None
              and run.get("complete", True) and not run["phase1"]["errors"]
              and (run["mode"] == "live" or run["mode"] == "replay" and run.get("replay_origin_mode") == "live")]
    reference = [run for run in usable if run["provider"] == "jev" and run["mode"] == "live"]
    candidates = [run for run in usable if run["provider"] == "openai"]
    if not reference or not candidates:
        raise ValueError("같은 초기 구간의 Jev 실측과 OpenAI 임계값 후보가 필요합니다.")
    check_shared_settings(reference + candidates)
    if len({run["phase1"]["rows"] for run in reference + candidates}) != 1:
        raise ValueError("초기 평가 행 수가 서로 다릅니다.")
    if len({run["settings"]["register"] for run in candidates}) > 1:
        raise ValueError("행 확정 기준을 비교할 때 OpenAI 사전 등록 기준을 하나로 고정하세요.")
    budget = statistics.mean(run["phase1"]["wrong"] for run in reference)
    groups = defaultdict(list)
    for run in candidates:
        settings = run["settings"]
        key = (run.get("served_model") or run.get("requested_model"), settings["signal"],
               settings["threshold"], settings["register"], settings.get("reasoning_effort"))
        groups[key].append(run["phase1"])
    evaluated = [
        (key, statistics.mean(item["wrong"] for item in metrics),
         statistics.mean(item["pending_rows"] for item in metrics), len(metrics))
        for key, metrics in groups.items()
    ]
    ordered = sorted(evaluated, key=lambda entry: (entry[2], entry[1], -entry[0][2]))
    choice = next((entry for entry in ordered if entry[1] <= budget), None)
    outcome = (
        f"선택은 `{choice[0][0]}`, `--signal {choice[0][1]} --threshold {choice[0][2]}`입니다."
        if choice else "Jev 오확정 수준을 만족한 OpenAI 후보가 없습니다."
    )
    lines = [f"초기 구간의 Jev 오확정 기준은 평균 {budget:.2f}건입니다.", outcome, "",
             "| 모델 | 신호 | 행 확정 기준 | 사전 등록 기준 | 평균 오확정 | 평균 대기 행 | 회차 |",
             "|---|---|---:|---:|---:|---:|---:|"]
    for (model, signal, threshold, register, _), wrong, pending, count in ordered:
        lines.append(f"| {model or '미기록'} | {signal} | {threshold:g} | {register:g} | {wrong:.2f} | {pending:.2f} | {count} |")
    return "\n".join(lines)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="실행 요약 파일, 실행 폴더 또는 반복 실행의 상위 폴더")
    parser.add_argument("--phase", choices=("phase1", "phase2"), default="phase2")
    parser.add_argument("--choose-threshold", action="store_true", help="초기 구간으로 OpenAI 자동 확정 기준 선택")
    args = parser.parse_args(arguments)
    try:
        runs = load_runs(args.paths)
        print(choose_threshold(runs) if args.choose_threshold else comparison_markdown(runs, args.phase))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

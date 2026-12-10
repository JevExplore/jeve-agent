"""Run the pinned Jev normalization engine with a selectable judge."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from collections import defaultdict, deque
from pathlib import Path
from threading import Event, Lock
from unittest.mock import patch

from jev_loop import growth, prompts
from jev_loop.data import load_dictionary, load_env, lookup_key, read_json, subdir
from jev_loop.jev_client import DEFAULT_MODEL as DEFAULT_JEV_MODEL, jev_client_from_env
from jev_loop.project_row import as_of_date
from jev_loop.run import quiet_dry_run, row_types

from . import multi, prompts_ko, rough
from .jev_judge import JEV_RATES, JevJudge, jev_cost
from .judge import (CHOICE_GUIDANCE, DEFAULT_MODEL, SCHEMA_GUIDANCE, JudgeConfigurationError, OpenAIJudge,
                    create_openai_client)
from .report import confidence_bins, summarize_rows


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output"
# 팀 사전 0.3.1: JevE/before/dictionary (이 폴더를 JevE 아래 어디로 옮겨도 위로 올라가며 찾는다)
DEFAULT_START_DICTIONARY = next((p / "before" / "dictionary" for p in ROOT.parents if (p / "before" / "dictionary").is_dir()),
                                ROOT.parent / "before" / "dictionary")
DICTIONARY_FILES = ("client.json", "tech.json", "role.json")
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
LUNA_STANDARD_RATES = {
    "input": 0.10, "cached_input": 0.01, "cache_write": 0.125, "output": 0.50,
    "source": "https://developers.openai.com/api/docs/models/gpt-6-luna", "date": "2026-11-26",
}


def read_jsonl(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def fingerprint(state, questions):
    # Preserve candidate and question order as transmitted. Do not persist the original request body.
    encoded = json.dumps([state, questions], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def file_digest(base, files):
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(str(path.relative_to(base)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def engine_commit():
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


class Replay:
    """Replay exact previously seen requests, keeping repeated observations in order."""

    def __init__(self, directory):
        self.metadata = read_json(directory / "lab_summary.json")
        self.answers = defaultdict(deque)
        for item in read_jsonl(directory / "requests.jsonl"):
            if item["answers"] is not None:
                key = (item["phase"], item["row_id"], item["request_sha256"])
                self.answers[key].append(item)
        self.served_model = self.metadata.get("served_model")

    def take(self, phase, row_id, request_sha):
        match = self.answers[(phase, row_id, request_sha)]
        if not match:
            return None
        return match.popleft()


class RequestLog:
    def __init__(self, judge, replay=None):
        self.judge = judge
        self.replay = replay
        self.entries = []
        self.lock = Lock()
        self.fatal = Event()

    @property
    def served_model(self):
        return getattr(self.judge or self.replay, "served_model", None)

    def for_row(self, row_id, phase):
        return RowJudge(self, row_id, phase)

    def append(self, entry):
        with self.lock:
            self.entries.append(entry)


class RowJudge:
    def __init__(self, log, row_id, phase):
        self.log, self.row_id, self.phase = log, row_id, phase

    @property
    def served_model(self):
        return self.log.served_model

    def __call__(self, state, questions):
        if self.log.fatal.is_set():
            raise JudgeConfigurationError("판정기 설정 오류로 나머지 호출을 중단했습니다.")
        request_sha = fingerprint(state, questions)
        entry = {
            "phase": self.phase,
            "row_id": self.row_id,
            "request_sha256": request_sha,
            "question_ids": list(questions),
            "answers": None,
            "error": None,
        }
        started = time.perf_counter()
        try:
            if self.log.replay is not None:
                replayed = self.log.replay.take(self.phase, self.row_id, request_sha)
                if replayed is None:
                    entry["error"] = "replay_missing"
                    return {question_id: {"choice": None, "probabilities": {}} for question_id in questions}
                entry["answers"] = replayed["answers"]
                entry["question_scores"] = replayed.get("question_scores", {})
                entry["error"] = replayed.get("error")
            else:
                entry["answers"] = self.log.judge(state, questions)
                telemetry = getattr(self.log.judge, "last_call", None)
                if telemetry:
                    entry.update(telemetry)
                elif not any(
                    isinstance(answer, dict) and answer.get("choice") in question["criteria"]
                    for question_id, question in questions.items()
                    for answer in [entry["answers"].get(question_id)]
                ):
                    entry["error"] = "invalid_choice"
            return entry["answers"]
        except JudgeConfigurationError:
            self.log.fatal.set()
            telemetry = getattr(self.log.judge, "last_call", None)
            if telemetry:
                entry.update(telemetry)
            entry["error"] = "configuration"
            raise
        except ValueError as error:
            if str(error) in {f"Jev 요청 실패 (HTTP {status})." for status in (400, 401, 403, 404)}:
                self.log.fatal.set()
                entry["error"] = "configuration"
                raise JudgeConfigurationError("Jev 키, 모델과 API 설정을 확인하세요.") from None
            entry["error"] = type(error).__name__
            raise
        except Exception as error:
            entry["error"] = type(error).__name__
            raise
        finally:
            entry["elapsed_ms"] = (time.perf_counter() - started) * 1000
            self.log.append(entry)


def representative_rows(items, limit, as_of, client_dictionary):
    """Cover raw-data types from the calibration split, then fill to the requested count."""
    selected = []
    seen_types = set()
    for item in items:
        row, profile, _ = item
        kinds = set(row_types(row, profile, as_of, client_dictionary))
        if kinds - seen_types:
            selected.append(item)
            seen_types.update(kinds)
        if len(selected) == limit:
            return selected
    selected_ids = {item[0]["row_id"] for item in selected}
    selected.extend(item for item in items if item[0]["row_id"] not in selected_ids)
    return selected[:limit]


def sample_rows(items, size, seed, as_of, client_dictionary):
    """유형을 먼저 하나씩 덮고, 나머지는 고정 시드로 초기 구간 전체에서 무작위로 채운다 (사람이 앞쪽에 몰리지 않게)."""
    import random
    seen, selected = set(), []
    order = list(items)
    random.Random(seed).shuffle(order)
    for item in order:                       # 유형 덮기도 섞인 순서로 해서 특정 사람에 몰리지 않게
        kinds = set(row_types(item[0], item[1], as_of, client_dictionary))
        if kinds - seen:
            selected.append(item); seen.update(kinds)
    chosen = {item[0]["row_id"] for item in selected}
    selected += [item for item in order if item[0]["row_id"] not in chosen][:max(0, size - len(selected))]
    return sorted(selected[:size], key=lambda item: item[0]["row_id"])


def percentile(values, percent):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def luna_cost(entries):
    rates = LUNA_STANDARD_RATES
    total = 0.0
    for entry in entries:
        if entry.get("model") != DEFAULT_MODEL or entry.get("input_tokens") is None or entry.get("output_tokens") is None:
            return None
        cached = entry.get("cached_input_tokens") or 0
        written = entry.get("cache_write_tokens") or 0
        standard = entry["input_tokens"] - cached - written
        if standard < 0:
            return None
        total += standard * rates["input"] + cached * rates["cached_input"] + written * rates["cache_write"]
        total += entry["output_tokens"] * rates["output"]
    return total / 1_000_000


def phase_metrics(results, gold, entries, seconds, mode, provider, requested_model):
    metrics = summarize_rows(results, gold)
    durations = [entry["elapsed_ms"] for entry in entries]
    metrics.update(seconds=seconds, logical_calls=len(entries),
                   failed_calls=sum(bool(entry["error"]) for entry in entries),
                   replay_misses=sum(entry["error"] == "replay_missing" for entry in entries),
                   latency_p50_ms=percentile(durations, 0.50) if mode == "live" else None,
                   latency_p95_ms=percentile(durations, 0.95) if mode == "live" else None)
    for key in ("input_tokens", "output_tokens", "cached_input_tokens", "cache_write_tokens", "attempts"):
        values = [entry.get(key) for entry in entries]
        metrics[key] = sum(values) if values and all(value is not None for value in values) else None
    metrics["confidence_bins"] = confidence_bins(entries, gold, provider)
    if mode == "live" and provider == "openai" and requested_model == DEFAULT_MODEL and entries:
        metrics["cost_usd"] = luna_cost(entries)
    if mode == "live" and provider == "jev" and entries:
        metrics["cost_usd"] = jev_cost(entries)      # 입력 토큰만 과금 (JEV_RATES)
    return metrics


def run_experiment(args, run_id, config, settings, groups):
    directory = OUTPUT / run_id
    directory.mkdir(parents=True, exist_ok=False)
    early, late = groups
    mode = "replay" if args.replay else "dry-run" if args.dry_run else "live"
    recorder = RequestLog(config, Replay(args.replay) if args.replay else None)
    default_model = args.model if args.provider == "openai" else os.getenv("JEV_MODEL") or DEFAULT_JEV_MODEL
    model = getattr(config, "model", default_model)
    run_started = time.perf_counter()
    summary = {"provider": args.provider, "mode": mode, "run_id": run_id, "settings": settings,
               "requested_model": model, "served_model": None, "phase1": None, "phase2": None,
               "complete": False}
    if args.provider == "openai" and model == DEFAULT_MODEL:
        summary["pricing"] = LUNA_STANDARD_RATES
    if args.provider == "jev":
        summary["pricing"] = JEV_RATES
    if recorder.replay:
        source = recorder.replay.metadata
        summary["replay_origin_mode"] = source.get("replay_origin_mode", source["mode"])
    results_by_phase = {}
    elapsed = {}
    early_ids = {row["row_id"] for row, _, _ in early}

    def normalize(row, profile, resources, _, as_of):
        phase = "phase1" if row["row_id"] in early_ids else "phase2"
        try:
            return growth.normalize_project_row(
                row, profile, resources, recorder.for_row(row["row_id"], phase),
                threshold=args.threshold, as_of=as_of,
            )
        except JudgeConfigurationError:
            raise
        except Exception as error:
            return {"row_id": row["row_id"], "error": type(error).__name__}

    def time_phase(label, method):
        def timed(*positional, **keyword):
            started = time.perf_counter()
            result = method(*positional, **keyword)
            elapsed[label] = time.perf_counter() - started
            results_by_phase[label] = result[0] if label == "phase2" else result
            return result
        return timed

    empty_safe_windows = growth.windows
    try:
        # Reuse the existing dictionary growth, sorting and simulated User2 logic without editing the engine.
        if args.pilot or args.sample:
            resources = growth.load_resources()
            client_dictionary = resources["client_project"]["dictionary"]
            early = (sample_rows(early, args.sample, args.seed, args.as_of, client_dictionary) if args.sample
                     else representative_rows(early, args.pilot, args.as_of, client_dictionary))
            with patch.object(growth, "normalize", normalize):
                time_phase("phase1", growth.run_by_person)(early, resources, config, args.as_of, args.workers)
            growth.write_jsonl(directory / "phase1_rows.jsonl", results_by_phase["phase1"])
        else:
            with (
                patch.object(growth, "normalize", normalize),
                patch.object(growth, "REGISTER", float("inf") if args.no_auto_register else args.register),
                patch.object(growth, "THRESHOLD", args.threshold),
                patch.object(growth, "Dictionaries", typo_aware_dictionaries(growth.Dictionaries, args.typos)),
                patch.object(growth, "load_env", lambda: None),
                patch.object(growth, "read_gold", lambda: args.gold),
                patch.object(growth, "split_rows", lambda _: (early, [] if args.calibration_only else late)),
                patch.object(growth, "jev_client_from_env", lambda: recorder),
                patch.object(growth, "OUTPUT_DIR", OUTPUT),
                patch.object(growth, "run_by_person", time_phase("phase1", growth.run_by_person)),
                patch.object(growth, "run_growth", time_phase("phase2", growth.run_growth)),
                patch.object(growth, "windows", lambda metrics: empty_safe_windows(metrics) if metrics else []),
            ):
                growth.main(["--name", run_id, "--cutoff", str(args.cutoff), "--as-of", args.as_of,
                             "--workers-early", str(args.workers), "--lang", "en"])
        for phase, results in results_by_phase.items():
            if results:
                entries = [entry for entry in recorder.entries if entry["phase"] == phase]
                summary[phase] = phase_metrics(results, args.gold, entries, elapsed[phase], mode, args.provider, model)
        summary["complete"] = not any(entry["error"] == "replay_missing" for entry in recorder.entries)
    finally:
        summary["served_model"] = recorder.served_model
        summary["wall_seconds"] = time.perf_counter() - run_started
        growth.write_jsonl(directory / "requests.jsonl", recorder.entries)
        (directory / "lab_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                    encoding="utf-8")
    return summary


def probability(value):
    number = float(value)
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError("0과 1 사이의 값이어야 합니다.")
    return number


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1 이상의 정수를 입력하세요.")
    return number


def parse_args(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("openai", "jev"), default="openai")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="API를 호출하지 않고 기존 판정 모의 응답을 사용")
    modes.add_argument("--replay", type=Path, help="이전 실행 폴더의 동일 요청 응답을 재생. 누락 요청은 따로 기록")
    samples = parser.add_mutually_exclusive_group()
    samples.add_argument("--limit", type=positive, help="두 구간 각각 앞에서 이만큼 처리")
    samples.add_argument("--pilot", type=positive, help="초기 구간에서 대표 행만 선택해 연결을 확인")
    samples.add_argument("--sample", type=positive, help="초기 구간 표본: 유형을 덮고 고정 시드로 무작위 채움 (반복 가능)")
    parser.add_argument("--seed", type=int, default=20261126, help="--sample 시드")
    parser.add_argument("--lang", choices=("en", "ko"), default="en", help="OpenAI 지시문 언어 (ko: v2.2와 cp4의 한국어 번역)")
    parser.add_argument("--mode", choices=("a", "b", "direct"), default="a",
                        help="a: Jev와 같은 질문 구조, b: 기술과 역할만 칸당 다중선택 (OpenAI), direct: 일반 프롬프팅 P. 스키마 없이 JSON만 요청하고 모델이 직접 확정/사람 확인을 고름 (--threshold 0.5 --no-auto-register)")
    parser.add_argument("--b-prompt", choices=multi.PROMPTS, default="v1",
                        help="B 다중선택 지시문 판 (v2: B 누락을 보고 고친 판, v4: 보기 코드만 받는 B, v5: 그 C)")
    parser.add_argument("--choice-only", action="store_true",
                        help="보기 코드만 받는다 (확신도 칸 없음). 끝내는 보기도 코드로 고르고 확률은 코드 토큰의 로그 확률")
    parser.add_argument("--calibration-only", action="store_true", help="초기 구간과 초기 사전 구축까지만 실행")
    parser.add_argument("--name", required=True, help="output/ 아래 새 실행 이름")
    parser.add_argument("--runs", type=positive, default=1)
    parser.add_argument("--cutoff", type=int, default=2022)
    parser.add_argument("--as-of", default="20261201")
    parser.add_argument("--workers", type=positive, default=12, help="초기 구간의 사람별 동시 처리 수")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--base-dict", type=Path, default=DEFAULT_START_DICTIONARY)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", default="none")
    parser.add_argument("--signal", choices=("self", "logprob"), default="self")
    parser.add_argument("--logprobs", action="store_true", help="선택값 로그 확률도 수집")
    parser.add_argument("--threshold", type=probability, default=0.85)
    parser.add_argument("--register", type=probability, default=0.95)
    parser.add_argument("--no-auto-register", action="store_true",
                        help="판정기 확신도로 사전에 자동 등록하지 않음 (User2 사전 추가만). 틀린 등록이 0인 기준이 없을 때")
    parser.add_argument("--typos", type=Path,
                        help="오타 기록 jsonl (n_data/after/gold/d_raw_typos.jsonl). 주면 User2와 사람 정리는 오타가 든 표기를 "
                             "사전에 넣지 않는다 (승인만). 판정기 자동 등록은 그대로")
    args = parser.parse_args(arguments)
    if not SAFE_NAME.fullmatch(args.name):
        parser.error("--name에는 영문, 숫자, 점, _, -만 쓸 수 있습니다.")
    if args.provider == "jev" and (args.signal != "self" or args.logprobs or args.model is not None):
        parser.error("--signal, --logprobs, --model은 OpenAI 설정입니다. Jev 모델은 환경변수 JEV_MODEL로 설정하세요.")
    if (args.pilot or args.sample) and args.calibration_only:
        parser.error("--pilot, --sample과 --calibration-only는 별도로 실행하세요.")
    if args.b_prompt != "v1" and (args.mode != "b" or args.lang != "ko"):
        parser.error("--b-prompt v2 이상은 --mode b --lang ko에서만 씁니다.")
    if args.choice_only and (args.provider != "openai" or args.signal != "logprob"):
        parser.error("--choice-only는 OpenAI --signal logprob에서만 씁니다.")
    if args.mode == "b" and (args.b_prompt in multi.CHOICE_PROMPTS) != args.choice_only:
        parser.error("--b-prompt v4, v5와 --choice-only는 함께 씁니다.")
    if args.mode == "direct" and (args.provider != "openai" or args.lang != "ko" or args.signal != "self"
                                 or args.choice_only or args.logprobs):
        parser.error("--mode direct는 OpenAI --lang ko --signal self로만 씁니다 (스키마, 로그 확률 없음).")
    if args.provider == "jev" and args.mode != "a":
        parser.error("--mode b는 OpenAI 전용입니다.")
    if args.provider == "jev" and args.lang != "en":
        parser.error("Jev는 채택한 영어 지시문으로만 실행합니다.")
    if args.runs > 1 and (args.replay or args.dry_run or args.pilot):
        parser.error("반복 실측은 전체 또는 --limit 실행에 사용하세요.")
    args.as_of = as_of_date(args.as_of)
    return args


def typo_aware_dictionaries(base, typos_path):
    """오타 판(d_raw): User2는 오타를 승인만 하고 사전에 넣지 않는다(사람 정리도 같다). 판정기 자동 등록은 그대로 둔다.
    오타 기록이 없으면 엔진 그대로."""
    if typos_path is None:
        return base
    typos = {lookup_key(json.loads(line)["typo"]) for line in typos_path.read_text(encoding="utf-8").splitlines() if line.strip()}

    class TypoAwareDictionaries(base):
        def _has_typo(self, text):
            key = lookup_key(text or "")
            return any(typo in key for typo in typos)

        def add_answer(self, kind, text, item_id, source, row_id):
            if self._has_typo(text):
                self.log.append({"kind": kind, "key": lookup_key(text or ""), "id": None, "source": "User2 오타 승인만", "row_id": row_id})
                return
            return super().add_answer(kind, text, item_id, source, row_id)

        def add(self, kind, text, item_id, source, row_id):
            if "정리" in source and self._has_typo(text):      # 사람이 미리 정리하는 표기도 오타는 넣지 않는다
                return
            return super().add(kind, text, item_id, source, row_id)

    return TypoAwareDictionaries


def main(arguments=None):
    args = parse_args(arguments)
    load_env(ROOT / ".env")
    if args.data_dir is not None:
        os.environ["JEVE_DATA_DIR"] = str(args.data_dir.resolve())
    os.environ["JEVE_DICTIONARY_DIR"] = str(args.base_dict.resolve())
    args.model = args.model or os.getenv("OPENAI_MODEL", "").strip() or DEFAULT_MODEL
    prompts.set_language("en")
    if args.lang == "ko":
        prompts_ko.apply(prompts)
        if args.mode == "b" and args.b_prompt in ("v3", "v5"):   # C: 프로젝트 질문까지 OpenAI에 맞춤
            prompts_ko.apply_c(prompts, args.b_prompt)
        if args.mode == "direct":   # P: 고객사, 프로젝트도 흐름에 필요한 말만 쓴 짧은 지시
            prompts_ko.apply_plain(prompts)
    if args.choice_only:
        # 엔진 루프(J2/J3)는 소수 셋째 자리로 반올림한 확률로 확정해 0.9995 이상이 모두 1.0이 된다. Jev(소수 둘째 자리)에는
        # 영향이 없지만 0.999 위 기준을 쓰는 로그 확률 판정에서는 기준이 흐려지므로, 이 프로세스에서만 반올림을 끈다.
        from jev_loop import field_pipeline
        field_pipeline.round = lambda value, digits=None: value
    if args.mode == "direct":  # P: B 구조, 러프 지시문, 답은 프롬프트로만 받은 JSON, 확정 여부는 모델이 고름
        from jev_loop import project_row
        project_row.normalize_field = multi.make_normalize_field("self", "plain")
    if args.mode == "b":     # 기술, 역할 칸만 다중선택으로 (엔진 파일은 그대로, 이 프로세스에서만 바꿔 끼움)
        from jev_loop import project_row
        project_row.normalize_field = multi.make_normalize_field(args.signal, args.b_prompt)

    dictionary = subdir("dictionary")
    files = [dictionary / name for name in DICTIONARY_FILES]
    if any(not path.is_file() or not load_dictionary(path) for path in files):
        raise SystemExit("시작 사전 client.json, tech.json, role.json의 경로와 내용을 확인하세요.")
    raw, master, gold_file = subdir("raw"), subdir("master"), subdir("gold") / "gold_rows.jsonl"
    early, late = growth.split_rows(args.cutoff)
    if not early or not late:
        raise SystemExit("초기 구간과 운영 구간이 있는 n_data 경로를 지정하세요.")
    if args.limit:
        early, late = early[:args.limit], late[:args.limit]
    # This file is only used for evaluation and the existing simulated User2 feedback.
    args.gold = growth.read_gold()
    settings = {
        "cutoff": args.cutoff, "as_of": args.as_of, "language": args.lang, "initial_workers": args.workers,
        "sample": args.sample, "seed": args.seed if args.sample else None, "mode": args.mode,
        "b_prompt": args.b_prompt if args.mode == "b" else "plain" if args.mode == "direct" else None,
        "schema": "none (prompt JSON, decision)" if args.mode == "direct" else "choice" if args.choice_only else "choice+confidence",
        "typos": str(args.typos) if args.typos else None,
        "transport_prompt": "Korean translation of en v2.2/cp4 (structured/prompts_ko.py)" if args.lang == "ko" else "en v2.2/cp4",
        "prompt_versions": [prompts.field_version(), prompts.client_project_version()],
        "base_dictionary_sha256": file_digest(dictionary, files),
        "dataset_sha256": [file_digest(raw, raw.glob("V*.json")),
                           file_digest(master, master.glob("*.json")),
                           file_digest(gold_file.parent, [gold_file])],
        "engine_commit": engine_commit(), "limit": args.limit, "pilot": args.pilot,
        "calibration_only": args.calibration_only,
        "signal": args.signal if args.provider == "openai" else "jev",
        "threshold": args.threshold, "register": "off" if args.no_auto_register else args.register,
        "reasoning_effort": args.reasoning_effort if args.provider == "openai" else None,
        "logprobs": (args.logprobs or args.signal == "logprob") if args.provider == "openai" else None,
    }
    if args.replay:
        archived = read_json(args.replay / "lab_summary.json")
        required = ("cutoff", "as_of", "prompt_versions", "base_dictionary_sha256", "dataset_sha256",
                    "engine_commit", "limit", "pilot", "signal", "sample", "seed", "language")
        if archived["provider"] != args.provider or any(settings[key] != archived["settings"].get(key) for key in required):
            raise SystemExit("재생할 실행의 판정기, 사전, 데이터와 표본 설정이 현재 조건과 다릅니다.")
        if archived["settings"].get("calibration_only") and not args.calibration_only:
            raise SystemExit("초기 판정만 기록한 실행은 --calibration-only로 재생하세요.")
        args.model = archived.get("requested_model")

    for run in range(1, args.runs + 1):
        run_id = f"{args.name}-r{run}" if args.runs > 1 else args.name
        if (OUTPUT / run_id).exists():
            raise SystemExit(f"이미 있는 실행 이름입니다: {run_id}")
        try:
            if args.replay:
                judge = None
            elif args.dry_run:
                judge = quiet_dry_run
            elif args.provider == "jev":
                judge = JevJudge()      # 엔진 jev_client와 같은 요청, usage 기록
            elif args.mode == "direct":
                client = create_openai_client()
                judge = multi.RoutingJudge(rough.RoughChoiceJudge(client, args.model), rough.RoughMultiJudge(client, args.model))
            else:
                client = create_openai_client()
                if args.choice_only:
                    guidance = prompts_ko.CHOICE_GUIDANCE if args.lang == "ko" else CHOICE_GUIDANCE
                else:
                    guidance = prompts_ko.SCHEMA_GUIDANCE if args.lang == "ko" else SCHEMA_GUIDANCE
                judge = OpenAIJudge(client, args.model, signal=args.signal,
                                    logprobs=args.logprobs or args.signal == "logprob",
                                    reasoning_effort=args.reasoning_effort, guidance=guidance,
                                    choice_only=args.choice_only)
                if args.mode == "b":
                    judge = multi.RoutingJudge(judge, multi.MultiJudge(client, args.model, signal=args.signal,
                                                                       choice_only=args.choice_only))
            summary = run_experiment(args, run_id, judge, settings, (early, late))
        except (JudgeConfigurationError, ValueError) as error:
            raise SystemExit(str(error)) from None
        print(f"{run_id}: {summary['mode']}, output/{run_id}/lab_summary.json")
        if not summary["complete"]:
            print("캐시에 없는 질문이 있어 재생 결과를 임계값 비교에 쓸 수 없습니다.")
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

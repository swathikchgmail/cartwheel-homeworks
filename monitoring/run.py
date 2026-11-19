"""Monitor one failure mode: fetch traces, sample them, and run the frozen judge.

    uv run python -m monitoring.run --period before
    uv run python -m monitoring.run --last-hours 24 --yes

A period run reads a fixed window from ``monitoring/config.json`` and must
contain every monitoring scenario exactly once. A ``--last-hours`` run groups
the recent traces by ``meta.session_id``. The judge sees only the normalized
conversation text that Homework 5 used: ordered turns and tool evidence, with
no labels, annotations, or scenario metadata.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from monitoring.report import history_record, upsert_history, write_chart
from monitoring.sample import DEFAULT_RISK_GROUPS, select_traces

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "monitoring" / "config.json"
HISTORY_PATH = ROOT / "monitoring" / "history.jsonl"
CHART_PATH = ROOT / "monitoring" / "prevalence.svg"
SCENARIOS_PATH = ROOT / "scenarios" / "monitoring_scenarios.jsonl"
OUTPUT_DIR = ROOT / "monitoring" / "output"
SEED = 7


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_period(config: dict[str, Any], label: str) -> dict[str, Any]:
    """Return one configured period with parsed UTC bounds."""
    for period in config["periods"]:
        if period["label"] == label:
            return {"label": label, "from": _parse_time(period["from"]), "to": _parse_time(period["to"])}
    raise ValueError(f"no period labelled {label!r} in the config")


def risk_groups_from_config(config: dict[str, Any]) -> dict[str, Callable[[dict[str, Any]], bool]]:
    """Map the configured risk group names to the predicates in sample.py."""
    unknown = [name for name in config["risk_groups"] if name not in DEFAULT_RISK_GROUPS]
    if unknown:
        raise ValueError(f"unknown risk group(s): {', '.join(unknown)}")
    return {name: DEFAULT_RISK_GROUPS[name] for name in config["risk_groups"]}


def fetch_traces(start: datetime, end: datetime, client: Any | None = None) -> list[dict[str, Any]]:
    """Fetch and normalize every Langfuse trace in [start, end]."""
    from langfuse import Langfuse

    from analysis.helpers.normalization import normalize_trace

    lf = client or Langfuse()
    summaries: list[Any] = []
    page = 1
    while True:
        response = lf.api.trace.list(from_timestamp=start, to_timestamp=end, page=page, limit=100)
        batch = list(response.data or [])
        summaries.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    # The list call omits observations and tool results, so fetch each trace.
    return [normalize_trace(lf.api.trace.get(summary.id)) for summary in summaries]


def _conversation(group_id: str, ordered: list[dict[str, Any]]) -> dict[str, Any]:
    messages = [message for trace in ordered for message in trace["trace"]]
    return {
        "id": ordered[-1]["id"],
        "group": group_id,
        "trace_ids": [trace["id"] for trace in ordered],
        "sessions": sorted({t["meta"]["session_id"] for t in ordered if t["meta"].get("session_id")}),
        "models": sorted({model for trace in ordered for model in trace["models"]}),
        "tools": sorted({str(m["name"]) for m in messages if m.get("role") == "tool_call" and m.get("name")}),
        "turn_count": sum(message.get("role") == "user" for message in messages),
        "text": "\n".join(trace["text"] for trace in ordered if trace["text"]),
    }


def build_conversations(traces: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Group normalized traces by ``meta[key]`` into ordered conversation records."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trace in traces:
        group_id = trace["meta"].get(key)
        if group_id:
            groups[group_id].append(trace)
    return [
        _conversation(group_id, sorted(group, key=lambda t: t.get("timestamp") or ""))
        for group_id, group in groups.items()
    ]


def _base_model(name: str) -> str:
    return str(name).rsplit("/", 1)[-1]


def check_models(conversations: list[dict[str, Any]], model: str) -> None:
    """Reject conversations that used another model or recorded none."""
    wrong = sorted(
        c["group"] for c in conversations
        if not c["models"] or any(_base_model(m) != _base_model(model) for m in c["models"])
    )
    if wrong:
        raise ValueError(f"conversations used a different model than {model}: {', '.join(wrong)}")


def validate_period(conversations: list[dict[str, Any]], expected_ids: set[str], model: str) -> None:
    """A period needs every scenario once, from one session, on the configured model."""
    missing = sorted(expected_ids - {c["group"] for c in conversations})
    if missing:
        raise ValueError(f"period is missing scenario ids: {', '.join(missing)}")
    retried = sorted(c["group"] for c in conversations if len(c["sessions"]) > 1)
    if retried:
        raise ValueError(f"scenarios have more than one session (retries): {', '.join(retried)}")
    check_models(conversations, model)


def split_verdicts(plan: dict[str, Any], verdicts: dict[str, int]) -> tuple[dict[str, int], dict[str, int]]:
    """Separate the random sample verdicts from the risk group verdicts."""
    random_verdicts = {t["id"]: verdicts[t["id"]] for t in plan["random"]}
    risk_verdicts = {t["id"]: verdicts[t["id"]] for group in plan["risk_groups"].values() for t in group}
    return random_verdicts, risk_verdicts


def _expected_ids() -> set[str]:
    lines = SCENARIOS_PATH.read_text(encoding="utf-8").splitlines()
    return {json.loads(line)["id"] for line in lines if line.strip()}


def collect(config: dict[str, Any], args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    """Fetch one window and return (window, validated conversations, trace count)."""
    if args.period:
        window = load_period(config, args.period)
        expected = _expected_ids()
        conversations = [c for c in build_conversations(fetch_traces(window["from"], window["to"]), "scenario_id")
                         if c["group"] in expected]
        validate_period(conversations, expected, config["model"])
    else:
        end = datetime.now(timezone.utc)
        window = {"label": f"last-{args.last_hours}h-{end:%Y%m%dT%H%MZ}",
                  "from": end - timedelta(hours=args.last_hours), "to": end}
        conversations = build_conversations(fetch_traces(window["from"], window["to"]), "session_id")
        check_models(conversations, config["model"])
    return window, conversations, sum(len(c["trace_ids"]) for c in conversations)


def save_output(window: dict[str, Any], record: dict[str, Any]) -> Path:
    """Write the local monitoring output for one window (not committed)."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{window['label']}.json"
    payload = {"label": window["label"], "from": window["from"].isoformat(), "to": window["to"].isoformat(), **record}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _summary(conversations: list[dict[str, Any]], trace_count: int, plan: dict[str, Any] | None) -> dict[str, Any]:
    counts: dict[str, Any] = {"traces": trace_count, "conversations": len(conversations)}
    if plan is not None:
        counts["random_sample"] = len(plan["random"])
        counts["risk_sample"] = {name: len(group) for name, group in plan["risk_groups"].items()}
        counts["judge_calls"] = len(plan["to_judge"])
    return counts


def _confirm(assume_yes: bool) -> bool:
    return assume_yes or input("Run the judge on these traces? [y/N] ").strip().lower() == "y"


def record_result(window: dict[str, Any], config: dict[str, Any], counts: dict[str, Any],
                  estimate: dict[str, Any] | None) -> None:
    """Update the period history line and redraw the prevalence chart."""
    history = upsert_history(HISTORY_PATH, history_record(window, config, counts, estimate))
    write_chart(CHART_PATH, history, config["threshold"], config["judge_mode"])


def judge_and_score(config: dict[str, Any], plan: dict[str, Any]) -> tuple[dict[str, int], dict[str, int], dict[str, Any]]:
    """Judge the union once, then estimate prevalence from the random sample only."""
    from monitoring.correct import corrected_mode_prevalence
    from monitoring.run_judges import judge_sample, judge_test_data

    random_verdicts, risk_verdicts = split_verdicts(plan, judge_sample(config["judge_id"], plan["to_judge"]))
    estimate = corrected_mode_prevalence(list(random_verdicts.values()), *judge_test_data(config["judge_id"]))
    return random_verdicts, risk_verdicts, estimate


def run(args: argparse.Namespace) -> int:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    window, conversations, trace_count = collect(config, args)
    if not conversations:
        print(f"{window['label']}: no eligible conversations, judge not called")
        counts = _summary(conversations, 0, None)
        save_output(window, {"counts": counts})
        record_result(window, config, counts, None)
        return 0
    plan = select_traces(conversations, config["random_rate"], risk_groups_from_config(config), seed=SEED)
    counts = _summary(conversations, trace_count, plan)
    print(f"{window['label']}: judge {config['judge_id']}, " + json.dumps(counts))
    if args.dry_run or not _confirm(args.yes):
        print("judge not run")
        return 0
    from monitoring.write_scores import build_score_records, post_scores

    random_verdicts, risk_verdicts, estimate = judge_and_score(config, plan)
    written = post_scores(build_score_records(
        config["judge_mode"], random_verdicts, risk_verdicts, estimate, window["label"]))
    save_output(window, {
        "judge_id": config["judge_id"], "model": config["model"], "counts": counts, "estimate": estimate,
        "conversations": [{k: c[k] for k in ("id", "group", "tools", "turn_count")} for c in conversations],
        "risk_groups": {name: [t["id"] for t in group] for name, group in plan["risk_groups"].items()},
        "random_verdicts": random_verdicts, "risk_verdicts": risk_verdicts,
    })
    record_result(window, config, counts, estimate)
    print(f"random flagged {sum(random_verdicts.values())}/{len(random_verdicts)}, "
          f"risk flagged {sum(risk_verdicts.values())}/{len(risk_verdicts)}, {written} scores written; "
          f"raw {estimate['raw']}, corrected {estimate['corrected']} "
          f"[{estimate['ci_low']}, {estimate['ci_high']}]")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor one failure mode with a frozen judge.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--period", help="a period label from monitoring/config.json")
    which.add_argument("--last-hours", type=int, help="monitor the traces from the last N hours")
    parser.add_argument("--yes", action="store_true", help="run the judge without asking")
    parser.add_argument("--dry-run", action="store_true", help="show the counts and stop before the judge")
    raise SystemExit(run(parser.parse_args()))


if __name__ == "__main__":
    main()

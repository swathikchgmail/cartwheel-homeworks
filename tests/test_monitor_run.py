"""Offline tests for the monitoring run helpers (no Langfuse, no judge)."""

from __future__ import annotations

import pytest

from monitoring.run import (
    build_conversations,
    load_period,
    risk_groups_from_config,
    split_verdicts,
    validate_period,
)

HAIKU = "anthropic/claude-haiku-4-5"


def _trace(tid, ts, scenario, session, messages, model=HAIKU):
    text = "\n".join(f"{m['role']}: {m.get('text', '')}" for m in messages)
    return {
        "id": tid,
        "timestamp": ts,
        "meta": {"scenario_id": scenario, "session_id": session},
        "models": [model],
        "trace": messages,
        "text": text,
    }


def _turn(user, agent, tool=None):
    messages = [{"role": "user", "text": user}]
    if tool:
        messages.append({"role": "tool_call", "name": tool, "arguments": "{}"})
    messages.append({"role": "assistant", "text": agent})
    return messages


def _two_turn_conversation():
    return [
        _trace("t-late", "2026-11-17T19:13:00Z", "s-1", "sess-1", _turn("b", "B", "get_policy")),
        _trace("t-early", "2026-11-17T19:12:00Z", "s-1", "sess-1", _turn("a", "A")),
    ]


def test_build_conversations_uses_the_final_trace_id():
    [conversation] = build_conversations(_two_turn_conversation(), "scenario_id")

    assert conversation["id"] == "t-late"


def test_build_conversations_joins_text_in_time_order():
    [conversation] = build_conversations(_two_turn_conversation(), "scenario_id")

    assert conversation["text"].startswith("user: a\nassistant: A\nuser: b")


def test_build_conversations_records_tools_from_trace_evidence():
    [conversation] = build_conversations(_two_turn_conversation(), "scenario_id")

    assert conversation["tools"] == ["get_policy"]


def test_build_conversations_counts_user_turns():
    [conversation] = build_conversations(_two_turn_conversation(), "scenario_id")

    assert conversation["turn_count"] == 2


def test_build_conversations_groups_by_session_for_last_hours():
    traces = [
        _trace("t1", "2026-11-17T19:12:00Z", None, "sess-1", _turn("a", "A")),
        _trace("t2", "2026-11-17T19:12:30Z", None, "sess-2", _turn("b", "B")),
    ]

    assert len(build_conversations(traces, "session_id")) == 2


def test_validate_period_rejects_a_missing_scenario():
    conversations = build_conversations(_two_turn_conversation(), "scenario_id")

    with pytest.raises(ValueError, match="missing scenario ids: s-2"):
        validate_period(conversations, {"s-1", "s-2"}, "claude-haiku-4-5")


def test_validate_period_rejects_a_retried_scenario():
    traces = [
        _trace("t1", "2026-11-17T19:12:00Z", "s-1", "sess-1", _turn("a", "A")),
        _trace("t2", "2026-11-17T19:15:00Z", "s-1", "sess-2", _turn("a", "A")),
    ]
    conversations = build_conversations(traces, "scenario_id")

    with pytest.raises(ValueError, match="more than one session"):
        validate_period(conversations, {"s-1"}, "claude-haiku-4-5")


def test_validate_period_rejects_a_different_model():
    traces = [_trace("t1", "2026-11-17T19:12:00Z", "s-1", "sess-1", _turn("a", "A"), "gpt-4o-mini")]
    conversations = build_conversations(traces, "scenario_id")

    with pytest.raises(ValueError, match="different model"):
        validate_period(conversations, {"s-1"}, "claude-haiku-4-5")


def test_validate_period_accepts_the_provider_prefixed_model():
    conversations = build_conversations(_two_turn_conversation(), "scenario_id")

    validate_period(conversations, {"s-1"}, "claude-haiku-4-5")


def test_split_verdicts_keeps_random_and_risk_separate():
    a, b, c = {"id": "a"}, {"id": "b"}, {"id": "c"}
    plan = {"random": [a, b], "risk_groups": {"policy_lookup": [b, c]}, "to_judge": [a, b, c]}

    random_verdicts, risk_verdicts = split_verdicts(plan, {"a": 0, "b": 1, "c": 1})

    assert (random_verdicts, risk_verdicts) == ({"a": 0, "b": 1}, {"b": 1, "c": 1})


def test_load_period_rejects_an_unknown_label():
    with pytest.raises(ValueError, match="no period labelled"):
        load_period({"periods": []}, "before")


def _window(label):
    from datetime import datetime, timezone

    start = datetime(2026, 11, 17, 19, 12, tzinfo=timezone.utc)
    return {"label": label, "from": start, "to": start}


CONFIG = {"judge_id": "j-v1", "model": "claude-haiku-4-5", "threshold": 0.15}
COUNTS = {"traces": 90, "conversations": 50, "random_sample": 10, "risk_sample": {"policy_lookup": 18}}
ESTIMATE = {"raw": 0.1, "corrected": 0.0, "ci_low": 0.0, "ci_high": 0.4, "confidence": 0.95,
            "failure_sensitivity": 0.75, "pass_specificity": 0.8621, "n_sample": 10}


def test_history_record_includes_the_estimate_and_counts():
    from monitoring.report import history_record

    record = history_record(_window("after"), CONFIG, COUNTS, ESTIMATE)

    assert (record["conversations"], record["corrected"], record["pass_specificity"]) == (50, 0.0, 0.8621)


def test_history_record_without_an_estimate_records_zero_counts():
    from monitoring.report import history_record

    record = history_record(_window("last-24h"), CONFIG, {"traces": 0, "conversations": 0}, None)

    assert (record["conversations"], "corrected" in record) == (0, False)


def test_upsert_history_replaces_a_rerun_in_place(tmp_path):
    from monitoring.report import history_record, upsert_history

    path = tmp_path / "history.jsonl"
    upsert_history(path, history_record(_window("before"), CONFIG, COUNTS, ESTIMATE))
    upsert_history(path, history_record(_window("after"), CONFIG, COUNTS, ESTIMATE))
    history = upsert_history(path, history_record(_window("before"), CONFIG, COUNTS, {**ESTIMATE, "raw": 0.2}))

    assert [(h["label"], h["raw"]) for h in history] == [("before", 0.2), ("after", 0.1)]


def test_write_chart_skips_history_without_estimates(tmp_path):
    from monitoring.report import history_record, write_chart

    history = [history_record(_window("last-24h"), CONFIG, {"traces": 0, "conversations": 0}, None)]

    assert write_chart(tmp_path / "chart.svg", history, 0.15, "policy_not_cited") is False


def test_write_chart_draws_every_estimate(tmp_path):
    from monitoring.report import history_record, write_chart

    path = tmp_path / "chart.svg"
    history = [history_record(_window(label), CONFIG, COUNTS, ESTIMATE) for label in ("before", "after")]
    write_chart(path, history, 0.15, "policy_not_cited")

    assert ">before<" in path.read_text() and ">after<" in path.read_text()


def test_risk_groups_from_config_rejects_an_unknown_group():
    with pytest.raises(ValueError, match="unknown risk group"):
        risk_groups_from_config({"risk_groups": ["not_a_group"]})

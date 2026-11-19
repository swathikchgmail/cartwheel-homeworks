"""Record one monitoring result: the period history line and the prevalence chart."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from monitoring.chart import prevalence_chart

ESTIMATE_FIELDS = (
    "raw", "corrected", "ci_low", "ci_high", "confidence",
    "failure_sensitivity", "pass_specificity",
)


def history_record(
    window: dict[str, Any], config: dict[str, Any], counts: dict[str, Any], estimate: dict[str, Any] | None
) -> dict[str, Any]:
    """One history line: window, judge, model, counts, and the estimate if any."""
    record: dict[str, Any] = {
        "label": window["label"],
        "from": window["from"].isoformat(),
        "to": window["to"].isoformat(),
        "judge_id": config["judge_id"],
        "model": config["model"],
        "threshold": config["threshold"],
        "traces": counts["traces"],
        "conversations": counts["conversations"],
        "random_sample": counts.get("random_sample", 0),
        "risk_sample": counts.get("risk_sample", {}),
    }
    if estimate is not None:
        record.update({field: estimate[field] for field in ESTIMATE_FIELDS})
    return record


def upsert_history(path: Path, record: dict[str, Any]) -> list[dict[str, Any]]:
    """Replace the line with the same label in place, or append a new one."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    history = [json.loads(line) for line in lines if line.strip()]
    labels = [entry["label"] for entry in history]
    if record["label"] in labels:
        history[labels.index(record["label"])] = record
    else:
        history.append(record)
    path.write_text("".join(json.dumps(entry) + "\n" for entry in history), encoding="utf-8")
    return history


def write_chart(path: Path, history: list[dict[str, Any]], threshold: float, mode: str) -> bool:
    """Chart every history line that has an estimate. Returns False if none does."""
    points = [entry for entry in history if "corrected" in entry]
    if not points:
        return False
    path.write_text(prevalence_chart(points, threshold, mode), encoding="utf-8")
    return True

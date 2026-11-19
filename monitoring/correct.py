"""Bias-corrected failure prevalence for a monitoring period."""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np


def corrected_mode_prevalence(
    sample_preds: Sequence[int],
    test_labels: Sequence[int],
    test_preds: Sequence[int],
    confidence: float = 0.95,
    bootstrap_iterations: int = 20000,
    seed: int | None = 7,
) -> dict[str, Any]:
    """Bias-corrected live prevalence for one mode from sampled verdicts.

    The contract, precisely:

      1. ``raw`` is the uncorrected flag rate: ``mean(sample_preds)``.
      2. Compute the frozen judge's failure sensitivity and pass specificity
         from ``test_labels`` and ``test_preds``. Both use the monitoring
         convention that 1 means a failure is present. Failure sensitivity is
         the flagged fraction of human-labeled failures. Pass specificity is
         the unflagged fraction of human-labeled passes.
      3. Compute the Rogan-Gladen point estimate, then resample the held-out
         records and sampled predictions to obtain a percentile-bootstrap
         interval. Use a seeded NumPy generator so the committed result is
         reproducible.
      4. Resample the monitoring predictions and the paired held-out records
         independently with replacement. Keep their original sample sizes.
         Discard a draw if the correction cannot be computed. Clamp each
         retained estimate to [0, 1], then take the percentile interval.
         Raise ``ValueError`` if no replicate is valid.

    Args:
        sample_preds: the judge's 0/1 verdicts over the UNIFORM BASE sample
            only (never the risk strata; they are biased toward failure by
            design).
        test_labels: human labels for the frozen Homework 5 judge's test
            split.
        test_preds: the frozen judge's predictions on that test split.
        confidence: interval confidence level.
        bootstrap_iterations: number of percentile-bootstrap replicates.
        seed: numpy seed for a reproducible interval; None leaves the RNG
            untouched.

    Returns:
        {"raw", "corrected", "ci_low", "ci_high", "confidence",
         "failure_sensitivity", "pass_specificity", "n_sample"}
        with "corrected" clamped to [0, 1] and rates rounded to 4 places.

    Raises:
        ValueError: if an input is empty, the held-out inputs have different
            lengths, a value is not 0 or 1, a class is absent, the judge is
            missing a usable correction, or no bootstrap replicate is valid.
    """
    ### YOUR CODE HERE (hw7)
    sample, labels, preds = _validated(sample_preds, test_labels, test_preds)
    sensitivity = preds[labels == 1].mean()
    specificity = 1 - preds[labels == 0].mean()
    raw = sample.mean()
    corrected = _rogan_gladen(raw, sensitivity, specificity)
    if corrected is None:
        raise ValueError("the judge has no usable correction (sensitivity + specificity <= 1)")
    low, high = _bootstrap_interval(sample, labels, preds, confidence, bootstrap_iterations, seed)
    return {
        "raw": round(float(raw), 4),
        "corrected": round(float(np.clip(corrected, 0, 1)), 4),
        "ci_low": round(low, 4),
        "ci_high": round(high, 4),
        "confidence": confidence,
        "failure_sensitivity": round(float(sensitivity), 4),
        "pass_specificity": round(float(specificity), 4),
        "n_sample": int(sample.size),
    }


def _validated(
    sample_preds: Sequence[int], test_labels: Sequence[int], test_preds: Sequence[int]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Check the inputs and return them as integer arrays."""
    if not sample_preds or not test_labels or not test_preds:
        raise ValueError("sample and test inputs must be nonempty")
    if len(test_labels) != len(test_preds):
        raise ValueError("test labels and predictions differ in length")
    arrays = tuple(np.asarray(values, dtype=int) for values in (sample_preds, test_labels, test_preds))
    if any(not np.isin(array, (0, 1)).all() for array in arrays):
        raise ValueError("every value must be 0 or 1")
    if not (arrays[1] == 1).any() or not (arrays[1] == 0).any():
        raise ValueError("the test labels need both failures and passes")
    return arrays


def _rogan_gladen(raw: float, sensitivity: float, specificity: float) -> float | None:
    """(raw + specificity - 1) / (sensitivity + specificity - 1), or None if undefined."""
    denominator = sensitivity + specificity - 1
    if denominator <= 0:
        return None
    return (raw + specificity - 1) / denominator


def _bootstrap_interval(
    sample: np.ndarray,
    labels: np.ndarray,
    preds: np.ndarray,
    confidence: float,
    iterations: int,
    seed: int | None,
) -> tuple[float, float]:
    """Percentile interval from independent resamples of both data sources.

    Time O(B * (n + m)) and space O(B * (n + m)) for B iterations, n sampled
    verdicts and m held-out records, vectorized in NumPy.
    """
    rng = np.random.default_rng(seed)
    raw = sample[rng.integers(0, sample.size, (iterations, sample.size))].mean(axis=1)
    rows = rng.integers(0, labels.size, (iterations, labels.size))
    draw_labels, draw_preds = labels[rows], preds[rows]
    failures = (draw_labels == 1).sum(axis=1)
    passes = (draw_labels == 0).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        sensitivity = ((draw_preds == 1) & (draw_labels == 1)).sum(axis=1) / failures
        specificity = ((draw_preds == 0) & (draw_labels == 0)).sum(axis=1) / passes
        denominator = sensitivity + specificity - 1
        estimates = (raw + specificity - 1) / denominator
    valid = (failures > 0) & (passes > 0) & (denominator > 0)
    if not valid.any():
        raise ValueError("no bootstrap replicate could be corrected")
    kept = np.clip(estimates[valid], 0, 1)
    tail = (1 - confidence) / 2 * 100
    low, high = np.percentile(kept, [tail, 100 - tail])
    return float(low), float(high)

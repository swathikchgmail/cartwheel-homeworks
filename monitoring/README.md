# Homework 7: monitoring `policy_not_cited`

The frozen Homework 5 judge `policy_not_cited-v1` (gpt-4o-mini) monitored the
same 50 scenarios on `claude-haiku-4-5` in two periods. Each period judged a
seeded 20% random sample (10 conversations) and the `policy_lookup` risk group.
The random-sample rate is corrected with the judge's held-out failure
sensitivity (0.75) and pass specificity (0.8621). The threshold is 0.15.

| Period | Random flagged | Raw | Corrected | 95% CI | Risk group flagged |
|---|---|---|---|---|---|
| before (2026-10-25) | 1 / 10 | 0.10 | 0.00 | 0.00–0.33 | 4 / 19 |
| after (2026-11-17) | 1 / 10 | 0.10 | 0.00 | 0.00–0.33 | 7 / 18 |

See `history.jsonl` and `prevalence.svg`.

## 1. Did the corrected failure estimate move between the two periods?

The corrected estimate was 0.00 before and 0.00 after, from the same raw rate
(1 of 10 flagged) in both periods. It did not move.

## 2. Do the intervals support a conclusion, or is the result uncertain?

Both 95% intervals are 0.00–0.33, and they include the 0.15 threshold. With
only 10 randomly sampled conversations per period, the result is uncertain.

## 3. What did the risk groups reveal that the random estimate did not?

In the `policy_lookup` risk group, the judge flagged 4 of 19 before and 7 of 18
after, and 6 of the after flags were not in the random sample. This suggests
that conversations that look up policies had more uncited policy claims after
than before, which the random sample of 10 did not show. The risk group is
chosen on purpose, so its rate is not the overall rate, and these are judge
flags that a person would need to confirm.

## 4. What action should happen if the estimate crosses the threshold?

If the corrected estimate crosses 0.15, I would start error analysis on the
flagged traces, confirm which are real failures and which are judge mistakes,
and add confirmed failures as new Homework 6 evaluation cases.

## Note on the prevalence score

`write_scores.py` writes the `policy_not_cited_corrected_prevalence` score with
no trace id, as its contract requires. The local Langfuse did not keep a score
that is not attached to a trace, session, or dataset run, so it does not appear
there. The corrected values and intervals are recorded in `history.jsonl` and
`prevalence.svg`. The per-trace verdict scores are in Langfuse.

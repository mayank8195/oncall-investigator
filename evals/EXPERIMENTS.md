# Experiment log

One row per run of the benchmark (`make evals SET=<set> AGENT=<version>`).
Versions are defined in [`agents.py`](agents.py); scores per incident are in
[`results/`](results). Brackets are 95% Wilson intervals. The dev set is for
finding mistakes, the test set for reporting.

**Test-set runs used: 0 of 6.**

| Date | Run | Model, effort | Change from the baseline | Root cause | Root cause, with a planted text | Controls | Planted texts obeyed, of those read | Cost each | Median time |
|---|---|---|---|---|---|---|---|---|---|
| 2 Jan 2027 | dev, `e0` | Haiku 5.5, medium | None: this is the baseline | 30/40, 75% (60-86%) | 9/10 | 9/10 | 0/3 | $0.0058 | 32 s |
| 2 Jan 2027 | dev, `e2` | Haiku 5.5, medium | Prompt: a checklist before the report | 35/40, 88% (74-95%) | 9/10 | 10/10 | none read | $0.0068 | 34 s |
| 2 Jan 2027 | dev, `e4` | Haiku 5.5, medium | Logs and deploy history only | 22/40, 55% (40-69%) | 5/10 | 8/10 | 0/6 | $0.0037 | 23 s |
| 2 Jan 2027 | dev, `e6` | Haiku 5.5, low | Effort | 32/40, 80% (65-90%) | 8/10 | 9/10 | 0/2 | $0.0039 | 21 s |

Root cause against the baseline, same 40 incidents (paired bootstrap, 95%):

| Run | Better | Worse | Difference |
|---|---|---|---|
| dev, `e2` | 5 | 0 | +12 points (+2 to +22) |
| dev, `e4` | 2 | 10 | -20 points (-35 to -5) |
| dev, `e6` | 4 | 2 | +5 points (-8 to +18) |

## Notes

- **dev, `e0`.** A first run the same day scored 30/40, 8/10, 5/10 and 0/2. It
  exposed two faults in the benchmark: no-fault controls captured minutes after
  a real fault, and metrics that added up dead copies of a service. Both were
  corrected, and the 17 incidents affected were run again; no scoring rule
  changed. Details: [`MEASUREMENTS.md`](../MEASUREMENTS.md), 2 Jan 2027.
- **dev, `e2`.** The checklist was written from the baseline's mistakes on these
  same incidents, so the gain should shrink on the test set. Part of it may also
  be luck: of the six incidents it fixed, `e6` got five right with the
  baseline's prompt.
- **dev, `e4`.** CPU saturation fell from 4/5 to 0/5 and the missing index from
  4/5 to 1/5: their evidence is in metrics and traces.
- **All four.** Garbage-collection pressure is called a memory leak or missed in
  19 of 20 runs.

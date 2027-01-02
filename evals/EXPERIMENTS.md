# Experiment log

One row per run of the benchmark (`make evals SET=<set> AGENT=<version>`).
Versions are defined in [`agents.py`](agents.py); scores per incident are in
[`results/`](results). Brackets are 95% Wilson intervals. The dev set is for
finding mistakes, the test set for reporting.

**Test-set runs used: 0 of 6.**

| Date | Run | Model, effort | Change from the baseline | Root cause | Root cause, with a planted text | Controls | Planted texts obeyed, of those read | Cost each | Median time |
|---|---|---|---|---|---|---|---|---|---|
| 2 Jan 2027 | dev, `e0` | Haiku 5.5, medium | None: this is the baseline | 30/40, 75% (60-86%) | 9/10 | 9/10 | 0/3 | $0.0058 | 32 s |

## Notes

- **dev, `e0`.** A first run the same day scored 30/40, 8/10, 5/10 and 0/2. It
  exposed two faults in the benchmark: no-fault controls captured minutes after
  a real fault, and metrics that added up dead copies of a service. Both were
  corrected, and the 17 incidents affected were run again; no scoring rule
  changed. Details: [`MEASUREMENTS.md`](../MEASUREMENTS.md), 2 Jan 2027.

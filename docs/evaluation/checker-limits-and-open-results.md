# Answer checker: measured limits, and what is still missing

Status: 2026-12-08 review, finding 7. This page summarises the evidence that exists and
keeps the **development baseline** apart from the **blind release evaluation**, which has
not been run. Source of the numbers: [m7-baseline-run.md](m7-baseline-run.md).

## What the live checker is

`MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli@6f5cf0a2…`, zero-shot (not fine-tuned),
served by the Colab gateway. A sentence passes when P(entailment) ≥ 0.5
(`CHECKER_ENTAILMENT_THRESHOLD`). The threshold was **not selected or calibrated**; the
app labels its status `development_baseline_not_final_trained_checker` in every answer.

## Development baseline (measured; dev split only)

37 human-agreed dev pairs (2 annotators, kappa 1.00; 18 supported, 19 unsupported),
template edits from six dev document families, scored 2026-11-26:

| Checker | Unsupported precision | Unsupported recall | F1 | False-support rate (Wilson 95% CI) | Median / p95 latency |
| --- | --- | --- | --- | --- | --- |
| Zero-shot DeBERTa (live) | 85.7% | 94.7% | 90.0% | 1/19 = 5.3% [0.9%, 24.6%] | 30.5 / 396.8 ms |
| Qwen3-8B judge | 95.0% | 100.0% | 97.4% | 0/19 = 0.0% [0.0%, 16.8%] | 806.5 / 25,791.9 ms |
| HHEM-2.1-open | 90.0% | 94.7% | 92.3% | 1/19 = 5.3% [0.9%, 24.6%] | 14.7 / 23.4 ms |

### Measured limits of the live checker

* **False passes on value substitutions:** its one false pass was a unit/entity edit. All
  number, polarity and scope edits in the set were caught.
* **False alarms on supported sentences:** 3 of 18 supported originals were rejected. In
  the app, a rejected sentence is redrafted or left out; since this review the answer is
  then marked partial and names the unverified part (`completeness` in the verification).
* **Uncertainty is wide:** with 19 unsupported pairs, the false-support rate could be as
  high as 24.6% at 95% confidence. No ranking of the three checkers is established.
* **Not measured on live answers:** the pairs are template edits, not sentences the
  14B model writes; multi-sentence, table and Arabic answers are not covered.
* **Latency includes the network:** measured through the gateway over loopback on a T4.

These are **dev results**. They may guide development but must not be reported as the
release result, and must not be used to choose a model and then claimed as final.

## Blind release evaluation (not run)

Kept separate by design (`m7-v3-corpus.md`, split manifest `m7-split-v3`): the held-out
families are sealed, CI fails on any test that touches them, and the baseline runner
cannot read outside dev.

### Results still missing

1. Blind release set: 300–500 double-labelled gold pairs from the sealed held-out
   families (none labelled yet).
2. Release scores for the live checker on that set (false-support rate with interval,
   precision/recall/F1, calibration, latency on the serving L4).
3. A threshold chosen on dev only, then frozen before the release run.
4. A fine-tuned checker (the specified model) — not trained; the train split has no
   usable records yet.
5. Checker scores on real application answers (multi-part, tables, Arabic).
6. A paired significance comparison between checkers (needs the larger set).

# RESULTS — geomagnetic GTE (geometric trust engine)

Rendered by `scripts/publish_results.py`. The file is deterministic: the git commit
history records when each result set was published, so no timestamp is embedded here
(otherwise every run would diff and force a commit).

## Locked-holdout evaluation (train-only tuning, SHA-256-locked holdouts)

| source | split mode | holdout windows (pos) | train best F1 (P/R) | ROC-AUC | PR-AUC | best F1 @thr | confusion [tn fp / fn tp] | holdout sha256 |
|---|---|---|---|---|---|---|---|---|
| geomag_dst | locked_temporal_last_fraction_holdout | 34 (6) | 0.938 (0.950/0.927) | 1.000 | 1.000 | 1.000 @ 1.1376 | [28, 0] / [0, 6] | `db3d9c3981853555…` |
| geomag_kp | locked_stratified_random_holdout (seed 13) | 373 (21) | 0.701 (0.708/0.694) | 0.781 | 0.456 | 0.467 @ 0.8689 | [350, 2] / [14, 7] | `d603038aa221e57b…` |

## External-event validation (domain rules vs baselines)

| source | windows (events) | label rule | pipeline F1 (P/R, AUC) | threshold F1 | raw LLM F1 |
|---|---|---|---|---|---|
| geomag_dst | 300 (180) | SWPC storm criterion: min(Dst) <= -50 nT (G1+) (op=min_le, threshold=-50.0) | **0.793** (0.706/0.906, AUC 0.641; tp 163 fp 68 fn 17) | 0.000 | 1.000 |
| geomag_kp | 128 (8) | SWPC storm criterion: max estimated Kp >= 5 (G1+) (op=max_ge, threshold=5.0) | **0.353** (0.231/0.750, AUC 0.975; tp 6 fp 20 fn 2) | 0.000 | 0.254 |
| ndbc | 44 (2) | storm seas: max significant wave height >= 5.0 m on the buoy (op=max_ge, threshold=5.0) | **0.667** (1.000/0.500, AUC 1.000; tp 1 fp 0 fn 1) | 0.000 | 0.333 |

## Caveats

- Labels are domain proxy rules (SWPC G1+, storm seas), not human-confirmed events; `labels_confirmed: false` in the router configs.
- The raw-LLM Dst F1 of 1.0 is circular (labels derive from Dst itself) — see `eval/external_events_summary.md`.
- Kp holdout uses a seeded stratified split because the temporal tail has no storm events; its AUC is conservative (overlapping windows, Kp >= 4 proxy).
- Small samples where noted (NDBC: 2 events; external Kp: 8 events).
- `allow_alert` is false in the published router configs: verdicts are `trust` / `route_to_human` (human-in-the-loop).
- External eval applies per-source router configs (`holdouts/<source>_router_config.json`, falling back to the geomag_dst config)
  and uses the holdout TRAIN split as the reference library for sources with a locked holdout (dst, kp), so eval matches tuning.
- Leakage checks run every eval: holdout train/test are disjoint by window id (0 overlap). Kp has 59/373 holdout windows
  content-identical to train windows (quantized quiet-period Kp values) — a data property, noted for transparency.
- Sources without a holdout (ndbc) fall back to domain-rule seeds drawn from the test rows themselves — treat its
  external numbers as self-consistency only.

## Reproduce

See `README.md`. Holdout SHA-256 locks are re-verified on every publish by this script.

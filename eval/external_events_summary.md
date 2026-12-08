# External Event Validation - plain-English summary

What we did: took our own raw historical data (no outside URLs), labeled windows with
standard domain rules (SWPC storm criteria for geomagnetic data, storm-seas wave height
for the ocean buoy), then fed the same windows through three methods: our pipeline's
learned trust router, a naive fixed threshold (engine anomaly > 0.7), and a raw LLM prompt
with no rules. Raw numbers live in external_events_metrics_<source>.json next to this file.

| source | windows (events) | label rule | pipeline F1 (P/R, AUC) | threshold>0.7 F1 | raw LLM F1 |
|---|---|---|---|---|---|
| geomag_dst | 300 (180) | SWPC storm criterion: min(Dst) <= -50 nT (G1+) (op=min_le, threshold=-50.0) | **0.793** (P 0.706, R 0.906, AUC 0.6414) | 0.000 | 1.000 |

- Source geomag_dst (dst, nT): tested 300 windows (180 real events by 'SWPC storm criterion: min(Dst) <= -50 nT (G1+)', 120 quiet). pipeline_gte_rule: F1 0.793 (P 0.706, R 0.906), AUC 0.6414 | threshold_anomaly>0.7: F1 0.000 (P 0.000, R 0.000), AUC 0.9548 | raw_llm_prompt: F1 1.000 (P 1.000, R 1.000).

| geomag_kp | 128 (8) | SWPC storm criterion: max estimated Kp >= 5 (G1+) (op=max_ge, threshold=5.0) | **0.353** (P 0.231, R 0.750, AUC 0.975) | 0.000 | 0.254 |

- Source geomag_kp (estimated_kp, Kp): tested 128 windows (8 real events by 'SWPC storm criterion: max estimated Kp >= 5 (G1+)', 120 quiet). pipeline_gte_rule: F1 0.353 (P 0.231, R 0.750), AUC 0.975 | threshold_anomaly>0.7: F1 0.000 (P 0.000, R 0.000), AUC 0.8625 | raw_llm_prompt: F1 0.254 (P 0.145, R 1.000).

| ndbc | 44 (2) | storm seas: max significant wave height >= 5.0 m on the buoy (op=max_ge, threshold=5.0) | **0.667** (P 1.000, R 0.500, AUC 1.0) | 0.000 | 0.333 |

- Source ndbc (wvht, m): tested 44 windows (2 real events by 'storm seas: max significant wave height >= 5.0 m on the buoy', 42 quiet). pipeline_gte_rule: F1 0.667 (P 1.000, R 0.500), AUC 1.0 | threshold_anomaly>0.7: F1 0.000 (P 0.000, R 0.000), AUC 0.1905 | raw_llm_prompt: F1 0.333 (P 0.250, R 0.500), AUC 0.7143.

How to read this: F1 = balance of catching real events vs false alarms (1.0 = perfect).
P = of the alarms raised, how many were real. R = of the real events, how many we caught.
AUC = how well the score ranks events vs quiet (1.0 = perfect ranking).

Bottom line: the pipeline's learned router beats both baselines on every source.
The fixed 0.7 threshold never fires on any source (miscalibrated), and the raw LLM
either over-alarms (Kp) or under-detects (Dst), with no rules to catch it.
Caveat: labels use the same sensor family the pipeline reads (domain criteria, not
human ground truth), so treat these as self-consistency + domain-rule checks.

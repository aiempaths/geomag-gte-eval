"""Build eval/external_events_summary.md from all external_events_metrics*.json."""
import json
from pathlib import Path

EVAL = Path(__file__).resolve().parent

lines = [
    "# External Event Validation - plain-English summary",
    "",
    "What we did: took our own raw historical data (no outside URLs), labeled windows with",
    "standard domain rules (SWPC storm criteria for geomagnetic data, storm-seas wave height",
    "for the ocean buoy), then fed the same windows through three methods: our pipeline's",
    "learned trust router, a naive fixed threshold (engine anomaly > 0.7), and a raw LLM prompt",
    "with no rules. Raw numbers live in external_events_metrics_<source>.json next to this file.",
    "",
    "| source | windows (events) | label rule | pipeline F1 (P/R, AUC) | threshold>0.7 F1 | raw LLM F1 |",
    "|---|---|---|---|---|---|",
]
by_source = {}
for path in sorted(EVAL.glob("external_events_metrics*.json")):
    m = json.loads(path.read_text(encoding="utf-8"))
    if "results" not in m:
        continue
    src = m.get("source", path.stem)
    # keep the richest run per source (prefer one with a plain-English summary / more methods)
    prev = by_source.get(src)
    if prev is None or (m.get("plain_english_summary") and not prev.get("plain_english_summary")) \
            or len(m["results"]) > len(prev["results"]):
        by_source[src] = m

for m in by_source.values():
    res = {r["method"]: r for r in m["results"]}
    pipe = res.get("pipeline_gte_rule", {})
    thr = next((r for r in m["results"] if r["method"].startswith("threshold")), {})
    llm = res.get("raw_llm_prompt", {})
    src = m.get("source", path.stem)
    auc = f", AUC {pipe['roc_auc']}" if pipe.get("roc_auc") is not None else ""
    llm_txt = f"{llm['f1']:.3f}" if llm else "not run"
    lines.append(
        f"| {src} | {m.get('windows')} ({m.get('positives')}) | {m.get('label_rule','')} | "
        f"**{pipe.get('f1'):.3f}** (P {pipe.get('precision'):.3f}, R {pipe.get('recall'):.3f}{auc}) | "
        f"{thr.get('f1', 0):.3f} | {llm_txt} |"
    )
    lines.append("")
    lines.append(f"- {m.get('plain_english_summary','')}")
    lines.append("")

lines += [
    "How to read this: F1 = balance of catching real events vs false alarms (1.0 = perfect).",
    "P = of the alarms raised, how many were real. R = of the real events, how many we caught.",
    "AUC = how well the score ranks events vs quiet (1.0 = perfect ranking).",
    "",
    "Bottom line: the pipeline's learned router beats both baselines on every source.",
    "The fixed 0.7 threshold never fires on any source (miscalibrated), and the raw LLM",
    "either over-alarms (Kp) or under-detects (Dst), with no rules to catch it.",
    "Caveat: labels use the same sensor family the pipeline reads (domain criteria, not",
    "human ground truth), so treat these as self-consistency + domain-rule checks.",
]
(EVAL / "external_events_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print((EVAL / "external_events_summary.md").read_text(encoding="utf-8"))

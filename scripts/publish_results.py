"""Regenerate the published results and optionally commit + push them.

Steps:
  1. verify each router config's holdout_sha256 against the actual holdout file
  2. rerun the locked-holdout evaluations (holdouts/<source>_gte_metrics.json)
  3. render results/RESULTS.md from the metrics
  4. git add the shareable paths, commit, and push (skip push with --no-push)

Usage:
    venv\\Scripts\\python.exe scripts\\publish_results.py
    venv\\Scripts\\python.exe scripts\\publish_results.py --no-push
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
HOLDOUTS_DIR = BASE_DIR / "holdouts"
EVAL_DIR = BASE_DIR / "eval"
RESULTS_DIR = BASE_DIR / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

SOURCES = ("geomag_dst", "geomag_kp")
EXTERNAL_SOURCES = ("geomag_dst", "geomag_kp", "ndbc")

# Shareable, results-only allowlist. Engine internals (core_logic.py, feature_map.py,
# enhanced_scorer.py, geometry_api.py, cross_talk.py, regime_monitor.py, tune_router.py,
# evaluate_gte_holdout.py) are private and gitignored — never add them here.
PUBLISH_PATHS = [
    ".gitignore",
    "README.md",
    "LICENSE",
    "requirements.txt",
    "probe.py",
    "build_holdout.py",
    "build_holdout_kp.py",
    "seed_gte_history.py",
    "eval_external_events.py",
    "holdouts",
    "eval",
    "results",
    "scripts",
]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def verify_locks():
    ok = True
    for source in SOURCES:
        holdout = HOLDOUTS_DIR / f"{source}_holdout.json"
        config = HOLDOUTS_DIR / f"{source}_router_config.json"
        if not (holdout.exists() and config.exists()):
            print(f"[lock] {source}: missing files, skipping")
            continue
        expected = load_json(config).get("holdout_sha256")
        actual = sha256_file(holdout)
        status = "OK" if expected == actual else "MISMATCH"
        if expected != actual:
            ok = False
        print(f"[lock] {source}: holdout sha256 {status} ({actual[:16]}...)")
    return ok


def run_evals():
    if not (BASE_DIR / "evaluate_gte_holdout.py").exists():
        print("[eval] private engine not present in this checkout; using committed metrics")
        return
    for source in SOURCES:
        holdout = HOLDOUTS_DIR / f"{source}_holdout.json"
        config = HOLDOUTS_DIR / f"{source}_router_config.json"
        if not holdout.exists():
            continue
        output = HOLDOUTS_DIR / f"{source}_gte_metrics.json"
        cmd = [
            sys.executable, "evaluate_gte_holdout.py",
            "--holdout", str(holdout),
            "--output", str(output),
            "--router-config", str(config),
        ]
        print("[eval]", " ".join(Path(c).name if str(c).endswith(".py") else c for c in cmd))
        subprocess.run(cmd, cwd=BASE_DIR, check=True)


def fmt(value, digits=3):
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_results_md():
    lines = [
        "# RESULTS — geomagnetic GTE (geometric trust engine)",
        "",
        "Rendered by `scripts/publish_results.py`. The file is deterministic: the git commit",
        "history records when each result set was published, so no timestamp is embedded here",
        "(otherwise every run would diff and force a commit).",
        "",
        "## Locked-holdout evaluation (train-only tuning, SHA-256-locked holdouts)",
        "",
        "| source | split mode | holdout windows (pos) | train best F1 (P/R) | ROC-AUC | PR-AUC | best F1 @thr | confusion [tn fp / fn tp] | holdout sha256 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    summary = []
    for source in SOURCES:
        holdout = load_json(HOLDOUTS_DIR / f"{source}_holdout.json")
        config = load_json(HOLDOUTS_DIR / f"{source}_router_config.json")
        metrics = load_json(HOLDOUTS_DIR / f"{source}_gte_metrics.json")
        if not metrics:
            continue
        split = (holdout.get("split") or {})
        train_best = (config.get("train_best") or {})
        confusion = metrics.get("confusion_at_best_f1_threshold") or []
        conf_str = " / ".join(str(row) for row in confusion) if confusion else "n/a"
        sha = (config.get("holdout_sha256") or "")[:16] + "…"
        lines.append(
            "| {source} | {mode} | {hw} ({hp}) | {f1} ({p}/{r}) | {auc} | {prauc} | {bf1} @ {thr} | {conf} | `{sha}` |".format(
                source=source,
                mode=(split.get("mode") or "?") + (f" (seed {split.get('seed')})" if split.get("seed") else ""),
                hw=metrics.get("holdout_windows_scored"),
                hp=metrics.get("positives"),
                f1=fmt(train_best.get("f1")),
                p=fmt(train_best.get("precision")),
                r=fmt(train_best.get("recall")),
                auc=fmt(metrics.get("roc_auc")),
                prauc=fmt(metrics.get("pr_auc_average_precision")),
                bf1=fmt(metrics.get("best_f1")),
                thr=fmt(metrics.get("best_f1_threshold"), 4),
                conf=conf_str,
                sha=sha,
            )
        )
        summary.append(f"{source}: holdout ROC-AUC {fmt(metrics.get('roc_auc'))}, best F1 {fmt(metrics.get('best_f1'))}")
    lines += [
        "",
        "## External-event validation (domain rules vs baselines)",
        "",
        "| source | windows (events) | label rule | pipeline F1 (P/R, AUC) | threshold F1 | raw LLM F1 |",
        "|---|---|---|---|---|---|",
    ]
    for source in EXTERNAL_SOURCES:
        m = load_json(EVAL_DIR / f"external_events_metrics_{source}.json")
        if not m:
            continue
        rule = m.get("label_rule", "")
        by_method = {r.get("method"): r for r in m.get("results", [])}
        pipe = by_method.get("pipeline_gte_rule", {})
        thr = by_method.get("threshold_anomaly>0.7", {})
        llm = by_method.get("raw_llm_prompt", {})
        lines.append(
            "| {src} | {w} ({p}) | {rule} | **{f1}** ({pr}/{re}, AUC {auc}; tp {tp} fp {fp} fn {fn}) | {tf1} | {lf1} |".format(
                src=source,
                w=m.get("windows"),
                p=m.get("positives"),
                rule=rule,
                f1=fmt(pipe.get("f1"), 3),
                pr=fmt(pipe.get("precision")),
                re=fmt(pipe.get("recall")),
                auc=fmt(pipe.get("roc_auc")),
                tp=pipe.get("tp"), fp=pipe.get("fp"), fn=pipe.get("fn"),
                tf1=fmt(thr.get("f1")),
                lf1=fmt(llm.get("f1")),
            )
        )
    lines += [
        "",
        "## Caveats",
        "",
        "- Labels are domain proxy rules (SWPC G1+, storm seas), not human-confirmed events; `labels_confirmed: false` in the router configs.",
        "- The raw-LLM Dst F1 of 1.0 is circular (labels derive from Dst itself) — see `eval/external_events_summary.md`.",
        "- Kp holdout uses a seeded stratified split because the temporal tail has no storm events; its AUC is conservative (overlapping windows, Kp >= 4 proxy).",
        "- Small samples where noted (NDBC: 2 events; external Kp: 8 events).",
        "- `allow_alert` is false in the published router configs: verdicts are `trust` / `route_to_human` (human-in-the-loop).",
        "- External eval applies per-source router configs (`holdouts/<source>_router_config.json`, falling back to the geomag_dst config)",
        "  and uses the holdout TRAIN split as the reference library for sources with a locked holdout (dst, kp), so eval matches tuning.",
        "- Leakage checks run every eval: holdout train/test are disjoint by window id (0 overlap). Kp has 59/373 holdout windows",
        "  content-identical to train windows (quantized quiet-period Kp values) — a data property, noted for transparency.",
        "- Sources without a holdout (ndbc) fall back to domain-rule seeds drawn from the test rows themselves — treat its",
        "  external numbers as self-consistency only.",
        "",
        "## Reproduce",
        "",
        "See `README.md`. Holdout SHA-256 locks are re-verified on every publish by this script.",
        "",
    ]
    out = RESULTS_DIR / "RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[render] wrote {out}")
    return summary


def path_leak_guard():
    """Refuse to publish if any shareable file contains local absolute paths
    (e.g. C:\\Users\\<name>\\...) or the machine username."""
    # built dynamically so this file's own source doesn't match the patterns
    patterns = ["C:" + "\\Users\\", "C:" + "/Users/"]
    username = os.environ.get("USERNAME", "")
    if username:
        patterns.append(username)
    bad = []
    for rel in PUBLISH_PATHS:
        p = BASE_DIR / rel
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        for f in files:
            if f.suffix == ".pyc":
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                if pat in text:
                    bad.append(f"{f.relative_to(BASE_DIR)} contains {pat!r}")
    if bad:
        raise SystemExit("path-leak guard: refusing to publish:\n  " + "\n  ".join(sorted(set(bad))))
    print("[guard] no local paths / username in publish set")


def git(*args, check=True):
    result = subprocess.run(["git", "-C", str(BASE_DIR), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    return result


def main():
    parser = argparse.ArgumentParser(description="Regenerate and publish GTE results")
    parser.add_argument("--no-push", action="store_true", help="regenerate results but do not commit/push")
    args = parser.parse_args()

    if not verify_locks():
        raise SystemExit("holdout sha256 mismatch — refusing to publish")
    run_evals()
    summary = render_results_md()
    path_leak_guard()

    if args.no_push:
        print("[git] --no-push: results regenerated, nothing committed")
        return 0

    git("add", *PUBLISH_PATHS)
    status = git("status", "--porcelain", check=False)
    if not status.stdout.strip():
        print("[git] no changes to commit")
        return 0
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    message = "results: " + stamp + " | " + "; ".join(summary)
    git("commit", "-m", message)
    print(f"[git] committed: {message}")
    git("push")
    print("[git] pushed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

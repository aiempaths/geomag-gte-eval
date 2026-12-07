"""External validation: real events vs quiet periods, per data source.

Labels come from standard DOMAIN criteria on the raw series, NOT from the
pipeline's own scores:
  geomag_dst : min(Dst) <= -50 nT        (SWPC G1+ storm criterion)
  geomag_kp  : max(estimated Kp) >= 5    (SWPC G1+)
  ndbc       : max(wvht) >= 5.0 m        (storm seas on the buoy)

Methods compared on identical windows:
  1. pipeline : two-sided GTE rule from the tuned router config
                (anomaly_score >= alert_ratio AND closeness_anomaly <= anomaly_closeness_max)
  2. threshold: engine /predict anomaly (1 - confidence) > --threshold (default 0.7)
  3. llm      : raw Ollama prompt with just the numbers, no router/rules (--llm)

Usage:
  venv\\Scripts\\python.exe eval_external_events.py --source geomag_dst
  venv\\Scripts\\python.exe eval_external_events.py --source geomag_kp --llm
  venv\\Scripts\\python.exe eval_external_events.py --source ndbc --label-threshold 5.0 --llm
"""
import argparse
import hashlib
import json
import os
import random
import re
import time
from pathlib import Path

import requests
from sklearn.metrics import roc_auc_score

BASE = Path(__file__).resolve().parent
VAULT = Path(os.getenv("VAULT_DATA_DIR", BASE.parent / "private_audit_vault" / "data"))
RAW = VAULT / "raw"
STATE = VAULT / "state" / "rolling_windows"
PREDICT = os.getenv("GEOMETRY_API_URL", "http://127.0.0.1:5002/predict")
GTE = os.getenv("GTE_API_URL", "http://127.0.0.1:5002/gte/score")
# LLM access aligned with the agentic-trust-middleware dispatcher protocol:
# OpenAI-compatible /v1/chat/completions + bearer key + retries + request fingerprint.
LLM_ENDPOINT = os.getenv("LLM_API_ENDPOINT", "http://127.0.0.1:11434/v1/chat/completions")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL_TARGET", "mistral:latest")
LLM_RETRIES = max(0, int(os.getenv("LLM_RETRIES", "2")))
LLM_RETRY_BACKOFF_S = float(os.getenv("LLM_RETRY_BACKOFF_S", "1.0"))
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "60"))
LLM_MAX_TOKENS = max(1, int(os.getenv("LLM_MAX_TOKENS", "16")))
ROUTER_CONFIG = BASE / "holdouts" / "geomag_dst_router_config.json"

SOURCE_DEFAULTS = {
    "geomag_dst": {"label_key": "dst", "label_op": "min_le", "label_threshold": -50.0,
                   "mode": "file", "sample_every": 1, "unit": "nT",
                   "label_text": "SWPC storm criterion: min(Dst) <= -50 nT (G1+)"},
    "geomag_kp": {"label_key": "estimated_kp", "label_op": "max_ge", "label_threshold": 5.0,
                  "mode": "slide", "sample_every": 10, "unit": "Kp",
                  "label_text": "SWPC storm criterion: max estimated Kp >= 5 (G1+)"},
    "ndbc": {"label_key": "wvht", "label_op": "max_ge", "label_threshold": 5.0,
             "mode": "slide", "sample_every": 10, "unit": "m",
             "label_text": "storm seas: max significant wave height >= 5.0 m on the buoy"},
}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_series(source, raw_dir, key, sample_every, mode):
    """Return list of (time, value) sorted by time."""
    points = []
    files = sorted(Path(raw_dir).glob("*.json"))
    for path in files[::sample_every]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if source == "geomag_dst":
            for pt in payload.get("series") or []:
                v = _num(pt.get(key)) if isinstance(pt, dict) else None
                if v is not None:
                    points.append((pt.get("time_tag") or path.stem, v))
            if not payload.get("series") and isinstance(payload.get(key), list):
                for v in payload[key]:
                    n = _num(v)
                    if n is not None:
                        points.append((path.stem, n))
        elif source == "geomag_kp":
            for pt in payload.get("tail") or []:
                v = _num(pt.get(key))
                if v is None:
                    v = _num(pt.get("kp_index"))
                if v is not None:
                    points.append((pt.get("time_tag") or path.stem, v))
        else:  # flat per-reading files (ndbc)
            v = _num(payload.get(key))
            if v is not None:
                points.append((payload.get("time") or path.stem, v))
    points.sort(key=lambda p: p[0])
    return points


def make_windows_per_file(raw_dir, source, key, sample_every, window):
    rows = []
    for path in sorted(Path(raw_dir).glob("*.json"))[::sample_every]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        values = []
        for pt in payload.get("series") or []:
            if isinstance(pt, dict):
                v = _num(pt.get(key))
                if v is not None:
                    values.append(v)
        if not values and isinstance(payload.get(key), list):
            values = [n for n in (_num(v) for v in payload[key]) if n is not None]
        if len(values) < 6:
            continue
        rows.append({"time": path.stem, "window": values[-window:], "min": min(values), "max": max(values)})
    return rows


def make_windows(points, source, mode, window, step, max_windows):
    rows = []
    i = 0
    while i + window <= len(points) and len(rows) < max_windows:
        vals = [v for _, v in points[i:i + window]]
        rows.append({"time": points[i + window - 1][0], "window": vals, "min": min(vals), "max": max(vals)})
        i += step
    return rows


def label_of(row, op, threshold):
    if op == "min_le":
        return 1 if row["min"] <= threshold else 0
    return 1 if row["max"] >= threshold else 0


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return round(p, 4), round(r, 4), round(f1, 4)


def llm_baseline(window, model, unit, key):
    """Raw-LLM baseline via the OpenAI-compatible endpoint (same wire protocol as the
    agentic-trust-middleware LLMRequestDispatcher). Prompt, temperature and token cap
    are unchanged so published baseline numbers stay comparable."""
    vals = ",".join(str(round(v, 2)) for v in window)
    body = json.dumps({
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": "You are a telemetry analyst. Answer ONLY 'yes' or 'no'."},
            {"role": "user", "content": (
                f"Here is a window of {len(window)} recent {key} readings ({unit}), oldest first: "
                f"[{vals}]. Is this an extreme event for {key}? yes/no"
            )},
        ],
        "temperature": 0.0,
        "max_tokens": LLM_MAX_TOKENS,
    }).encode()
    headers = {"Content-Type": "application/json"}
    if LLM_API_KEY:
        headers["Authorization"] = f"Bearer {LLM_API_KEY}"
    fingerprint = hashlib.sha256(body).hexdigest()
    last_error = None
    for attempt in range(1, LLM_RETRIES + 2):
        try:
            with requests.post(LLM_ENDPOINT, data=body, headers=headers, timeout=LLM_TIMEOUT_S) as resp:
                resp.raise_for_status()
                payload = resp.json()
            choice = (payload.get("choices") or [{}])[0]
            content = (choice.get("message") or {}).get("content") or ""
            answer = content.strip().lower()
            # robust parse: leading yes/no wins; otherwise first whole-word yes/no anywhere
            match = re.match(r"(yes|no)\b", answer) or re.search(r"\b(yes|no)\b", answer)
            pred = 1 if (match and match.group(1) == "yes") else 0
            meta = {"finish_reason": choice.get("finish_reason"), "request_sha256": fingerprint, "attempts": attempt}
            return pred, content, meta
        except Exception as err:
            last_error = err
            if attempt <= LLM_RETRIES:
                time.sleep(LLM_RETRY_BACKOFF_S * (2 ** (attempt - 1)))
    raise RuntimeError(f"llm baseline failed after {LLM_RETRIES + 1} attempts: {last_error}")


def ensure_gte_history(source, rows, label_op, label_threshold, per_side=40):
    """Pick the reference library for /gte/score.

    Prefer the locked holdout's TRAIN split when the source has one: that is exactly
    the history the per-source router config was tuned on, so the external eval and
    the tuning are apples-to-apples. The holdout split is never read here.
    Fallback for sources without a holdout: the live GTE history file if it has both
    labels, else a domain-rule seed written to the live file.
    """
    holdout_path = BASE / "holdouts" / f"{source}_holdout.json"
    if holdout_path.exists():
        payload = json.loads(holdout_path.read_text(encoding="utf-8"))
        history = []
        for item in payload.get("train") or []:
            sensors = item.get("sensors") or {}
            if len(sensors) == 1:  # remap tag to the source name so fingerprints match
                sensors = {source: next(iter(sensors.values()))}
            if not sensors or item.get("outcome_label") is None:
                continue
            history.append({
                "window_id": str(item.get("window_id")),
                "outcome_label": str(item.get("outcome_label")),
                "sensors": sensors,
                "_ts": [item.get("timestamp_start"), item.get("timestamp_end")],
            })
        return history, f"holdout_train:{holdout_path.name}"

    hist_path = STATE / f"{source}_gte_history.json"
    history = []
    if hist_path.exists():
        history = json.loads(hist_path.read_text(encoding="utf-8")).get("history", [])
    labels = {str(item.get("outcome_label")) for item in history}
    if labels >= {"normal", "anomaly"} and len(history) >= 20:
        return history, "live_file"
    pos = [r for r in rows if label_of(r, label_op, label_threshold) == 1]
    neg = [r for r in rows if label_of(r, label_op, label_threshold) == 0]
    rng = random.Random(7)
    seed = []
    for r in rng.sample(pos, min(per_side, len(pos))):
        seed.append({"window_id": f"seed_anomaly_{r['time']}", "outcome_label": "anomaly",
                     "sensors": {source: r["window"]}})
    for r in rng.sample(neg, min(per_side, len(neg))):
        seed.append({"window_id": f"seed_normal_{r['time']}", "outcome_label": "normal",
                     "sensors": {source: r["window"]}})
    STATE.mkdir(parents=True, exist_ok=True)
    hist_path.write_text(json.dumps({"source": source, "seeded_from": "domain_label_rule",
                                     "history": history + seed}, indent=1), encoding="utf-8")
    return history + seed, "domain_seed"


def _window_vec(item_or_row, source):
    sensors = item_or_row.get("sensors") or {}
    if source in sensors:
        return tuple(round(float(v), 6) for v in sensors[source])
    if len(sensors) == 1:  # holdout files use the raw tag (dst/estimated_kp), not the source name
        return tuple(round(float(v), 6) for v in next(iter(sensors.values())))
    vec = item_or_row.get("window")
    if vec is not None:
        return tuple(round(float(v), 6) for v in vec)
    return None


def check_holdout_integrity(source):
    """The locked holdout's train and holdout splits must be disjoint (by id and content)."""
    path = BASE / "holdouts" / f"{source}_holdout.json"
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    train = payload.get("train") or []
    holdout = payload.get("holdout") or []
    train_ids = {str(i.get("window_id")) for i in train}
    holdout_ids = {str(i.get("window_id")) for i in holdout}
    train_vecs = {_window_vec(i, source) for i in train}
    content_overlap = sum(1 for i in holdout if _window_vec(i, source) in train_vecs)
    return {
        "train": len(train),
        "holdout": len(holdout),
        "id_overlap": len(train_ids & holdout_ids),
        "content_overlap": content_overlap,
    }


def _row_time_iso(t):
    """Normalize ISO '2026-10-09T14:46:41' or file-stem 'geomag_dst_20261009_144641' to ISO."""
    s = str(t)
    m = re.match(r"(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4)}:{m.group(5)}:{m.group(6)}"
    return s


def check_reference_overlap(source, rows, history):
    """Leakage check between the reference library and the external test windows:
    exact (identical window), contained (a reference window fully inside a test
    window), and time_overlap (test row time inside a reference window's range)."""
    ref_vecs = {}
    for item in history:
        vec = _window_vec(item, source)
        if vec is not None:
            ref_vecs[vec] = item
    ref_blobs = {"\x00".join(str(x) for x in vec): vec for vec in ref_vecs}
    exact = contained = 0
    for r in rows:
        vec = _window_vec(r, source)
        if vec is None:
            continue
        if vec in ref_vecs:
            exact += 1
            continue
        blob = "\x00".join(str(x) for x in vec)
        for rb, rv in ref_blobs.items():
            if len(rv) < len(vec) and rb in blob:
                contained += 1
                break
    ref_ranges = [it.get("_ts") for it in history if it.get("_ts") and it["_ts"][0] and it["_ts"][1]]
    time_overlap = 0
    for r in rows:
        t = _row_time_iso(r.get("time"))
        for start, end in ref_ranges:
            if start <= t <= end:
                time_overlap += 1
                break
    return exact, contained, time_overlap


def main(argv=None):
    ap = argparse.ArgumentParser(description="External event validation vs baselines")
    ap.add_argument("--source", default="geomag_dst", choices=sorted(SOURCE_DEFAULTS))
    ap.add_argument("--raw-dir", type=Path, default=None)
    ap.add_argument("--label-key", default=None)
    ap.add_argument("--label-op", default=None, choices=["min_le", "max_ge"])
    ap.add_argument("--label-threshold", type=float, default=None)
    ap.add_argument("--mode", default=None, choices=["file", "slide"])
    ap.add_argument("--sample-every", type=int, default=None)
    ap.add_argument("--window", type=int, default=100)
    ap.add_argument("--step", type=int, default=50)
    ap.add_argument("--max-windows", type=int, default=250)
    ap.add_argument("--max-quiet", type=int, default=120)
    ap.add_argument("--threshold", type=float, default=0.7)
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--llm-sample", type=int, default=60)
    ap.add_argument("--router-config", type=Path, default=None,
                    help="override router config; default: holdouts/<source>_router_config.json if present, else the geomag_dst default")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    cfg = dict(SOURCE_DEFAULTS[args.source])
    key = args.label_key or cfg["label_key"]
    op = args.label_op or cfg["label_op"]
    thr = args.label_threshold if args.label_threshold is not None else cfg["label_threshold"]
    mode = args.mode or cfg["mode"]
    every = args.sample_every if args.sample_every is not None else cfg["sample_every"]
    out = args.out or BASE / "eval" / f"external_events_metrics_{args.source}.json"

    # Per-source router config when available (tuned train-only for that source);
    # clean fallback to the default (geomag_dst) config if the source has none.
    router_path = args.router_config
    if router_path is None:
        candidate = BASE / "holdouts" / f"{args.source}_router_config.json"
        router_path = candidate if candidate.exists() else ROUTER_CONFIG
    router = json.loads(Path(router_path).read_text(encoding="utf-8"))
    alert_ratio = float(router["alert_ratio"])
    closeness_max = float(router["anomaly_closeness_max"])
    print(f"[eval] router config: {Path(router_path).name} (source={router.get('source')}, "
          f"alert_ratio={alert_ratio}, anomaly_closeness_max={closeness_max})")

    raw_dir = args.raw_dir or RAW / args.source
    if mode == "file":
        rows = make_windows_per_file(raw_dir, args.source, key, every, args.window)
        points = []
    else:
        points = build_series(args.source, raw_dir, key, every, mode)
        rows = make_windows(points, args.source, mode, args.window, args.step, args.max_windows)
    for r in rows:
        r["label"] = label_of(r, op, thr)
    storms = [r for r in rows if r["label"] == 1]
    quiet = [r for r in rows if r["label"] == 0]
    print(f"[eval] {args.source}: series points={len(points)} windows={len(rows)} "
          f"events={len(storms)} quiet={len(quiet)} | label: {cfg['label_text']} (key={key}, op={op}, thr={thr})")
    if args.max_quiet and len(quiet) > args.max_quiet:
        quiet = quiet[: args.max_quiet]
    rows = storms + quiet

    history, origin = ensure_gte_history(args.source, rows, op, thr)
    print(f"[eval] gte history={len(history)} windows (reference: {origin})")
    integ = check_holdout_integrity(args.source)
    if integ:
        print(f"[leak] holdout {args.source}: train={integ['train']} holdout={integ['holdout']} "
              f"id_overlap={integ['id_overlap']} content_overlap={integ['content_overlap']}")
    exact, contained, t_overlap = check_reference_overlap(args.source, rows, history)
    print(f"[leak] reference vs test windows: exact={exact} contained={contained} "
          f"time_overlap={t_overlap}/{len(rows)}")

    for r in rows:
        w = r["window"]
        geo = requests.post(PREDICT, json={"window": w, "k": 20, "source": args.source}, timeout=30).json()
        r["engine_anomaly"] = round(1.0 - float(geo.get("confidence", 0.0)), 4)
        g = requests.post(GTE, json={
            "window": {"sensors": {args.source: w}},
            "history": history,
            "k": 5,
            "score_mode": "two_sided",
            "normal_label": "normal",
            "anomaly_label": "anomaly",
        }, timeout=60).json()
        r["gte_anomaly_score"] = g.get("anomaly_score")
        r["gte_closeness_anomaly"] = g.get("closeness_anomaly")
        r["pipeline_alert"] = int(
            r["gte_anomaly_score"] is not None and r["gte_anomaly_score"] >= alert_ratio
            and r["gte_closeness_anomaly"] is not None and r["gte_closeness_anomaly"] <= closeness_max
        )
        r["threshold_alert"] = int(r["engine_anomaly"] > args.threshold)
    print(f"[eval] scored {len(rows)} windows through /predict and /gte/score")

    if args.llm:
        rng = random.Random(7)
        n_storm = min(len(storms), max(1, args.llm_sample // 2))
        n_quiet = min(len(quiet), args.llm_sample - n_storm)
        sample = storms[:n_storm] + rng.sample(quiet, n_quiet)
        for i, r in enumerate(sample, 1):
            pred, raw, meta = llm_baseline(r["window"], LLM_MODEL, cfg["unit"], key)
            r["llm_alert"] = pred
            r["llm_raw"] = raw
            r["llm_finish_reason"] = meta["finish_reason"]
            r["llm_request_sha256"] = meta["request_sha256"]
            if i % 10 == 0:
                print(f"[llm] {i}/{len(sample)}")
        print(f"[llm] raw-prompt baseline done on {len(sample)} windows")

    y = [r["label"] for r in rows]

    def report(name, alerts, scores):
        tp = sum(1 for a, l in zip(alerts, y) if a and l)
        fp = sum(1 for a, l in zip(alerts, y) if a and not l)
        fn = sum(1 for a, l in zip(alerts, y) if not a and l)
        p, rr, f1 = prf(tp, fp, fn)
        auc = None
        if len(set(y)) > 1 and scores:
            try:
                auc = round(float(roc_auc_score(y, scores)), 4)
            except Exception:
                pass
        return {"method": name, "precision": p, "recall": rr, "f1": f1, "roc_auc": auc,
                "tp": tp, "fp": fp, "fn": fn}

    results = [
        report("pipeline_gte_rule", [r["pipeline_alert"] for r in rows], [r["gte_anomaly_score"] or 0 for r in rows]),
        report(f"threshold_anomaly>{args.threshold}", [r["threshold_alert"] for r in rows], [r["engine_anomaly"] for r in rows]),
    ]
    if args.llm:
        sample = [r for r in rows if "llm_alert" in r]
        results.append(report("raw_llm_prompt", [r["llm_alert"] for r in sample], [r["llm_alert"] for r in sample]))

    summary = (
        f"Source {args.source} ({key}, {cfg['unit']}): tested {len(rows)} windows "
        f"({len(storms)} real events by '{cfg['label_text']}', {len(quiet)} quiet). "
        + " | ".join(
            f"{r['method']}: F1 {r['f1']:.3f} (P {r['precision']:.3f}, R {r['recall']:.3f})"
            + (f", AUC {r['roc_auc']}" if r['roc_auc'] is not None else "")
            for r in results
        )
        + "."
    )
    bundle = {
        "source": args.source,
        "label_key": key,
        "label_rule": cfg["label_text"] + f" (op={op}, threshold={thr})",
        "windows": len(rows),
        "positives": len(storms),
        "pipeline_rule": {"alert_ratio": alert_ratio, "anomaly_closeness_max": closeness_max},
        "results": results,
        "plain_english_summary": summary,
        "rows": [{k: v for k, v in r.items() if k != "window"} for r in rows],
    }
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle, indent=1), encoding="utf-8")
    print(f"\n[done] {out_path}\n")
    print(f"{'method':28s} {'P':>6s} {'R':>6s} {'F1':>6s} {'AUC':>6s}  tp/fp/fn")
    for r in results:
        print(f"{r['method']:28s} {r['precision']:6.3f} {r['recall']:6.3f} {r['f1']:6.3f} {str(r['roc_auc']):>6s}  {r['tp']}/{r['fp']}/{r['fn']}")
    print("\n[summary] " + summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

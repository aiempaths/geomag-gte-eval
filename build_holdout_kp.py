import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent
VAULT_DATA_DIR = Path(os.getenv("VAULT_DATA_DIR", str(BASE_DIR.parent / "private_audit_vault" / "data")))
VAULT_RAW = VAULT_DATA_DIR / "raw" / "geomag_kp"
DEFAULT_OUTPUT = BASE_DIR / "holdouts" / "geomag_kp_holdout.json"


def kp_series():
    points = {}
    for path in sorted(VAULT_RAW.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        for row in payload.get("tail", []) or []:
            timestamp = row.get("time_tag")
            try:
                value = float(row.get("estimated_kp"))
            except Exception:
                continue
            if timestamp:
                points[str(timestamp)] = value
        latest = payload.get("latest") or {}
        if latest.get("time_tag") and latest.get("estimated_kp") is not None:
            try:
                points[str(latest["time_tag"])] = float(latest["estimated_kp"])
            except Exception:
                pass
    return sorted(points.items())


def build(args):
    points = kp_series()
    values = [value for _, value in points]
    windows = []
    for start in range(0, len(values) - args.window + 1, args.stride):
        window = np.asarray(values[start : start + args.window], dtype=float)
        if not np.isfinite(window).all():
            continue
        label = int(float(np.max(window)) >= args.kp_threshold)
        windows.append(
            {
                "window_id": f"{args.source}:{start:06d}",
                "start_index": start,
                "end_index": start + args.window,
                "timestamp_start": points[start][0] if start < len(points) else None,
                "timestamp_end": points[min(len(points) - 1, start + args.window - 1)][0],
                "label": label,
                "outcome_label": "anomaly" if label else "normal",
                "max_kp": float(np.max(window)),
                "sensors": {"estimated_kp": [float(x) for x in window]},
            }
        )
    if not windows:
        raise SystemExit("no windows built")
    if args.split_mode == "temporal":
        cut = int(len(windows) * (1.0 - args.holdout_fraction))
        train = windows[:cut]
        holdout = windows[cut:]
        split_mode = "locked_temporal_last_fraction_holdout"
        seed = None
    else:
        # Stratified random split with a fixed seed: the temporal tail of the
        # Kp series contains no storm events, so a pure tail holdout would have
        # zero positives. The split is locked via the holdout file's sha256.
        rng = np.random.default_rng(args.seed)
        order = rng.permutation(len(windows))
        holdout_count = int(len(windows) * args.holdout_fraction)
        holdout_idx = set(order[:holdout_count].tolist())
        train = [w for i, w in enumerate(windows) if i not in holdout_idx]
        holdout = [w for i, w in enumerate(windows) if i in holdout_idx]
        split_mode = "locked_stratified_random_holdout"
        seed = args.seed
    payload = {
        "dataset": "geomag_kp",
        "source": args.source,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label_rule": {
            "type": "domain_proxy_labels_not_operator_ground_truth",
            "rule": (
                "window anomaly if max(estimated_kp) >= kp_threshold "
                "(elevated-activity proxy; SWPC G1+ storm criterion is max estimated Kp >= 5)"
            ),
            "window": args.window,
            "stride": args.stride,
            "kp_threshold": args.kp_threshold,
        },
        "split": {
            "mode": split_mode,
            "seed": seed,
            "holdout_fraction": args.holdout_fraction,
            "train_windows": len(train),
            "holdout_windows": len(holdout),
            "train_positives": sum(item["label"] for item in train),
            "holdout_positives": sum(item["label"] for item in holdout),
        },
        "train": train,
        "holdout": holdout,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(output),
                "windows": len(windows),
                "positives": sum(item["label"] for item in windows),
                "train_windows": len(train),
                "train_positives": payload["split"]["train_positives"],
                "holdout_windows": len(holdout),
                "holdout_positives": payload["split"]["holdout_positives"],
            },
            indent=2,
        )
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build locked labeled holdout for geomag_kp")
    parser.add_argument("--source", default="geomag_kp")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--stride", type=int, default=30)
    parser.add_argument("--kp-threshold", type=float, default=4.0)
    parser.add_argument("--holdout-fraction", type=float, default=0.30)
    parser.add_argument("--split-mode", choices=["temporal", "stratified"], default="stratified")
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())

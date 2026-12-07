import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent
VAULT_DATA_DIR = Path(os.getenv("VAULT_DATA_DIR", str(BASE_DIR.parent / "private_audit_vault" / "data")))
VAULT_RAW = VAULT_DATA_DIR / "raw" / "geomag_dst"
DEFAULT_OUTPUT = BASE_DIR / "holdouts" / "geomag_dst_holdout.json"


def dst_series():
    points = {}
    for path in sorted(VAULT_RAW.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        for row in payload.get("series", []) or []:
            timestamp = row.get("time_tag")
            try:
                value = float(row.get("dst"))
            except Exception:
                continue
            if timestamp:
                points[str(timestamp)] = value
        latest = payload.get("latest") or {}
        if latest.get("time_tag") and latest.get("dst") is not None:
            try:
                points[str(latest["time_tag"])] = float(latest["dst"])
            except Exception:
                pass
    return sorted(points.items())


def build(args):
    points = dst_series()
    values = [value for _, value in points]
    windows = []
    for start in range(0, len(values) - args.window + 1, args.stride):
        window = np.asarray(values[start : start + args.window], dtype=float)
        if not np.isfinite(window).all():
            continue
        label = int(float(np.min(window)) < args.dst_threshold)
        windows.append(
            {
                "window_id": f"{args.source}:{start:06d}",
                "start_index": start,
                "end_index": start + args.window,
                "timestamp_start": points[start][0] if start < len(points) else None,
                "timestamp_end": points[min(len(points) - 1, start + args.window - 1)][0],
                "label": label,
                "outcome_label": "anomaly" if label else "normal",
                "min_dst": float(np.min(window)),
                "sensors": {"dst": [float(x) for x in window]},
            }
        )
    if not windows:
        raise SystemExit("no windows built")
    cut = int(len(windows) * (1.0 - args.holdout_fraction))
    train = windows[:cut]
    holdout = windows[cut:]
    payload = {
        "dataset": "geomag_dst",
        "source": args.source,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label_rule": {
            "type": "domain_proxy_labels_not_operator_ground_truth",
            "rule": "window anomaly if min(Dst) < dst_threshold (geomagnetic storm proxy)",
            "window": args.window,
            "stride": args.stride,
            "dst_threshold": args.dst_threshold,
        },
        "split": {
            "mode": "locked_temporal_last_fraction_holdout",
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
    parser = argparse.ArgumentParser(description="Build locked labeled holdout for geomag_dst")
    parser.add_argument("--source", default="geomag_dst")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--stride", type=int, default=10)
    parser.add_argument("--dst-threshold", type=float, default=-30.0)
    parser.add_argument("--holdout-fraction", type=float, default=0.30)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())

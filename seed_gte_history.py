"""Seed a per-source GTE history file from a locked holdout's TRAIN split only.

The holdout split is never read here, so the locked evaluation set stays untouched.
Sensor tags are remapped to the stream source name so /gte/score fingerprints match
the ones unified_pipeline.py produces ({source_name: window}).
"""
import argparse
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_HOLDOUT = BASE_DIR / "holdouts" / "geomag_dst_holdout.json"
DEFAULT_VAULT_DATA = Path(__file__).resolve().parents[1] / "private_audit_vault" / "data"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Seed GTE history from holdout train split (train only)")
    parser.add_argument("--holdout", default=str(DEFAULT_HOLDOUT))
    parser.add_argument("--source", default="geomag_dst")
    parser.add_argument("--vault-data", default=str(DEFAULT_VAULT_DATA))
    parser.add_argument("--max", type=int, default=120)
    args = parser.parse_args(argv)

    payload = json.loads(Path(args.holdout).read_text(encoding="utf-8"))
    train = payload.get("train") or []
    history = []
    for item in train:
        sensors = item.get("sensors") or {}
        if len(sensors) == 1:
            sensors = {args.source: next(iter(sensors.values()))}
        label = item.get("outcome_label")
        if label is None and item.get("label") is not None:
            label = "anomaly" if int(item["label"]) == 1 else "normal"
        if not sensors or label is None:
            continue
        history.append({
            "window_id": str(item.get("window_id")),
            "outcome_label": str(label),
            "sensors": sensors,
        })

    output = Path(args.vault_data) / "state" / "rolling_windows" / f"{args.source}_gte_history.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "source": args.source,
        "seeded_from": str(Path(args.holdout).resolve()),
        "split": "train_only",
        "holdout_sha256": payload.get("holdout_sha256"),
        "history": history[-args.max:],
    }, indent=1), encoding="utf-8")

    anomalies = sum(1 for item in history if item["outcome_label"] == "anomaly")
    print(json.dumps({
        "output": str(output),
        "source": args.source,
        "seeded_windows": len(history),
        "anomaly_windows": anomalies,
        "normal_windows": len(history) - anomalies,
        "split": "train_only",
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

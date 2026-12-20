"""Mock geometry/GTE engine for smoke-testing the public eval clients (probe.py,
eval_external_events.py) without the private engine.

Implements the public HTTP contract of the real engine on 127.0.0.1:5002 with
deterministic, stdlib-only responses shaped exactly like the real ones:

    GET  /health
    POST /predict          {"window": [...], "k": int, "source": str}
    POST /gte/score        {"window": {"sensors": {tag: [...]}}, "history": [...], "k": int, ...}
    POST /external/score   {"windows": {source: [...]}, "k": int, ...}

Run locally:  python mock_engine.py
Or in Docker:  docker compose up   (docker-compose.yml)

Deterministic: features are computed from the window (mean/std/min/max/lag1/range),
so the same input always yields the same response.
"""
import math
import os

from flask import Flask, jsonify, request

HOST = os.getenv("MOCK_ENGINE_HOST", "127.0.0.1")
PORT = int(os.getenv("MOCK_ENGINE_PORT", "5002"))

app = Flask(__name__)


def window_features(values):
    n = len(values)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    std = math.sqrt(var)
    lag1 = 0.0
    if n > 1 and std > 0:
        lag1 = sum((values[i] - mean) * (values[i + 1] - mean) for i in range(n - 1)) / (n * var)
    return [mean, std, min(values), max(values), lag1, max(values) - min(values)]


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "healthy",
        "history_size": 0,
        "history_source": "mock",
        "router_alert_ratio": 2.0,
        "router_allow_alert": False,
        "router_config_loaded": False,
        "engine": "mock",
    })


@app.route("/predict", methods=["POST"])
def predict():
    data = request.get_json(force=True) or {}
    window = data.get("window")
    if not isinstance(window, (list, tuple)) or not window:
        return jsonify({"error": "'window' must be a non-empty list of numbers"}), 400
    values = [float(v) for v in window]
    features = window_features(values)
    # deterministic pseudo score in [0,1): anomaly-ish when std is high vs mean scale
    score = (abs(features[1]) % 1.0)
    return jsonify({
        "prediction": int(score > 0.9),
        "confidence": round(1.0 - score, 4),
        "n_neighbors": int(data.get("k") or 20),
        "features": features,
        "regime_shift": False,
        "coupled_streams": [],
        "status": "ok",
    })


@app.route("/gte/score", methods=["POST"])
def gte_score():
    data = request.get_json(force=True) or {}
    sensors = (data.get("window") or {}).get("sensors") or {}
    tags = {}
    feats = []
    for tag, values in sensors.items():
        values = [float(v) for v in values]
        f = window_features(values)
        feats.extend(f)
        tags[tag] = {"closeness_normal": round(1.0 + f[1] % 1.0, 4),
                     "closeness_anomaly": round(3.0 + f[1] % 1.0, 4),
                     "anomaly_score": round(f[1] % 1.0, 4)}
    return jsonify({
        "closeness": 1.0,
        "agreement": 0.9,
        "verdict": "trust",
        "neighbor_ids": [],
        "closeness_neighbor_ids": [],
        "majority_label": "normal",
        "closeness_basis": "mock",
        "agreement_basis": "mock",
        "features": feats[:10],
        "per_tag": tags,
        "status": "ok",
    })


@app.route("/external/score", methods=["POST"])
def external_score():
    data = request.get_json(force=True) or {}
    windows = data.get("windows") or {}
    per_tag = {}
    for source, values in windows.items():
        values = [float(v) for v in values]
        f = window_features(values)
        per_tag[source] = {"closeness_normal": round(1.0 + f[1] % 1.0, 4),
                            "closeness_anomaly": round(3.0 + f[1] % 1.0, 4),
                            "anomaly_score": round(f[1] % 1.0, 4)}
    return jsonify({
        "verdict": "trust",
        "anomaly_score": 0.25,
        "closeness_normal": 1.2,
        "closeness_anomaly": 3.4,
        "alert_ratio": 2.0,
        "anomaly_closeness_max": None,
        "allow_alert": False,
        "sources_scored": sorted(per_tag),
        "per_tag": per_tag,
        "history_windows": 0,
        "status": "ok",
        "engine": "mock",
    })


if __name__ == "__main__":
    app.run(host=HOST, port=PORT)

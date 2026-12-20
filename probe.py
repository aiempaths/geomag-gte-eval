import os

import requests, numpy as np
URL = os.getenv("ENGINE_PREDICT_URL", "http://localhost:5002/predict")
rng = np.random.default_rng(0)

def call(w, k=20):
    r = requests.post(URL, json={"window": [float(x) for x in w], "k": k}, timeout=15)
    r.raise_for_status()
    return r.json()

if __name__ == "__main__":
    base = rng.normal(10, 1, 100)
    a, b = call(base), call(base)
    print("keys:", sorted(a))
    print("deterministic:", a == b)
    print("k=5 differs from k=20:", call(base, 5) != a)
    print("flat window:", call(np.full(100, 10.0)))
    print("noisier x5:", call(rng.normal(10, 5, 100)))
    print("shifted +50:", call(base + 50))
    print("sine:", call(10 + np.sin(np.linspace(0, 12, 100))))
    for _ in range(5):
        call(rng.normal(30, 1, 100))
    print("state changed after 5 other calls:", call(base) != a)
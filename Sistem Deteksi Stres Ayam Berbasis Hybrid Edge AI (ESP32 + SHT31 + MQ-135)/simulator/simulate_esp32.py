"""ESP32-S3 Hardware & TinyML Simulator for Firebase Realtime Database testing.

No external pip packages needed (uses Python standard library urllib).
Mirrors the exact Decision Tree rules exported to esp32/model.h.

Usage:
  1. Dry-run lokal (tanpa Firebase):
     python simulator/simulate_esp32.py --demo

  2. Kirim live ke Firebase RTDB:
     python simulator/simulate_esp32.py --url https://PROJECT_ID-default-rtdb.asia-southeast1.firebasedatabase.app

  3. Pilih skenario spesifik (auto | normal | dingin | amonia | heat | bahaya):
     python simulator/simulate_esp32.py --url https://... --scenario bahaya
"""

from __future__ import annotations

import argparse
import json
import random
import time
import urllib.error
import urllib.request


def compute_thi(temp_c: float, humidity_pct: float) -> float:
    return temp_c - ((0.31 - 0.31 * (humidity_pct / 100.0)) * (temp_c - 14.4))


def predict_stress_id(temp_c: float, humidity_pct: float, ammonia_ppm: float) -> int:
    """Exact mirror of esp32/model.h Decision Tree (max_depth=6, 41 nodes)."""
    if temp_c <= 29.235001:
        if ammonia_ppm <= 19.960000:
            if temp_c <= 22.349999:
                if temp_c <= 22.150001:
                    if temp_c <= 22.050000:
                        return 0
                    return 0 if humidity_pct <= 52.900000 else 1
                return 0 if humidity_pct <= 50.650000 else 1
            else:
                if temp_c <= 29.150001:
                    if temp_c <= 29.050000:
                        return 1
                    return 1 if humidity_pct <= 53.599998 else 3
                return 1 if humidity_pct <= 52.400000 else 3
        else:
            return 2 if temp_c <= 28.255000 else 4
    else:
        if ammonia_ppm <= 18.820001:
            if temp_c <= 29.450000:
                if humidity_pct <= 50.150000:
                    if ammonia_ppm <= 5.150000:
                        return 1 if humidity_pct <= 48.800001 else 3
                    return 1
                return 3
            else:
                if humidity_pct <= 45.950001:
                    return 1 if temp_c <= 29.550000 else 3
                return 3
        return 4


ACTIONS = {
    0: {"label": "Dingin",       "exhaust": False, "intake": False, "lampu": True,  "emergency": False},
    1: {"label": "Normal",       "exhaust": False, "intake": False, "lampu": False, "emergency": False},
    2: {"label": "Stres Amonia", "exhaust": True,  "intake": True,  "lampu": False, "emergency": False},
    3: {"label": "Heat Stress",  "exhaust": True,  "intake": True,  "lampu": False, "emergency": False},
    4: {"label": "Bahaya",       "exhaust": True,  "intake": True,  "lampu": False, "emergency": True},
}

SCENARIO_RANGES = {
    "normal": (25.0, 27.5, 55.0, 68.0, 4.0, 12.0),
    "dingin": (18.5, 21.2, 62.0, 78.0, 3.0, 10.0),
    "amonia": (24.5, 27.0, 62.0, 76.0, 24.0, 42.0),
    "heat":   (31.0, 35.5, 65.0, 82.0, 6.0, 15.0),
    "bahaya": (32.5, 36.5, 72.0, 88.0, 28.0, 52.0),
}
AUTO_CYCLE = ["normal", "normal", "dingin", "amonia", "heat", "bahaya"]


def firebase_request(base_url: str, path: str, method: str = "GET", data: dict | None = None, auth: str = "") -> dict | None:
    url = base_url.rstrip("/") + path + ".json"
    if auth:
        url += f"?auth={auth}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw and raw != "null" else None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"  [Firebase Warning] {method} {path} gagal: {exc}")
        return None


def sample_sensor(scenario: str, step: int) -> tuple[float, float, float]:
    key = AUTO_CYCLE[(step // 4) % len(AUTO_CYCLE)] if scenario == "auto" else scenario
    t_lo, t_hi, h_lo, h_hi, a_lo, a_hi = SCENARIO_RANGES[key]
    return (
        round(random.uniform(t_lo, t_hi), 2),
        round(random.uniform(h_lo, h_hi), 2),
        round(random.uniform(a_lo, a_hi), 2),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulator ESP32-S3 TinyML untuk Smart Chicken Coop")
    parser.add_argument("--url", default="", help="Firebase RTDB URL (https://...-default-rtdb...firebasedatabase.app)")
    parser.add_argument("--auth", default="", help="Opsional: Firebase auth token / secret")
    parser.add_argument("--scenario", choices=["auto", *SCENARIO_RANGES.keys()], default="auto")
    parser.add_argument("--interval", type=float, default=3.0, help="Interval kirim data dalam detik (default: 3)")
    parser.add_argument("--demo", action="store_true", help="Mode dry-run lokal tanpa kirim ke Firebase")
    parser.add_argument("--steps", type=int, default=0, help="Batasi jumlah iterasi (0 = jalan terus)")
    args = parser.parse_args()

    use_firebase = bool(args.url) and not args.demo
    print("=== ESP32-S3 TinyML Simulator ===")
    print(f"Mode     : {'LIVE Firebase -> ' + args.url if use_firebase else 'DRY-RUN Lokal (--demo)'}")
    print(f"Skenario : {args.scenario} | Interval: {args.interval}s\n")

    start_ts = time.time()
    step = 0
    try:
        while args.steps == 0 or step < args.steps:
            temp_c, hum_pct, nh3_ppm = sample_sensor(args.scenario, step)
            thi = round(compute_thi(temp_c, hum_pct), 2)
            class_id = predict_stress_id(temp_c, hum_pct, nh3_ppm)
            action = ACTIONS[class_id]

            mode = "AUTO"
            exhaust = action["exhaust"]
            intake = action["intake"]
            lampu = action["lampu"]

            if use_firebase:
                ctrl = firebase_request(args.url, "/kandang/control", method="GET", auth=args.auth)
                if isinstance(ctrl, dict) and ctrl.get("mode") == "MANUAL":
                    mode = "MANUAL"
                    exhaust = bool(ctrl.get("manual_exhaust", False))
                    intake = bool(ctrl.get("manual_intake", False))
                    lampu = bool(ctrl.get("manual_lampu", False))

            payload = {
                "suhu": temp_c,
                "kelembapan": hum_pct,
                "amonia_ppm": nh3_ppm,
                "thi": thi,
                "status_id": class_id,
                "kondisi_lingkungan": action["label"],
                "emergency_alert": action["emergency"],
                "mode": mode,
                "exhaust": exhaust,
                "intake": intake,
                "lampu": lampu,
                "mq135_ready": True,
                "uptime_sec": int(time.time() - start_ts),
                "timestamp": int(time.time() * 1000),
                "device": "ESP32-S3-SIMULATOR",
            }

            print(
                f"[#{step+1:03d} | {mode:6s}] T={temp_c:5.2f}°C | RH={hum_pct:5.2f}% | "
                f"NH3={nh3_ppm:5.2f}ppm | THI={thi:5.2f} | AI={action['label']:12s} | "
                f"EXH={int(exhaust)} INT={int(intake)} LMP={int(lampu)}"
            )

            if use_firebase:
                firebase_request(args.url, "/kandang/latest", method="PUT", data=payload, auth=args.auth)
                if step % 3 == 0:
                    firebase_request(args.url, "/kandang/history", method="POST", data=payload, auth=args.auth)

            step += 1
            if args.steps == 0 or step < args.steps:
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nSimulator dihentikan.")


if __name__ == "__main__":
    main()

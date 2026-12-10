from datetime import datetime, timezone
import json
import time
from typing import Any


def evaluate_temperature_breach(
    readings: list[dict[str, Any]],
    zone: str,
    store_status: str,
) -> dict[str, Any]:
    """Evaluate readings for a sustained breach in fridge (2-8 C) or room (<=25 C)."""
    if not readings:
        return {"breach": False, "reason": "No sensor readings received", "tier": None}

    temps = [float(r["temp_c"]) for r in readings]
    latest_temp = temps[-1]
    clean_zone = zone.lower().strip()
    clean_status = store_status.lower().strip()

    if clean_zone == "fridge":
        out_of_range = [t for t in temps if t < 2.0 or t > 8.0]
        latest_bad = latest_temp < 2.0 or latest_temp > 8.0
        limit_range = "2-8 C"
    else:
        out_of_range = [t for t in temps if t > 25.0]
        latest_bad = latest_temp > 25.0
        limit_range = "<= 25 C"

    sustained = len(out_of_range) >= 2 and latest_bad
    if not sustained:
        return {
            "breach": False,
            "zone": clean_zone,
            "latest_temp_c": latest_temp,
            "limit": limit_range,
            "reason": "Brief fluctuation or door blip; not a sustained breach.",
            "tier": None,
        }

    tier = "TIER_2_REMOTE_ADMIN" if clean_status == "closed" else "TIER_1_LOCAL_BUZZER"
    return {
        "breach": True,
        "zone": clean_zone,
        "latest_temp_c": latest_temp,
        "trajectory_c": temps,
        "breach_samples": len(out_of_range),
        "limit": limit_range,
        "store_status": clean_status,
        "tier": tier,
    }


def read_serial_batch(
    port: str,
    baudrate: int = 9600,
    count: int = 3,
    timeout_s: float = 2.0,
) -> list[dict[str, Any]]:
    """Read JSON sensor lines from Arduino if connected; return [] safely if not."""
    try:
        import serial  # type: ignore
    except ImportError:
        return []

    samples: list[dict[str, Any]] = []
    try:
        with serial.Serial(port, baudrate, timeout=timeout_s) as ser:
            deadline = time.monotonic() + max(5.0, count * 6.0 + 2.0)
            while len(samples) < count and time.monotonic() < deadline:
                raw = ser.readline().decode("utf-8", errors="ignore").strip()
                if not raw:
                    continue
                item = json.loads(raw)
                item.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
                samples.append(item)
    except Exception:
        return []

    return samples
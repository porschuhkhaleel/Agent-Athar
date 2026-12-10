"""Cold-chain telemetry: breach detection on stored readings, serial I/O to the Arduino node.

Safe ranges: fridge 2-8 C, room max 25 C.
Sustained breach = the latest readings are out of range for at least SUSTAINED_READINGS
consecutive readings AND at least SUSTAINED_MINUTES. Shorter excursions (a door opened
for a moment) are reported as a blip and ignored.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import time
from typing import Any

SUSTAINED_READINGS = 3
SUSTAINED_MINUTES = 10.0
LIMITS = {"fridge": (2.0, 8.0), "room": (None, 25.0)}


def limit_text(zone: str) -> str:
    lo, hi = LIMITS.get(zone, (None, 25.0))
    return f"{lo:g}-{hi:g} C" if lo is not None else f"max {hi:g} C"


def out_of_range(zone: str, temp_c: float) -> bool:
    lo, hi = LIMITS.get(zone, (None, 25.0))
    return (lo is not None and temp_c < lo) or (hi is not None and temp_c > hi)


def _ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def evaluate_zone(readings: list[dict[str, Any]], zone: str) -> dict[str, Any]:
    """`readings` in arrival order (oldest first) for one zone. Looks at the current out-of-range streak."""
    if not readings:
        return {"zone": zone, "status": "NO_DATA", "breach": False, "reason": "No readings for this zone yet."}
    latest = readings[-1]
    streak: list[dict[str, Any]] = []
    for r in reversed(readings):
        if out_of_range(zone, float(r["temp_c"])):
            streak.append(r)
        else:
            break
    streak.reverse()
    base = {"zone": zone, "limit": limit_text(zone), "latest_temp_c": float(latest["temp_c"]),
            "latest_at": latest["recorded_at"], "source_mode": latest.get("source_mode")}
    if not streak:
        recent_blip = any(out_of_range(zone, float(r["temp_c"])) for r in readings[-6:])
        return {**base, "status": "OK", "breach": False,
                "reason": "In range" + (" (an earlier short excursion recovered: treated as a door blip)" if recent_blip else ".")}
    stamps = [_ts(r["recorded_at"]) for r in streak]  # readings are in arrival order; duration spans their timestamps
    minutes = (max(stamps) - min(stamps)).total_seconds() / 60.0
    info = {**base, "trajectory_c": [float(r["temp_c"]) for r in streak], "breach_readings": len(streak),
            "duration_min": round(minutes, 1), "started_at": min(stamps).isoformat()}
    if len(streak) >= SUSTAINED_READINGS and minutes >= SUSTAINED_MINUTES:
        return {**info, "status": "BREACH", "breach": True,
                "reason": f"Out of range for {len(streak)} readings over {minutes:.0f} min (sustained)."}
    return {**info, "status": "EXCURSION", "breach": False,
            "reason": f"Out of range for {len(streak)} reading(s) over {minutes:.0f} min: too short to call a breach yet "
                      f"(needs {SUSTAINED_READINGS} readings and {SUSTAINED_MINUTES:.0f} min). Treated as a door blip for now."}


def read_serial_batch(port: str, baudrate: int = 9600, count: int = 3, timeout_s: float = 2.0) -> dict[str, Any]:
    """Read JSON lines from the Arduino. Returns {"samples": [...], "error": str|None}. Never raises."""
    try:
        import serial  # type: ignore
    except ImportError:
        return {"samples": [], "error": "pyserial is not installed"}
    samples: list[dict[str, Any]] = []
    try:
        with serial.Serial(port, baudrate, timeout=timeout_s) as ser:
            deadline = time.monotonic() + max(5.0, count * 6.0 + 2.0)
            while len(samples) < count and time.monotonic() < deadline:
                raw = ser.readline().decode("utf-8", errors="ignore").strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except json.JSONDecodeError:
                    continue  # partial line on connect
                if isinstance(item, dict) and "temp_c" in item:
                    samples.append(item)
    except Exception as exc:  # port missing, permission denied, unplugged
        return {"samples": samples, "error": f"{type(exc).__name__}: {exc}"}
    return {"samples": samples, "error": None if samples else "no readings received before timeout"}


def send_serial_command(port: str, baudrate: int, command: str) -> dict[str, Any]:
    """Send BUZZ_ON / BUZZ_OFF to the Arduino sketch. Never raises."""
    try:
        import serial  # type: ignore
        with serial.Serial(port, baudrate, timeout=2) as ser:
            time.sleep(2.0)  # the board resets when the port opens
            ser.write((command + "\n").encode("ascii"))
            ser.flush()
        return {"ok": True, "command": command, "port": port}
    except Exception as exc:
        return {"ok": False, "command": command, "port": port, "error": f"{type(exc).__name__}: {exc}"}

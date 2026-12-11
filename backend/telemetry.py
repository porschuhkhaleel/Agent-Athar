"""Cold-chain telemetry: breach detection on stored readings, serial I/O to the Arduino node.

Safe ranges: fridge 2-8 C, room max 25 C.
Sustained breach = the latest readings are out of range for at least SUSTAINED_READINGS
consecutive readings AND at least SUSTAINED_MINUTES. Shorter excursions (a door opened
for a moment) are reported as a blip and ignored.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import threading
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


class SerialLink:
    """One persistent connection to the Arduino.

    A COM port can only be open once, and the board resets every time the port is opened, so readings,
    BUZZ_ON and BUZZ_OFF all share this single connection. Never raises.
    """

    def __init__(self) -> None:
        self._ser: Any = None
        self._key: tuple[str, int] | None = None
        self._lock = threading.Lock()
        self.last_error: str | None = None

    def _ensure(self, port: str, baudrate: int) -> None:
        if self._ser is not None and self._key == (port, baudrate):
            return
        self._close()
        import serial  # type: ignore
        self._ser = serial.Serial(port, baudrate, timeout=1)
        self._key = (port, baudrate)
        time.sleep(2.0)  # the board resets when the port opens

    def _close(self) -> None:
        try:
            if self._ser is not None:
                self._ser.close()
        except Exception:
            pass
        self._ser, self._key = None, None

    def read_sample(self, port: str, baudrate: int) -> dict[str, Any] | None:
        """Read one line; return it if it is a reading packet, else None."""
        with self._lock:
            try:
                self._ensure(port, baudrate)
                raw = self._ser.readline().decode("utf-8", errors="ignore").strip()
                self.last_error = None
            except Exception as exc:  # port missing, permission denied, unplugged, pyserial missing
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._close()
                return None
        if not raw:
            return None
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            return None  # partial line on connect
        return item if isinstance(item, dict) and "temp_c" in item else None

    def write(self, port: str, baudrate: int, command: str) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure(port, baudrate)
                self._ser.write((command + "\n").encode("ascii"))
                self._ser.flush()
                return {"ok": True, "command": command, "port": port}
            except Exception as exc:
                self._close()
                self.last_error = f"{type(exc).__name__}: {exc}"
                return {"ok": False, "command": command, "port": port, "error": self.last_error}


LINK = SerialLink()


def read_serial_batch(port: str, baudrate: int = 9600, count: int = 3, timeout_s: float = 2.0) -> dict[str, Any]:
    """Read `count` JSON readings from the Arduino. Returns {"samples": [...], "error": str|None}. Never raises."""
    samples: list[dict[str, Any]] = []
    deadline = time.monotonic() + max(5.0, count * 6.0 + 2.0)
    while len(samples) < count and time.monotonic() < deadline:
        item = LINK.read_sample(port, baudrate)
        if item:
            samples.append(item)
        elif LINK.last_error:
            return {"samples": samples, "error": LINK.last_error}
    return {"samples": samples, "error": None if samples else "no readings received before timeout"}


def send_serial_command(port: str, baudrate: int, command: str) -> dict[str, Any]:
    """Send BUZZ_ON / BUZZ_OFF to the Arduino sketch over the shared connection. Never raises."""
    return LINK.write(port, baudrate, command)

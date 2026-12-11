"""Autonomous background monitor: keeps the agent working without the dashboard.

Started with the backend (set BACKGROUND_AGENT=false to turn it off). Every cycle it:
  1. SENSOR_MODE=serial: reads the Arduino every SENSOR_POLL_SECONDS (default 5) and stores the readings.
  2. Every COLD_CHAIN_CHECK_SECONDS (default 30): if a zone has a sustained breach and no alarm yet, or a local
     alarm is due for escalation (store closed, or unacknowledged for 5 minutes), it runs the agent with a
     cold-chain goal. The agent raises the alarm, escalates it and proposes a quarantine (approval still required).
  3. Every INBOX_CHECK_SECONDS (default 60): if a new export file was dropped in data/inbox/, it runs the agent
     with the full composite goal (audit -> forecast/bundle -> expiry triage -> cold chain).
Nothing irreversible happens here: every document, stock change and message still waits for a pharmacist.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import threading
import time
from typing import Any

from backend import config
from backend.db import connect, db_session, get_state, set_state
from backend.telemetry import LINK, evaluate_zone

log = logging.getLogger("athar.worker")

COLD_GOAL = "Background monitor: check fridge and room temperature (cold chain)"
INBOX_GOAL = "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity (new file in inbox)"
VALID_TEMP = (-40.0, 80.0)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def enabled() -> bool:
    return (os.getenv("BACKGROUND_AGENT") or "true").strip().lower() not in ("0", "false", "no", "off")


def store_serial_samples(conn, samples: list[dict[str, Any]]) -> int:
    """Store Arduino readings (impossible values are dropped, never guessed). Returns how many were stored."""
    store = get_state(conn, "store_status", "open")
    n = 0
    for s in samples:
        try:
            t = float(s["temp_c"])
        except (KeyError, TypeError, ValueError):
            continue
        if not VALID_TEMP[0] <= t <= VALID_TEMP[1]:
            continue
        zone = str(s.get("zone") or "fridge")
        if zone not in ("fridge", "room"):
            continue
        try:
            hum = float(s.get("humidity_pct") or 0)
        except (TypeError, ValueError):
            hum = 0.0
        conn.execute("INSERT INTO sensor_readings (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at, location) "
                     "VALUES (?, ?, ?, ?, 'serial', ?, 'BR-1')", (zone, t, hum, store, _now()))
        n += 1
    return n


def cold_chain_due(conn) -> list[str]:
    """Zones where the agent must act now: a new sustained breach, or a local alarm that must escalate."""
    from backend.tools import ESCALATE_AFTER_MIN, ZONES, _readings  # local import: tools imports heavy modules

    store = get_state(conn, "store_status", "open")
    due = []
    for z in ZONES:
        ev = evaluate_zone(_readings(conn, z), z)
        if not ev.get("breach"):
            continue
        active = conn.execute("SELECT tier, created_at FROM alarms WHERE zone = ? AND status = 'ACTIVE' ORDER BY id DESC LIMIT 1",
                              (z,)).fetchone()
        if active is None:
            due.append(z)
        elif active["tier"] == "TIER_1_LOCAL_BUZZER":
            age_min = (datetime.now(timezone.utc) - datetime.fromisoformat(active["created_at"])).total_seconds() / 60
            if store == "closed" or age_min >= ESCALATE_AFTER_MIN:
                due.append(z)
    return due


def _inbox_signature(path) -> str:
    st = path.stat()
    return f"{path.name}|{st.st_size}|{int(st.st_mtime)}"


def new_inbox_files(conn) -> list[str]:
    """Inbox files that have not yet triggered a full agent run (even if another run already audited them)."""
    seen = set(json.loads(get_state(conn, "inbox_handled", "[]")))
    folder = config.INBOX_DIR
    if not folder.is_dir():
        return []
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".json", ".tsv", ".txt"))
    return [_inbox_signature(p) for p in files if _inbox_signature(p) not in seen]


def mark_inbox_handled(conn, signatures: list[str]) -> None:
    seen = json.loads(get_state(conn, "inbox_handled", "[]"))
    set_state(conn, "inbox_handled", json.dumps(sorted(set(seen) | set(signatures))))


class Monitor:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status: dict[str, Any] = {"running": False, "last_cycle": None, "last_action": None, "last_error": None,
                                       "serial_error": None}

    # One cycle; separated so it can be tested without threads.
    def cycle(self, do_serial: bool, do_cold: bool, do_inbox: bool) -> list[str]:
        from backend.planner import run_agent  # local import avoids a cycle at startup

        actions: list[str] = []
        if do_serial and config.sensor_mode() == "serial":
            port = (os.getenv("SERIAL_PORT") or "COM3").strip()
            sample = LINK.read_sample(port, int(os.getenv("SERIAL_BAUDRATE", "9600")))
            self.status["serial_error"] = LINK.last_error
            if sample:
                with db_session(self.db_path) as c:
                    store_serial_samples(c, [sample])
        if do_inbox:
            config.INBOX_DIR.mkdir(parents=True, exist_ok=True)
            with db_session(self.db_path) as c:
                new = new_inbox_files(c)
            if new:
                run = run_agent(self.db_path, INBOX_GOAL, "scheduled_inbox")
                with db_session(self.db_path) as c:
                    mark_inbox_handled(c, new)
                actions.append(f"inbox file ({', '.join(s.split('|')[0] for s in new)}): run #{run.get('run_id')}")
        if do_cold:
            conn = connect(self.db_path)
            try:
                zones = cold_chain_due(conn)
            finally:
                conn.close()
            if zones:
                run = run_agent(self.db_path, COLD_GOAL, "background_sensor")
                actions.append(f"cold chain ({', '.join(zones)}): run #{run.get('run_id')}")
        self.status["last_cycle"] = _now()
        if actions:
            self.status["last_action"] = f"{_now()} {'; '.join(actions)}"
        return actions

    def _loop(self) -> None:
        poll_s = _env_int("SENSOR_POLL_SECONDS", 5)
        cold_s = _env_int("COLD_CHAIN_CHECK_SECONDS", 30)
        inbox_s = _env_int("INBOX_CHECK_SECONDS", 60)
        last = {"serial": 0.0, "cold": 0.0, "inbox": 0.0}
        while not self._stop.is_set():
            now = time.monotonic()
            due = {k: now - last[k] >= s for k, s in (("serial", poll_s), ("cold", cold_s), ("inbox", inbox_s))}
            if any(due.values()):
                try:
                    self.cycle(due["serial"], due["cold"], due["inbox"])
                    self.status["last_error"] = None
                except Exception as exc:  # never let the monitor die; record and keep going
                    self.status["last_error"] = f"{type(exc).__name__}: {exc}"
                    log.exception("background monitor cycle failed")
                for k, d in due.items():
                    if d:
                        last[k] = now
            self._stop.wait(1.0)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="athar-monitor", daemon=True)
        self._thread.start()
        self.status["running"] = True

    def stop(self) -> None:
        self._stop.set()
        self.status["running"] = False

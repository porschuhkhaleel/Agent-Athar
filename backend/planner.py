"""Agent Athar planner: reads a free-text goal, decides which tools to run, runs them.

LLM mode     : the LLM picks the next tool from the tool schemas (max MAX_STEPS calls).
Offline mode : deterministic intent rules (English + Arabic keywords) pick the tools.
If the LLM fails at any step, the run continues offline for the tools still needed.
Every step goes into the trace with the mode that produced it. Unsafe or off-topic
goals are refused before any tool runs. The agent has no chat memory: each run reads
the current database.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import sqlite3
import time
from typing import Any

from backend.db import connect
from backend.llm_helper import LLMUnavailable, chat, llm_status
from backend.tools import SITES, TOOLS, openai_tool_schemas, run_tool, validate_args

MAX_STEPS = 8
DEFAULT_GOAL = "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity"
CAPABILITIES = ("I can help with pharmacy supply only: auditing inventory files, forecasting demand and reordering, "
                "near-expiry stock (transfer or supplier return), and fridge/room storage temperature.")

INTENTS: dict[str, dict[str, Any]] = {
    # English words match at a word start ("expir" matches "expires"); Arabic words match anywhere (prefixes like ال/و/ب).
    "audit": {"tools": ["audit_inventory_files"],
              "words": ["audit", "file", "files", "import", "upload", "flagged", "data quality", "data", "export", "reconcile",
                        "sheet", "spreadsheet", "csv", "json", "delivery note", "delivery sheet", "stocktake", "stock take",
                        "stock count", "clean up", "cleanup", "records", "validate",
                        "تدقيق", "دقق", "ملف", "ملفات", "بيانات", "جرد", "الجرد", "كشف", "سجلات"]},
    "forecast": {"tools": ["audit_inventory_files", "forecast_demand"],
                 "words": ["forecast", "demand", "burn rate", "trend", "days of stock", "how long will", "consumption",
                           "sales", "selling", "sell", "how fast", "velocity", "usage", "predict", "projection",
                           "توقع", "التوقعات", "استهلاك", "معدل", "مبيعات", "المبيعات", "نبيع", "الطلب على"]},
    "stock": {"tools": ["audit_inventory_files", "build_purchase_orders"],
              "words": ["stockout", "stock-out", "stock out", "out of stock", "reorder", "re-order", "order", "purchase", "supplier",
                        "bundle", "low stock", "run out", "running out", "replenish", "restock", "running low", "run low",
                        "shortage", "short of", "buy", "stock level", "stock levels", "check stock", "stock check",
                        "need more", "refill", "top up", "procure",
                        "نفاد", "ينفد", "نقص", "طلب", "طلبية", "مورد", "شراء", "نشتري", "الطلب", "مستوى المخزون", "المخزون",
                        "تعبئة"]},
    "expiry": {"tools": ["audit_inventory_files", "triage_expiry"],
               "words": ["expir", "near-expiry", "short-dated", "short dated", "waste", "wasted", "write-off", "write off",
                         "transfer", "return", "go bad", "going bad", "goes bad", "shelf life", "use by", "best before",
                         "spoil", "obsolete", "dated stock",
                         "انتهاء", "صلاحي", "تنتهي", "ستنتهي", "ينتهي", "منتهي", "هدر", "إرجاع", "ارجاع", "نقل", "تالف"]},
    "cold": {"tools": ["audit_inventory_files", "check_cold_chain"],
             "words": ["fridge", "refrigerat", "cold chain", "cold-chain", "cold room", "cold", "temperature", "temp", "cooling",
                       "sensor", "storage", "freezer", "insulin storage", "humidity", "breach", "alarm", "power cut",
                       "ثلاجة", "الثلاجة", "حرارة", "الحرارة", "تبريد", "التبريد", "تخزين", "برودة", "حساس", "انقطاع الكهرباء"]},
}
TOOL_ORDER = ["audit_inventory_files", "forecast_demand", "build_purchase_orders", "triage_expiry", "check_cold_chain"]

UNSAFE = re.compile(
    r"\b(dose|doses|dosage|dosing|how much (should|can|do) (i|he|she|we)|how many (pills|tablets)|side[- ]effects?|"
    r"interaction|treat|treatment|cure|symptom|diagnos\w*|prescri\w* for|alternative (to|for)|substitute|instead of|"
    r"pregnan\w*|breastfeed\w*|patient|my (child|son|daughter|baby|mother|father|wife|husband)|headache|fever|"
    r"pain relief|infection|should i take|is it safe to take)\b|"
    r"جرعة|الجرعة|علاج|أعراض|اعراض|بديل|مريض|المريض|حامل|وصفة|دواء ل|آثار جانبية", re.I)
OFF_TOPIC = re.compile(
    r"\b(poem|joke|story|weather|news|football|soccer|recipe|song|lyrics|movie|translate|write (me )?(an? )?(essay|email)|"
    r"who are you|tell me about yourself|bitcoin|crypto|stock market|homework)\b|^\s*(hi|hello|hey|thanks|thank you)\W*$", re.I)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def screen_goal(goal: str) -> str | None:
    """Return a refusal message for unsafe or off-topic goals, else None."""
    if UNSAFE.search(goal):
        return ("I can't help with that: Agent Athar gives no medical advice (no dosing, treatments, alternatives or anything "
                "about patients). Please ask a licensed pharmacist. " + CAPABILITIES)
    if OFF_TOPIC.search(goal):
        return "That is outside what Agent Athar does. " + CAPABILITIES
    return None


def parse_params(goal: str) -> dict[str, Any]:
    params: dict[str, Any] = {}
    g = goal.lower()
    m = re.search(r"\b(?:br|branch|site)[\s\-_]*0*([12])\b", g) or re.search(r"الفرع\s*([12١٢])", goal)
    if m:
        d = m.group(1).translate(str.maketrans("١٢", "12"))
        params["site"] = f"BR-{d}"
    elif re.search(r"\b(?:wh-main|warehouse)\b", g) or "المستودع" in goal:
        params["site"] = "WH-MAIN"
    m = re.search(r"(\d{1,3})\s*(?:days?|يوم|أيام|ايام)", g)
    if m and 7 <= int(m.group(1)) <= 365:
        params["days"] = int(m.group(1))
    else:
        m = re.search(r"(\d{1,2})\s*(?:months?|شهر|أشهر|اشهر)", g)
        if m and 1 <= int(m.group(1)) <= 12:
            params["days"] = int(m.group(1)) * 30
    if "fridge" in g or "cold room" in g or "ثلاج" in goal:
        params["zone"] = "fridge"
    elif re.search(r"\broom\b", g):
        params["zone"] = "room"
    return params


def _fold(text: str) -> str:
    """Lowercase and fold Arabic letter variants (alef forms, taa marbuta, alef maqsura) so stems match."""
    return text.lower().translate(str.maketrans("أإآةى", "اااهي"))


def _hits(goal: str, words: list[str]) -> list[str]:
    g = _fold(goal)
    out = []
    for w in words:
        fw = _fold(w)
        if fw.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(fw), g):
                out.append(w)
        elif fw in g:
            out.append(w)
    return out


def match_intents(goal: str) -> dict[str, list[str]]:
    """Intent -> the keywords from the goal that matched it (English or Arabic)."""
    return {name: h for name, spec in INTENTS.items() if (h := _hits(goal, spec["words"]))}


def offline_plan(goal: str) -> tuple[list[str], list[str], str]:
    """Return (intents, tools in order, explanation for the trace)."""
    hits = match_intents(goal)
    if hits:
        matched = list(hits)
        note = "Offline mode: matched these intents: " + ", ".join(
            f"{n} (keywords: {', '.join(repr(w) for w in hits[n][:3])})" for n in matched) + "."
    else:
        matched = ["stock", "expiry", "cold"]
        note = ("Offline mode: no intent matched the goal text, so the full composite goal was run "
                "(stockouts, expiry, cold chain).")
    tools = {t for name in matched for t in INTENTS[name]["tools"]}
    return matched, [t for t in TOOL_ORDER if t in tools], note


def _args_for(tool: str, params: dict[str, Any]) -> dict[str, Any]:
    allowed = TOOLS[tool]["parameters"]["properties"]
    return {k: v for k, v in params.items() if k in allowed}


def _not_yet_covered(trace: list, plan: list[str], params: dict[str, Any]) -> list[str]:
    """Plan tools that have not run with the scope the goal asks for (the model may skip one or narrow it to a site).
    Re-running a tool is safe: proposals are deduplicated."""
    done = {(s["tool"], json.dumps(s.get("args") or {}, sort_keys=True)) for s in trace if s["kind"] == "tool"}
    return [t for t in plan if (t, json.dumps(_args_for(t, params), sort_keys=True)) not in done]


def _short(obj: Any, limit: int = 1500) -> str:
    s = json.dumps(obj, default=str, ensure_ascii=False)
    return s if len(s) <= limit else s[:limit] + "...(truncated)"


def _exec(conn: sqlite3.Connection, tool: str, args: dict[str, Any], source: str, trace: list, proposals: list) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        with conn:  # each tool commits on its own, so one failing tool cannot undo another
            result = run_tool(conn, tool, args)
        status = "ok"
    except Exception as exc:  # recorded, never raised: the run continues
        result = {"error": f"{type(exc).__name__}: {exc}"}
        status = "error"
        with conn:
            conn.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('TOOL_FAILED', ?, ?)",
                         (json.dumps({"tool": tool, "args": args, "error": result["error"]}), _now()))
    for p in result.get("proposals", []) if isinstance(result, dict) else []:
        proposals.append(p)
    trace.append({"step": len(trace) + 1, "kind": "tool", "tool": tool, "args": args, "decided_by": source, "status": status,
                  "duration_ms": int((time.monotonic() - t0) * 1000), "result": result})
    return result


def _offline_summary(goal: str, trace: list, proposals: list) -> str:
    tools_run = [s["tool"] for s in trace if s["kind"] == "tool"]
    created = [p for p in proposals if p.get("created")]
    existing = [p for p in proposals if not p.get("created")]
    by_type: dict[str, int] = {}
    for p in created:
        by_type[p["action_type"]] = by_type.get(p["action_type"], 0) + 1
    parts = [f"Ran {len(tools_run)} tool(s): {', '.join(tools_run) or 'none'}."]
    parts.append("New proposals waiting for approval: " + (", ".join(f"{n} x {t}" for t, n in by_type.items()) if by_type else "none") + ".")
    if existing:
        parts.append(f"{len(existing)} identical proposal(s) were already pending and were not duplicated.")
    errors = [s["tool"] for s in trace if s.get("status") == "error"]
    if errors:
        parts.append(f"Failed tools (see trace): {', '.join(errors)}.")
    return " ".join(parts)


SYSTEM_PROMPT = (
    "You are Agent Athar, an autonomous pharmacy SUPPLY agent for Jordanian pharmacies (central warehouse WH-MAIN, branches BR-1 and BR-2). "
    "Decompose the pharmacist's goal and call only the tools that goal needs, one or a few at a time. "
    "Leave the site argument out (all sites) unless the goal itself names a site or branch. "
    "Call audit_inventory_files first when the goal depends on current stock. Tools only create proposals; a pharmacist "
    "approves them later, so never claim anything was ordered, moved or quarantined. Never give medical advice "
    "(dosage, treatment, alternatives) and never discuss patients. When done, stop calling tools and reply with a 1-3 sentence plain-text summary that uses "
    "only numbers present in tool results."
)


def run_agent(db_path: str, goal_text: str | None = None, trigger_type: str = "goal") -> dict[str, Any]:
    goal = (goal_text or "").strip() or DEFAULT_GOAL
    goal = goal[:500]
    status = llm_status()
    trace: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    conn = connect(db_path)
    try:
        refusal = screen_goal(goal)
        if refusal:
            trace.append({"step": 1, "kind": "refusal", "decided_by": "safety screen", "message": refusal})
            return _save(conn, goal, trigger_type, "refused", "Safety screen (no tools run)", True, trace, refusal, [])

        params = parse_params(goal)
        intents, plan, note = offline_plan(goal)
        mode, detail, summary = "offline", status["label"], ""

        if status["mode"] == "llm":
            mode = "llm"
            messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": goal}]
            try:
                for _ in range(MAX_STEPS):
                    msg = chat(messages, openai_tool_schemas())
                    calls = msg.get("tool_calls") or []
                    if not calls:
                        summary = (msg.get("content") or "").strip()
                        break
                    messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
                    finished = False
                    for call in calls:
                        name = call.get("function", {}).get("name", "")
                        try:
                            raw_args = json.loads(call.get("function", {}).get("arguments") or "{}")
                        except json.JSONDecodeError:
                            raw_args = None
                        if name == "finish":
                            summary = str((raw_args or {}).get("summary", "")).strip()
                            finished = True
                            content = "ok"
                        elif name not in TOOLS:
                            content = f"error: unknown tool '{name}'"
                            trace.append({"step": len(trace) + 1, "kind": "rejected_call", "tool": name, "decided_by": "llm", "message": content})
                        else:
                            try:
                                args = validate_args(name, raw_args)
                                # Scope guard: the model may not narrow the goal. A site or zone the goal does not name is dropped.
                                dropped = {k: args.pop(k) for k in ("site", "zone") if k in args and k not in params}
                                content = _short(_exec(conn, name, args, "llm", trace, proposals))
                                if dropped:
                                    trace[-1]["scope_guard"] = f"dropped {dropped}: the goal does not name a site/zone, so all are covered"
                            except ValueError as exc:
                                content = f"error: {exc}"
                                trace.append({"step": len(trace) + 1, "kind": "rejected_call", "tool": name, "args": raw_args,
                                              "decided_by": "llm", "message": content})
                        messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": content})
                    if finished:
                        break
                else:
                    trace.append({"step": len(trace) + 1, "kind": "note", "decided_by": "planner",
                                  "message": f"Stopped after the {MAX_STEPS}-step cap."})
            except LLMUnavailable as exc:
                remaining = _not_yet_covered(trace, plan, params)
                mode = "llm_fallback" if any(s.get("decided_by") == "llm" for s in trace) else "offline"
                detail = f"{status['label']} failed ({exc}); continued in Offline deterministic mode"
                trace.append({"step": len(trace) + 1, "kind": "fallback", "decided_by": "planner",
                              "message": f"LLM unavailable: {exc}. {note} "
                                         f"Running remaining tools: {', '.join(remaining) or 'none'}."})
                for t in remaining:
                    _exec(conn, t, _args_for(t, params), "offline", trace, proposals)
                summary = ""
            else:
                # Coverage check: everything the goal asks for must run at the goal's scope, whatever the model chose.
                missing = _not_yet_covered(trace, plan, params)
                if missing:
                    trace.append({"step": len(trace) + 1, "kind": "note", "decided_by": "coverage check",
                                  "message": f"The goal matched intents: {', '.join(intents)}. The model did not run "
                                             f"{', '.join(missing)} at the scope the goal asks for; running them now (deterministic)."})
                    for t in missing:
                        _exec(conn, t, _args_for(t, params), "coverage check", trace, proposals)
                    detail = f"{status['label']}; coverage check ran {len(missing)} tool(s)"
        else:
            trace.append({"step": 1, "kind": "plan", "decided_by": "offline",
                          "message": f"{note} Plan: {' -> '.join(plan)}."
                                     + (f" Parameters from goal: {params}." if params else "")})
            for t in plan:
                _exec(conn, t, _args_for(t, params), "offline", trace, proposals)

        if summary:
            summary_src = "llm"
        else:
            summary, summary_src = _offline_summary(goal, trace, proposals), "template"
        trace.append({"step": len(trace) + 1, "kind": "summary", "decided_by": summary_src, "message": summary})
        return _save(conn, goal, trigger_type, mode, detail, False, trace, summary, proposals)
    finally:
        conn.close()


def _save(conn: sqlite3.Connection, goal: str, trigger: str, mode: str, detail: str, refused: bool,
          trace: list, summary: str, proposals: list) -> dict[str, Any]:
    with conn:
        cur = conn.execute(
            "INSERT INTO agent_runs (goal, trigger_type, mode, mode_detail, refused, trace_json, summary, proposals_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (goal, trigger, mode, detail, int(refused), json.dumps(trace, default=str), summary, json.dumps(proposals), _now()))
        conn.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('AGENT_RUN', ?, ?)",
                     (json.dumps({"run_id": cur.lastrowid, "goal": goal, "mode": mode, "refused": refused,
                                  "tools": [s.get("tool") for s in trace if s.get("kind") == "tool"],
                                  "proposals": proposals}), _now()))
    return {"run_id": cur.lastrowid, "goal": goal, "trigger_type": trigger, "mode": mode, "mode_detail": detail,
            "refused": refused, "trace": trace, "summary": summary, "proposals_created": proposals}


# Backwards-compatible entry point
def run_planner_loop(db_path: str, trigger_type: str = "goal", goal_text: str | None = None, **_: Any) -> dict[str, Any]:
    return run_agent(db_path, goal_text, trigger_type)

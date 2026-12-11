"""Inventory file audit: reads messy CSV / JSON exports, inserts clean rows, flags the rest.

Never guesses. A row is inserted only when SKU, location, batch, expiry, quantity and a
price can all be established without assumptions. Anything else goes to `flagged_rows`
with every reason found, for a human to fix. Unknown columns are reported, not used.
A file that cannot be read at all is recorded as one flagged row; the parser never raises.
"""
from __future__ import annotations

import calendar
import csv
from datetime import date, datetime, timezone
import difflib
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

HEADER_ALIASES = {
    "sku": ["sku", "item code", "code", "product code", "item no", "item number", "article", "sku code",
            "item id", "product id", "sku id", "article no", "article number", "item sku", "product sku", "ref", "item ref",
            "رمز الصنف", "كود الصنف", "رمز المنتج", "كود", "الرمز", "رقم الصنف"],
    "name": ["name", "description", "product", "product name", "item name", "item", "item description",
             "drug", "drug name", "drug label", "medicine", "product description", "title", "product title", "trade name",
             "اسم الصنف", "الصنف", "اسم المنتج", "الاسم", "اسم الدواء", "الوصف"],
    "batch": ["batch", "batch no", "batch number", "lot", "lot no", "lot number", "batch lot", "batch id", "lot id",
              "batch code", "lot code", "رقم التشغيلة", "التشغيلة", "رقم الدفعة", "الدفعة", "اللوط"],
    "expiry": ["expiry", "exp", "exp date", "expiry date", "expiration", "expiration date", "best before", "expires",
               "use by", "use before", "exp dt", "expiry dt", "expires on", "valid until", "expiry on", "exp on",
               "تاريخ الانتهاء", "تاريخ انتهاء الصلاحية", "الانتهاء", "الصلاحية", "ينتهي في"],
    "quantity": ["qty", "quantity", "qty on hand", "on hand", "stock", "units", "balance", "stock qty", "count",
                 "packs", "boxes", "pack qty", "units on hand", "qty packs", "quantity on hand", "on hand qty",
                 "stock on hand", "soh", "available", "in stock", "qty available", "current stock",
                 "الكمية", "الكمية المتوفرة", "المخزون", "الرصيد", "العدد"],
    "price": ["price", "unit price", "unit cost", "cost", "price jod", "unit price jod", "price per unit",
              "cost pack", "cost per pack", "pack cost", "pack price", "unit price jd", "price jd",
              "السعر", "سعر الوحدة", "التكلفة"],
    "location": ["branch", "site", "location", "store", "branch code", "pharmacy", "branch id", "site code",
                 "store id", "location code", "الفرع", "الموقع", "المستودع"],
}
_ALIAS_LOOKUP = {alias: field for field, aliases in HEADER_ALIASES.items() for alias in aliases}
COUNT_UNITS = {"", "box", "boxes", "pcs", "pc", "piece", "pieces", "unit", "units", "pack", "packs", "ea", "each",
               "علبة", "علب", "عبوة", "عبوات", "حبة", "قطعة", "قطع", "وحدة", "وحدات"}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
ARABIC_MONTHS = {"يناير": 1, "كانون الثاني": 1, "فبراير": 2, "شباط": 2, "مارس": 3, "آذار": 3, "اذار": 3, "أبريل": 4,
                 "ابريل": 4, "نيسان": 4, "مايو": 5, "أيار": 5, "ايار": 5, "يونيو": 6, "حزيران": 6, "يوليو": 7, "تموز": 7,
                 "أغسطس": 8, "اغسطس": 8, "آب": 8, "اب": 8, "سبتمبر": 9, "أيلول": 9, "ايلول": 9, "أكتوبر": 10, "اكتوبر": 10,
                 "تشرين الأول": 10, "تشرين الاول": 10, "نوفمبر": 11, "تشرين الثاني": 11, "ديسمبر": 12, "كانون الأول": 12,
                 "كانون الاول": 12}
SITE_RE = re.compile(r"^(?:br|branch|site)[\s\-_]*0*(\d{1,2})$", re.I)
WAREHOUSE_RE = re.compile(r"^(?:wh|warehouse|main[\s\-_]*warehouse)(?:[\s\-_]*main)?$", re.I)
KNOWN_SITES = {"WH-MAIN", "BR-1", "BR-2"}
NO_BATCH = "NO-BATCH"  # marker for rows imported without a batch number in the source file
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _norm_header(h: Any) -> str:
    h = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(h))  # camelCase: skuCode -> sku Code
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\u0621-\u064a]+", " ", h.lower())).strip()


def map_headers(headers: list[str]) -> tuple[dict[str, str], list[str]]:
    """Return {field: original_header} and the list of unrecognised headers."""
    mapping: dict[str, str] = {}
    ignored: list[str] = []
    for h in headers:
        field = _ALIAS_LOOKUP.get(_norm_header(h))
        if field and field not in mapping:
            mapping[field] = h
        else:
            ignored.append(str(h))
    return mapping, ignored


def normalize_site(value: Any) -> str | None:
    s = str(value or "").strip().translate(ARABIC_DIGITS)
    if WAREHOUSE_RE.match(s) or re.fullmatch(r"(?:ال)?مستودع(?:\s+(?:ال)?رئيسي)?", s):
        return "WH-MAIN"
    m = SITE_RE.match(s) or re.fullmatch(r"(?:ال)?فرع\s*0*(\d{1,2})", s)
    return f"BR-{int(m.group(1))}" if m else None


def _last_day(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _same_product(a: str, b: str) -> bool:
    """File name vs catalogue name: the leading word (the product) must match, or the whole name be very close."""
    head = lambda x: (re.findall(r"[a-z]+", x.lower()) or [""])[0]  # noqa: E731
    ratio = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    return ratio >= 0.85 or (head(a) == head(b) and ratio >= 0.5)


def parse_date(value: Any) -> tuple[date | None, str | None]:
    """Parse an expiry date. Returns (date, None) or (None, reason). Ambiguous dates are not guessed."""
    s = str(value if value is not None else "").strip()
    if not s:
        return None, "missing expiry date"
    s_clean = s.translate(ARABIC_DIGITS).replace("،", " ").replace(",", " ").replace(".", "/").strip()
    for ar, mon in sorted(ARABIC_MONTHS.items(), key=lambda kv: -len(kv[0])):  # "22 كانون الأول 2026" -> "22 dec 2026"
        if ar in s_clean:
            s_clean = re.sub(r"\s+", " ", s_clean.replace(ar, f" {list(MONTHS)[mon - 1]} ")).strip()
            break
    # Compact yyyymmdd (e.g. 20270630)
    m = re.fullmatch(r"(20\d{2})(\d{2})(\d{2})", s_clean)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)), s)
    # ISO yyyy-mm-dd / yyyy/mm/dd
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s_clean)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)), s)
    # dd/mm/yyyy or mm/dd/yyyy (also with '-'): only accepted when unambiguous
    m = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s_clean)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a > 12 and b > 12:
            return None, f"invalid calendar date '{s}' (no month in it)"
        if a > 12 and b <= 12:
            return _mk(y, b, a, s)
        if b > 12 and a <= 12:
            return _mk(y, a, b, s)
        if a == b:
            return _mk(y, a, b, s)
        return None, f"ambiguous date '{s}' (could be day/month or month/day)"
    # Month name forms: "Dec 22 2026", "22 Dec 2026", "December 22 2026"
    tokens = (s_clean.replace("-", " ").replace("/", " ") if re.search(r"[A-Za-z]", s_clean) else s_clean).lower().split()
    if len(tokens) == 3:
        mon = next((MONTHS.get(t[:3]) for t in tokens if t[:3] in MONTHS and not t.isdigit()), None)
        nums = [t for t in tokens if t.isdigit()]
        if mon and len(nums) == 2:
            y = next((int(n) for n in nums if len(n) == 4), None)
            d = next((int(n) for n in nums if len(n) <= 2), None)
            if y and d:
                return _mk(y, mon, d, s)
    # Month-year forms: "12/2026", "2026-12", "Dec 2026" -> pharma convention: last day of that month
    m = re.fullmatch(r"(\d{1,2})[-/](\d{4})", s_clean) or None
    if m:
        return _mk_month(int(m.group(2)), int(m.group(1)), s)
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})", s_clean)
    if m:
        return _mk_month(int(m.group(1)), int(m.group(2)), s)
    if len(tokens) == 2 and tokens[0][:3] in MONTHS and tokens[1].isdigit() and len(tokens[1]) == 4:
        return _mk_month(int(tokens[1]), MONTHS[tokens[0][:3]], s)
    return None, f"unrecognised date format '{s}'"


def _mk(y: int, m: int, d: int, raw: str) -> tuple[date | None, str | None]:
    try:
        if not 2000 <= y <= 2100:
            return None, f"implausible year in date '{raw}'"
        return date(y, m, d), None
    except ValueError:
        return None, f"invalid calendar date '{raw}'"


def _mk_month(y: int, m: int, raw: str) -> tuple[date | None, str | None]:
    if not (1 <= m <= 12 and 2000 <= y <= 2100):
        return None, f"invalid month/year '{raw}'"
    return _last_day(y, m), None


def parse_quantity(value: Any) -> tuple[int | None, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "blank quantity"
    if isinstance(value, bool):
        return None, f"quantity '{value}' is not a number"
    if isinstance(value, (int, float)):
        num, unit = float(value), ""
    else:
        m = re.fullmatch(r"\s*(-?[\d,]*\.?\d+)\s*([A-Za-z\u0621-\u064a]*)\.?\s*", str(value).translate(ARABIC_DIGITS))
        if not m:
            return None, f"quantity '{value}' is not a number"
        try:
            num = float(m.group(1).replace(",", ""))
        except ValueError:
            return None, f"quantity '{value}' is not a number"
        unit = m.group(2).lower()
    if unit not in COUNT_UNITS:
        return None, f"unknown quantity unit '{unit}' in '{value}'"
    if num != int(num):
        return None, f"quantity '{value}' is not a whole number"
    if num < 0:
        return None, f"negative quantity '{value}'"
    return int(num), None


def parse_price(value: Any) -> tuple[float | None, str | None]:
    if value is None or str(value).strip() == "":
        return None, None
    m = re.fullmatch(r"\s*(?:jod|jd)?\s*([\d,]*\.?\d+)\s*(?:jod|jd)?\s*", str(value), re.I)
    if not m:
        return None, f"price '{value}' is not a number"
    p = float(m.group(1).replace(",", ""))
    return (p, None) if p > 0 else (None, f"price '{value}' must be greater than 0")


def _json_lines(text: str) -> list[Any] | None:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    try:
        return [json.loads(ln) for ln in lines] if len(lines) > 1 else None
    except json.JSONDecodeError:
        return None


def _find_items(obj: Any, depth: int = 0) -> tuple[list[Any] | None, dict[str, Any]]:
    """Find the list of item records anywhere in a JSON document (e.g. {"export": {"items": [...]}}).

    Returns (items, meta) where meta holds the scalar fields seen on the way (such as "branch").
    The list with the most objects wins. An object whose values are all objects ({"SKU-101": {...}}) is
    read as a list, with the key kept as "_key" (used as the SKU only if the record has no SKU field).
    """
    if isinstance(obj, list):
        return obj, {}
    if not isinstance(obj, dict) or depth > 4:
        return None, {}
    meta = {k: v for k, v in obj.items() if not isinstance(v, (list, dict))}
    best: list[Any] | None = None
    for k, v in obj.items():
        if isinstance(v, list) and sum(isinstance(x, dict) for x in v) > sum(isinstance(x, dict) for x in best or []):
            best = v
    if best is None:
        for k, v in obj.items():
            if isinstance(v, dict):
                items, sub = _find_items(v, depth + 1)
                if items is not None and (best is None or len(items) > len(best)):
                    best, meta = items, {**meta, **sub}
    if best is None and obj and all(isinstance(v, dict) for v in obj.values()) and len(obj) > 1:
        best = [{"_key": k, **v} for k, v in obj.items()]
    return best, meta


def _flatten(rec: dict[str, Any]) -> dict[str, Any]:
    """One level of nesting is lifted: {"product": {"code": ..}} -> also "code" (and "product code") at top level."""
    out = dict(rec)
    for k, v in rec.items():
        if isinstance(v, dict):
            for ck, cv in v.items():
                out.setdefault(f"{k} {ck}", cv)
                out.setdefault(ck, cv)
    return out


def _field_getter(raw: dict[str, Any]):
    """Per-record field lookup, so records in one file may use different key names for the same field."""
    keys: dict[str, str] = {}
    raw = {k: v for k, v in raw.items() if not isinstance(v, (dict, list))}  # nested objects were flattened already
    for k in raw:
        f = _ALIAS_LOOKUP.get(_norm_header(k))
        if f and f not in keys and raw.get(k) not in (None, ""):
            keys[f] = k
    for k in raw:  # fall back to an empty/None value so "blank quantity" is reported rather than "no column"
        f = _ALIAS_LOOKUP.get(_norm_header(k))
        if f and f not in keys:
            keys[f] = k
    if "sku" not in keys and "_key" in raw:
        keys["sku"] = "_key"
    return lambda f: raw.get(keys[f]) if f in keys else None, keys


def read_records(name: str, data: bytes) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    """Return (records, file_meta). Raises ValueError with a readable message if unreadable."""
    text = None
    for enc in ("utf-8-sig", "cp1256", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None or not text.strip():
        raise ValueError("file is empty or not text")
    suffix = Path(name).suffix.lower()
    if suffix == ".json" or text.lstrip()[:1] in "[{":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            obj = _json_lines(text)  # newline-delimited JSON (one object per line)?
            if obj is None:
                raise ValueError(f"invalid JSON: {exc.msg} (line {exc.lineno})")
        items, meta = _find_items(obj)
        if items is None:
            raise ValueError("JSON has no list of item records (looked inside nested objects too)")
        return [_flatten(r) if isinstance(r, dict) else {"_value": r} for r in items], meta, False
    # The delimiter is the one used most in the header line (robust against junk rows like ",,,,").
    header = next((ln for ln in text.splitlines() if ln.strip()), "")
    counts = {d: header.count(d) for d in ",;\t|"}
    best = max(counts, key=counts.get)
    if counts[best]:
        reader = csv.DictReader(io.StringIO(text), delimiter=best)
    else:
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    rows = []
    for r in reader:
        if r is None or all((v is None or str(v).strip() == "") for k, v in r.items() if k is not None):
            continue  # skip fully blank lines
        extra = r.pop(None, None)
        if extra:
            r["_extra_values"] = extra
        rows.append(r)
    return rows, {}, True


def _file_location(name: str, meta: dict[str, Any], hint: str | None) -> str | None:
    for k, v in meta.items():
        if _ALIAS_LOOKUP.get(_norm_header(k)) == "location":
            site = normalize_site(v)
            if site:
                return site
    m = re.search(r"(?:branch|br|site)[\s_\-]*0*(\d{1,2})", Path(name).stem, re.I)
    if m:
        return f"BR-{int(m.group(1))}"
    return normalize_site(hint) if hint else None


def ingest_bytes(conn: sqlite3.Connection, name: str, data: bytes, location_hint: str | None = None,
                 known_sites: set[str] | None = None) -> dict[str, Any]:
    """Audit one file. Commits nothing: the caller commits."""
    now = datetime.now(timezone.utc).isoformat()
    sha = hashlib.sha256(data).hexdigest()
    prev = conn.execute("SELECT * FROM ingested_files WHERE sha256 = ?", (sha,)).fetchone()
    if prev:
        return {"file": name, "status": "ALREADY_AUDITED", "rows_total": prev["rows_total"],
                "rows_clean": prev["rows_clean"], "rows_flagged": prev["rows_flagged"], "location": prev["location"]}

    known_sites = known_sites or KNOWN_SITES
    products = {r["sku"]: dict(r) for r in conn.execute("SELECT * FROM products")}
    old_codes = {c.strip().upper(): sku for sku, p in products.items() for c in (p["old_codes"] or "").split(",") if c.strip()}

    def flag(row_no: int, reasons: list[str], raw: Any) -> None:
        conn.execute(
            "INSERT INTO flagged_rows (file_name, row_number, reasons, raw_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, row_no, "; ".join(reasons), json.dumps(raw, ensure_ascii=False, default=str), now),
        )

    try:
        records, meta, is_csv = read_records(name, data)
    except ValueError as exc:
        flag(0, [f"file could not be read: {exc}"], {"file": name})
        conn.execute(
            "INSERT INTO ingested_files (file_name, sha256, location, rows_total, rows_clean, rows_flagged, ignored_columns, ingested_at) "
            "VALUES (?, ?, NULL, 0, 0, 1, '', ?)", (name, sha, now))
        return {"file": name, "status": "UNREADABLE", "error": str(exc), "rows_total": 0, "rows_clean": 0, "rows_flagged": 1}

    headers: list[str] = []
    for r in records:
        for k in r:
            if k not in headers and k != "_extra_values":
                headers.append(k)
    mapping, ignored = map_headers(headers)
    ignored = [h for h in ignored if h not in ("_key", "_value") and not any(h == k for k in mapping.values())
               and _ALIAS_LOOKUP.get(_norm_header(h)) is None and not h.startswith(tuple(f"{p} " for p in headers))]
    file_site = _file_location(name, meta, location_hint)

    # Row numbers: CSV counts the header as line 1; JSON items are numbered from 1.
    seen: dict[tuple[str, str, str], tuple[int, int]] = {}
    clean_rows: dict[int, dict[str, Any]] = {}
    raw_by_row: dict[int, dict[str, Any]] = {}
    flagged = 0
    for idx, raw in enumerate(records, start=2 if is_csv else 1):
        raw_by_row[idx] = raw
        try:
            reasons, clean = _check_row(raw, products, old_codes, file_site, known_sites)
        except Exception as exc:  # a value we never anticipated: flag the row, never crash the file
            reasons, clean = [f"row could not be parsed ({type(exc).__name__})"], None
        sku, batch, site, qty = (clean or {}).get("sku"), (clean or {}).get("batch"), (clean or {}).get("location"), (clean or {}).get("quantity")
        if not reasons and sku:
            key = (sku, batch, site)
            if key in seen:
                first_row, first_qty = seen[key]
                if first_qty == qty:
                    reasons.append(f"exact duplicate of row {first_row} (ignored)")
                else:
                    reasons.append(f"duplicate of row {first_row} ({sku} batch {batch}) with a different quantity "
                                   f"({first_qty} vs {qty}): cannot tell which is right")
                    if clean_rows.pop(first_row, None) is not None:  # the first row is now doubtful too
                        flag(first_row, [f"conflicts with duplicate row {idx} ({sku} batch {batch}, {qty} vs {first_qty} units)"],
                             raw_by_row[first_row])
                        flagged += 1
            else:
                seen[key] = (idx, qty)
        if reasons:
            flag(idx, reasons, raw)
            flagged += 1
        else:
            clean_rows[idx] = clean
    return _finish(conn, name, sha, now, records, clean_rows, flagged, file_site, ignored, mapping, products)


def _check_row(raw: dict[str, Any], products: dict, old_codes: dict, file_site: str | None,
               known_sites: set[str]) -> tuple[list[str], dict[str, Any] | None]:
    """Validate one record. Returns (reasons, clean_row). Never guesses: anything doubtful becomes a reason."""
    if "_value" in raw:
        return [f"not an item record: {str(raw['_value'])[:40]!r}"], None
    reasons: list[str] = []
    get, mapping = _field_getter(raw)
    absent = {"sku": "missing SKU code (no SKU field in this record)",
              "quantity": "blank quantity (no quantity field in this record)",
              "expiry": "missing expiry date (no expiry field in this record)"}
    reasons += [msg for f, msg in absent.items() if f not in mapping]
    if raw.get("_extra_values"):
        reasons.append("row has more values than the header")
    code = str(get("sku") or "").strip().upper()
    name_val = str(get("name") or "").strip()
    sku = None
    if "sku" in mapping and not code:
        reasons.append("missing SKU code")
    elif code in products:
        sku = code
        cat_name = products[code]["name"]
        if name_val and not _same_product(name_val, cat_name):
            reasons.append(f"SKU {code} is '{cat_name}' in the catalog but the file says '{name_val}'")
            sku = None
    elif code in old_codes:
        reasons.append(f"code {code} has changed: catalog now lists it as {old_codes[code]} (confirm before importing)")
    elif code:
        hint = ""
        if name_val:
            best = max(products.values(), key=lambda p: difflib.SequenceMatcher(None, name_val.lower(), p["name"].lower()).ratio(), default=None)
            if best and difflib.SequenceMatcher(None, name_val.lower(), best["name"].lower()).ratio() >= 0.8:
                hint = f" (name looks like {best['sku']} '{best['name']}': possible changed code)"
        reasons.append(f"unknown SKU code '{code}'{hint}")

    loc_val = str(get("location") or "").strip()
    site = normalize_site(loc_val) if loc_val else file_site
    if loc_val and not site:
        reasons.append(f"unknown location '{loc_val}'")
    elif not site:
        reasons.append("no location: the file has no branch column and its name does not say which branch")
    elif site not in known_sites:
        reasons.append(f"unknown location '{site}'")

    batch = str(get("batch") or "").strip()

    exp, why = parse_date(get("expiry")) if "expiry" in mapping else (None, None)
    if why:
        reasons.append(why)
    elif exp and exp < date.today():
        reasons.append(f"already expired on {exp.isoformat()} (needs disposal review, not imported as stock)")

    qty, why = parse_quantity(get("quantity")) if "quantity" in mapping else (None, None)
    if why:
        reasons.append(why)

    price, why = parse_price(get("price"))
    if why:
        reasons.append(why)
    if price is None and sku:
        price = float(products[sku]["unit_price_jod"])
    if "sku" not in mapping:
        pass
    elif not sku and not reasons:
        reasons.append("no usable SKU")
    no_batch = not batch
    if no_batch:
        # Imported under a visible marker, never an invented batch number. The expiry date is part of the marker so
        # two batchless deliveries with different expiry dates stay separate rows (FEFO and expiry triage still work).
        batch = f"{NO_BATCH}-{exp:%Y%m%d}" if exp else NO_BATCH
    return reasons, {"sku": sku, "batch": batch, "location": site, "expiry": exp, "quantity": qty, "price": price,
                     "no_batch": no_batch}


def _finish(conn: sqlite3.Connection, name: str, sha: str, now: str, records: list, clean_rows: dict, flagged: int,
            file_site: str | None, ignored: list[str], mapping: dict[str, str], products: dict) -> dict[str, Any]:
    for c in clean_rows.values():
        p = products[c["sku"]]
        row = conn.execute("SELECT id FROM inventory WHERE sku = ? AND batch = ? AND location = ?",
                           (c["sku"], c["batch"], c["location"])).fetchone()
        if row:
            conn.execute("UPDATE inventory SET quantity = ?, expiry_date = ?, unit_price_jod = ?, status = 'ACTIVE', source_file = ? WHERE id = ?",
                         (c["quantity"], c["expiry"].isoformat(), c["price"], name, row["id"]))
        else:
            conn.execute(
                "INSERT INTO inventory (sku, name, batch, location, quantity, expiry_date, unit_price_jod, supplier, storage_zone, status, source_file) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)",
                (c["sku"], p["name"], c["batch"], c["location"], c["quantity"], c["expiry"].isoformat(), c["price"],
                 p["supplier"], p["storage_zone"], name))

    conn.execute(
        "INSERT INTO ingested_files (file_name, sha256, location, rows_total, rows_clean, rows_flagged, ignored_columns, ingested_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (name, sha, file_site, len(records), len(clean_rows), flagged, ", ".join(ignored), now))
    return {"file": name, "status": "AUDITED", "location": file_site, "rows_total": len(records),
            "rows_clean": len(clean_rows), "rows_flagged": flagged, "ignored_columns": ignored,
            "rows_no_batch": sum(1 for c in clean_rows.values() if c.get("no_batch")),
            "columns_used": {k: v for k, v in mapping.items()}}


def ingest_path(conn: sqlite3.Connection, path: Path, location_hint: str | None = None) -> dict[str, Any]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"file": path.name, "status": "UNREADABLE", "error": str(exc), "rows_total": 0, "rows_clean": 0, "rows_flagged": 0}
    return ingest_bytes(conn, path.name, data, location_hint)


def pending_files(conn: sqlite3.Connection, folders: list[Path]) -> list[Path]:
    done = {r[0] for r in conn.execute("SELECT sha256 FROM ingested_files")}
    out = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if p.suffix.lower() in {".csv", ".json", ".txt", ".tsv"} and p.is_file():
                try:
                    if hashlib.sha256(p.read_bytes()).hexdigest() not in done:
                        out.append(p)
                except OSError:
                    out.append(p)
    return out

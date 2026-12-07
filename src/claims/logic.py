"""Pure claim rules. No AWS here, so every rule can be tested on its own.

The policy is an example company policy, set in POLICY below. It is not a tax or LHDN rule.
"""
import csv
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

POLICY = {
    "meal_daily_cap": Decimal("50.00"),    # per employee per day, all meal claims together
    "parking_claim_cap": Decimal("30.00"),  # per parking claim
    "mileage_rate": Decimal("0.60"),        # RM per km
    "travel_needs_receipt_above": Decimal("100.00"),
}
CATEGORIES = ("meal", "parking", "mileage", "travel")
REQUIRED = ("claim_id", "employee_id", "date", "category", "amount", "km", "receipt")
CENT = Decimal("0.01")


def rm(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def decode(raw: bytes) -> str:
    """CSV bytes from Excel: UTF-8 (with or without BOM) or older Windows cp1252."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def parse_money(text):
    """'12.50' -> Decimal. Blank, text, 'NaN', 'Infinity', negative or '1,200.00' -> None."""
    text = (text or "").strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def parse_km(text):
    text = (text or "").strip()
    if text == "":
        return Decimal("0")
    if not re.fullmatch(r"\d+(\.\d)?", text):
        return None
    return Decimal(text)


def parse_date(text):
    """Strict YYYY-MM-DD. '2026-11-3' and '2026-02-30' are rejected."""
    text = (text or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def read_rows(raw: bytes):
    """Returns (rows, error). error is a sentence when the file itself cannot be used."""
    text = decode(raw)
    if not text.strip():
        return [], "The file is empty."
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in headers]
    if missing:
        return [], "Missing column(s): " + ", ".join(missing) + "."
    rows = []
    for line_no, row in enumerate(reader, start=2):
        clean = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if k is not None}
        if not any(clean.values()):
            continue
        clean["line"] = line_no
        rows.append(clean)
    return rows, None


def check_claims(rows, policy=POLICY):
    """Applies the policy. Returns one result per row, in file order.

    Each result: claim_id, employee_id, date, category, claimed, approved, status, reason, line.
    status is approved, reduced or rejected. Money is Decimal rounded to 2 places.
    """
    seen = set()
    meal_used = {}  # (employee, date) -> RM already approved for meals
    results = []
    for row in rows:
        res = {
            "claim_id": row.get("claim_id", ""),
            "employee_id": row.get("employee_id", ""),
            "date": row.get("date", ""),
            "category": row.get("category", "").lower(),
            "claimed": Decimal("0.00"),
            "approved": Decimal("0.00"),
            "status": "rejected",
            "reason": "",
            "line": row.get("line"),
        }
        results.append(res)
        if not res["claim_id"] or not res["employee_id"]:
            res["reason"] = "Claim ID or employee ID is missing."
            continue
        if res["claim_id"] in seen:
            res["reason"] = "Duplicate claim ID in this file."
            continue
        seen.add(res["claim_id"])
        day = parse_date(res["date"])
        if day is None:
            res["reason"] = "Date must be a real date written as YYYY-MM-DD."
            continue
        if res["category"] not in CATEGORIES:
            res["reason"] = "Unknown category. Use meal, parking, mileage or travel."
            continue

        if res["category"] == "mileage":
            km = parse_km(row.get("km"))
            if km is None or km <= 0:
                res["reason"] = "Mileage needs km as a positive number."
                continue
            claimed = rm(km * policy["mileage_rate"])
        else:
            claimed = parse_money(row.get("amount"))
            if claimed is None or claimed <= 0:
                res["reason"] = "Amount must be a positive number like 12.50."
                continue
            claimed = rm(claimed)
        res["claimed"] = claimed

        approved, reason = claimed, ""
        if res["category"] == "meal":
            key = (res["employee_id"], day)
            left = max(policy["meal_daily_cap"] - meal_used.get(key, Decimal("0")), Decimal("0"))
            if claimed > left:
                approved = left
                reason = f"Meal limit RM{policy['meal_daily_cap']} per day."
            meal_used[key] = meal_used.get(key, Decimal("0")) + approved
        elif res["category"] == "parking" and claimed > policy["parking_claim_cap"]:
            approved = policy["parking_claim_cap"]
            reason = f"Parking limit RM{policy['parking_claim_cap']} per claim."
        elif res["category"] == "travel" and claimed > policy["travel_needs_receipt_above"] \
                and row.get("receipt", "").lower() not in ("yes", "y"):
            approved = Decimal("0.00")
            reason = f"Travel above RM{policy['travel_needs_receipt_above']} needs a receipt."

        res["approved"] = rm(approved)
        res["reason"] = reason
        if res["approved"] == claimed:
            res["status"] = "approved"
        elif res["approved"] == 0:
            res["status"] = "rejected"
        else:
            res["status"] = "reduced"
    return results


def summarise(results):
    """Totals per employee (only rows that are not rejected count as claimed money)."""
    people = {}
    for r in results:
        if not r["employee_id"]:
            continue
        p = people.setdefault(r["employee_id"], {"claims": 0, "claimed": Decimal("0.00"),
                                                 "approved": Decimal("0.00"), "problems": 0})
        p["claims"] += 1
        p["claimed"] += r["claimed"]
        p["approved"] += r["approved"]
        if r["status"] != "approved":
            p["problems"] += 1
    total_claimed = sum((p["claimed"] for p in people.values()), Decimal("0.00"))
    total_approved = sum((p["approved"] for p in people.values()), Decimal("0.00"))
    return {"employees": dict(sorted(people.items())), "total_claimed": rm(total_claimed),
            "total_approved": rm(total_approved),
            "rejected": sum(1 for r in results if r["status"] == "rejected"),
            "reduced": sum(1 for r in results if r["status"] == "reduced"),
            "approved": sum(1 for r in results if r["status"] == "approved")}


def report_csv(results) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["line", "claim_id", "employee_id", "date", "category", "claimed_rm", "approved_rm", "status", "reason"])
    for r in results:
        w.writerow([r["line"], r["claim_id"], r["employee_id"], r["date"], r["category"],
                    f"{r['claimed']:.2f}", f"{r['approved']:.2f}", r["status"], r["reason"]])
    return out.getvalue()

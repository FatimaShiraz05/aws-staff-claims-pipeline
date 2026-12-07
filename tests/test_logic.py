"""Rule tests. Expected numbers were worked out by hand from the policy, not with the code."""
from decimal import Decimal as D
from pathlib import Path

from claims import logic

SAMPLE = (Path(__file__).resolve().parents[1] / "sample" / "claims-2026-11.csv").read_bytes()
HEAD = "claim_id,employee_id,date,category,amount,km,receipt\n"


def run(text):
    rows, error = logic.read_rows(text.encode())
    assert error is None
    return logic.check_claims(rows)


def test_sample_each_row():
    rows, error = logic.read_rows(SAMPLE)
    assert error is None and len(rows) == 13
    got = [(r["claim_id"], r["status"], r["approved"]) for r in logic.check_claims(rows)]
    assert got == [
        ("C1001", "approved", D("32.50")),
        ("C1002", "reduced", D("17.50")),   # 50.00 - 32.50 left for that day
        ("C1003", "approved", D("50.40")),  # 84 km x 0.60
        ("C1004", "reduced", D("30.00")),   # parking cap
        ("C1005", "rejected", D("0.00")),   # travel 180 with no receipt
        ("C1006", "approved", D("120.00")),
        ("C1007", "rejected", D("0.00")),   # 31 Nov does not exist
        ("C1008", "rejected", D("0.00")),   # "1,200.00"
        ("C1008", "rejected", D("0.00")),   # duplicate ID
        ("C1009", "approved", D("8.00")),
        ("C1010", "rejected", D("0.00")),   # 0 km
        ("C1011", "rejected", D("0.00")),   # unknown category
        ("C1012", "approved", D("49.99")),
    ]


def test_sample_totals():
    rows, _ = logic.read_rows(SAMPLE)
    s = logic.summarise(logic.check_claims(rows))
    assert s["total_claimed"] == D("510.89")
    assert s["total_approved"] == D("308.39")
    assert (s["approved"], s["reduced"], s["rejected"]) == (5, 2, 6)
    e = s["employees"]
    assert (e["E001"]["claimed"], e["E001"]["approved"], e["E001"]["problems"]) == (D("107.90"), D("100.40"), 1)
    assert (e["E002"]["claimed"], e["E002"]["approved"], e["E002"]["problems"]) == (D("345.00"), D("150.00"), 2)
    assert (e["E003"]["claims"], e["E003"]["approved"], e["E003"]["problems"]) == (4, D("8.00"), 3)
    assert (e["E004"]["claims"], e["E004"]["approved"], e["E004"]["problems"]) == (3, D("49.99"), 2)


def test_meal_cap_is_per_day_and_per_person():
    r = run(HEAD + "A,E1,2026-11-01,meal,40,,yes\nB,E1,2026-11-01,meal,40,,yes\nC,E1,2026-11-01,meal,5,,yes\n"
                   "D,E1,2026-11-02,meal,40,,yes\nE,E2,2026-11-01,meal,40,,yes\n")
    assert [x["approved"] for x in r] == [D("40.00"), D("10.00"), D("0.00"), D("40.00"), D("40.00")]
    assert [x["status"] for x in r] == ["approved", "reduced", "rejected", "approved", "approved"]


def test_bad_numbers_never_crash():
    for bad in ("NaN", "Infinity", "-5", "abc", "", "12.345", '"1,200.00"'):
        r = run(HEAD + f"A,E1,2026-11-01,parking,{bad},,yes\n")
        assert r[0]["status"] == "rejected", bad
        assert "Amount" in r[0]["reason"], bad


def test_strict_dates():
    for bad in ("2026-11-3", "2026-02-30", "03/11/2026", ""):
        r = run(HEAD + f"A,E1,{bad},parking,5,,yes\n")
        assert r[0]["reason"].startswith("Date"), bad
    assert run(HEAD + "A,E1,2028-02-29,parking,5,,yes\n")[0]["status"] == "approved"  # leap day


def test_mileage_rounding():
    # 12.5 km x 0.60 = 7.50 ; 0.1 km x 0.60 = 0.06
    r = run(HEAD + "A,E1,2026-11-01,mileage,,12.5,no\nB,E1,2026-11-01,mileage,,0.1,no\n")
    assert [x["approved"] for x in r] == [D("7.50"), D("0.06")]


def test_travel_receipt_boundary():
    r = run(HEAD + "A,E1,2026-11-01,travel,100.00,,no\nB,E1,2026-11-01,travel,100.01,,no\nC,E1,2026-11-01,travel,100.01,,Y\n")
    assert [x["status"] for x in r] == ["approved", "rejected", "approved"]


def test_empty_and_missing_column():
    assert logic.read_rows(b"")[1] == "The file is empty."
    assert logic.read_rows(b"   \n")[1] == "The file is empty."
    assert logic.read_rows(b"claim_id,employee_id,date\nA,E1,2026-11-01\n")[1] == \
        "Missing column(s): category, amount, km, receipt."
    rows, err = logic.read_rows(HEAD.encode())
    assert err is None and rows == []
    assert logic.summarise(logic.check_claims(rows))["total_approved"] == D("0.00")


def test_excel_encodings_and_blank_lines():
    bom = ("﻿" + HEAD + "A,E1,2026-11-01,parking,5,,yes\n\n").encode("utf-8")
    ansi = (HEAD + "A,Zoë,2026-11-01,parking,5,,yes\r\n").encode("cp1252")
    assert logic.check_claims(logic.read_rows(bom)[0])[0]["status"] == "approved"
    r = logic.check_claims(logic.read_rows(ansi)[0])
    assert r[0]["employee_id"] == "Zoë" and r[0]["approved"] == D("5.00")


def test_report_csv():
    rows, _ = logic.read_rows(SAMPLE)
    lines = logic.report_csv(logic.check_claims(rows)).splitlines()
    assert lines[0].startswith("line,claim_id")
    assert lines[2] == "3,C1002,E001,2026-11-03,meal,25.00,17.50,reduced,Meal limit RM50.00 per day."
    assert len(lines) == 14

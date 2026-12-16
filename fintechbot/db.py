"""Load the Namma Oota workbook into SQLite.

Dates in the file are real datetimes once Excel has evaluated them.
Vendor names on purchase bills are shortened or recased, so bills are
stored under the vendor id and the canonical name comes from Vendors.
Aggregator payouts carry a restaurant id, not an outlet name. The outlet
is filled from Outlets at load time.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, date
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
XLSX = ROOT / "data" / "books.xlsx"
DB_PATH = ROOT / "data" / "fintechbot.db"

OUTLETS = (
    "Koramangala",
    "Indiranagar",
    "HSR Layout",
    "Whitefield",
    "Jayanagar",
    "JP Nagar",
    "Malleshwaram",
    "Electronic City",
)
PLATFORMS = ("Swiggy", "Zomato")
MONTHS = ("2026-09", "2026-10", "2026-11")
CHANNELS = ("Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering")


def iso(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def num(value) -> float:
    if value is None or value == "":
        return 0.0
    return float(value)


def text(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _rows(ws):
    return list(ws.iter_rows(values_only=True))


def load(xlsx: Path = XLSX, db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    wb = load_workbook(xlsx, data_only=True)
    _schema(conn)
    _outlets(conn, wb["Outlets"])
    _sales(conn, wb["Daily sales"])
    _payouts(conn, wb["Aggregator payouts"])
    _vendors(conn, wb["Vendors"])
    _invoices(conn, wb["Purchase invoices"])
    _payables(conn, wb["Vendor payables"])
    _bank(conn, wb["Bank statement"])
    conn.commit()
    wb.close()
    return conn


def _schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE outlets (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            swiggy_id TEXT,
            zomato_id TEXT,
            manager TEXT
        );
        CREATE TABLE daily_sales (
            sale_date TEXT,
            month TEXT,
            outlet_code TEXT,
            outlet TEXT,
            channel TEXT,
            orders REAL,
            gross_sales REAL,
            net_sales REAL,
            discounts REAL,
            commission REAL,
            gst_on_commission REAL,
            penalties REAL
        );
        CREATE TABLE payouts (
            settlement_id TEXT,
            platform TEXT,
            restaurant_id TEXT,
            outlet TEXT,
            period_from TEXT,
            period_to TEXT,
            orders REAL,
            net_order_value REAL,
            commission REAL,
            gst_on_commission REAL,
            penalties REAL,
            ads REAL,
            tds REAL,
            payout_expected REAL,
            payout_date TEXT,
            amount_received REAL,
            difference REAL,
            status TEXT
        );
        CREATE TABLE vendors (
            vendor_id TEXT PRIMARY KEY,
            name TEXT,
            category TEXT,
            status TEXT,
            credit_days INTEGER
        );
        CREATE TABLE purchase_invoices (
            invoice_no TEXT,
            invoice_date TEXT,
            vendor_id TEXT,
            bill_name TEXT,
            vendor_name TEXT,
            bill_to TEXT,
            category TEXT,
            invoice_total REAL,
            amount_paid REAL,
            balance_due REAL,
            due_date TEXT,
            payment_status TEXT
        );
        CREATE TABLE vendor_payables (
            vendor_id TEXT,
            vendor_name TEXT,
            category TEXT,
            credit_days INTEGER,
            bills INTEGER,
            invoiced REAL,
            paid REAL,
            outstanding REAL,
            not_yet_due REAL,
            overdue_1_30 REAL,
            overdue_31_60 REAL,
            overdue_61_90 REAL,
            overdue_90_plus REAL
        );
        CREATE TABLE bank_txns (
            txn_date TEXT,
            narration TEXT,
            ref_no TEXT,
            withdrawal REAL,
            deposit REAL,
            balance REAL
        );
        """
    )


def _outlets(conn, ws) -> None:
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        conn.execute(
            "INSERT INTO outlets VALUES (?,?,?,?,?)",
            (text(row[0]), text(row[1]), text(row[5]), text(row[6]), text(row[9])),
        )


def _sales(conn, ws) -> None:
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        sold = iso(row[0])
        conn.execute(
            """INSERT INTO daily_sales VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                sold,
                sold[:7] if sold else None,
                text(row[3]),
                text(row[4]),
                text(row[5]),
                num(row[6]),
                num(row[7]),
                num(row[10]),
                num(row[8]),
                num(row[17]),
                num(row[18]),
                num(row[19]),
            ),
        )


def _lookup_outlet(conn, platform: str, restaurant_id: str) -> str | None:
    column = "swiggy_id" if platform == "Swiggy" else "zomato_id"
    found = conn.execute(
        f"SELECT name FROM outlets WHERE {column} = ?",
        (restaurant_id,),
    ).fetchone()
    return found["name"] if found else None


def _payouts(conn, ws) -> None:
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        platform = text(row[1])
        restaurant_id = text(row[2])
        outlet = _lookup_outlet(conn, platform, restaurant_id) if platform and restaurant_id else None
        conn.execute(
            """INSERT INTO payouts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                text(row[0]),
                platform,
                restaurant_id,
                outlet,
                iso(row[3]),
                iso(row[4]),
                num(row[5]),
                num(row[6]),
                num(row[7]),
                num(row[8]),
                num(row[9]),
                num(row[10]),
                num(row[11]),
                num(row[12]),
                iso(row[13]),
                num(row[14]),
                num(row[16]),
                text(row[17]),
            ),
        )


def _vendors(conn, ws) -> None:
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        conn.execute(
            "INSERT INTO vendors VALUES (?,?,?,?,?)",
            (text(row[0]), text(row[1]), text(row[2]), text(row[3]), int(num(row[6]))),
        )


def _invoices(conn, ws) -> None:
    names = {r["vendor_id"]: r["name"] for r in conn.execute("SELECT vendor_id, name FROM vendors")}
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        vendor_id = text(row[2])
        conn.execute(
            """INSERT INTO purchase_invoices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                text(row[0]),
                iso(row[1]),
                vendor_id,
                text(row[3]),
                names.get(vendor_id),
                text(row[5]),
                text(row[6]),
                num(row[13]),
                num(row[15]),
                num(row[16]),
                iso(row[14]),
                text(row[17]),
            ),
        )


def _payables(conn, ws) -> None:
    rows = _rows(ws)
    header_at = next(i for i, row in enumerate(rows) if row and row[0] == "Vendor ID")
    for row in rows[header_at + 1 :]:
        vendor_id = text(row[0])
        if not vendor_id or not vendor_id.startswith("V"):
            continue
        conn.execute(
            """INSERT INTO vendor_payables VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                vendor_id,
                text(row[1]),
                text(row[2]),
                int(num(row[3])),
                int(num(row[4])),
                num(row[5]),
                num(row[6]),
                num(row[7]),
                num(row[8]),
                num(row[9]),
                num(row[10]),
                num(row[11]),
                num(row[12]),
            ),
        )


def _bank(conn, ws) -> None:
    for row in _rows(ws)[1:]:
        if not row[0]:
            continue
        conn.execute(
            "INSERT INTO bank_txns VALUES (?,?,?,?,?,?)",
            (iso(row[0]), text(row[2]), text(row[3]), num(row[4]), num(row[5]), num(row[6])),
        )

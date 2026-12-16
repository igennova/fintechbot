"""Finance tools. Every rupee is a SQL aggregate. Gemini only chooses arguments."""

from __future__ import annotations

import sqlite3

from fintechbot.db import CHANNELS, MONTHS, OUTLETS, PLATFORMS

MONEY_EPS = 0.5


def _round(value) -> float:
    return round(float(value or 0), 2)


def _err(tool: str, message: str) -> dict:
    return {"ok": False, "tool": tool, "error": message}


def _month(value: str | None, tool: str) -> str | dict:
    if value in MONTHS:
        return value
    return _err(tool, f"Month must be one of {', '.join(MONTHS)} (YYYY-MM). Got {value!r}.")


def _outlet(value: str | None, tool: str) -> str | dict:
    if value in (None, "", "all"):
        return "all"
    wanted = value.strip().casefold()
    for name in OUTLETS:
        if name.casefold() == wanted:
            return name
    return _err(tool, f"Outlet must be one of: {', '.join(OUTLETS)}, or all.")


def _platform(value: str | None, tool: str) -> str | dict:
    if not value:
        return _err(tool, "Which platform, Swiggy or Zomato?")
    wanted = value.strip().casefold()
    for name in PLATFORMS:
        if name.casefold() == wanted:
            return name
    return _err(tool, "Platform must be Swiggy or Zomato.")


def _channel(value: str | None, tool: str) -> str | dict:
    if value in (None, "", "all"):
        return "all"
    wanted = value.strip().casefold()
    for name in CHANNELS:
        if name.casefold() == wanted:
            return name
    return _err(tool, f"Channel must be one of: {', '.join(CHANNELS)}, or all.")


def sales(
    conn: sqlite3.Connection,
    month: str,
    channel: str = "all",
    outlet: str = "all",
    group_by: str = "none",
) -> dict:
    tool = "sales"
    month_v = _month(month, tool)
    if isinstance(month_v, dict):
        return month_v
    channel_v = _channel(channel, tool)
    if isinstance(channel_v, dict):
        return channel_v
    outlet_v = _outlet(outlet, tool)
    if isinstance(outlet_v, dict):
        return outlet_v
    if group_by not in ("none", "outlet", "channel"):
        return _err(tool, "group_by must be none, outlet, or channel.")

    where = "WHERE month = ?"
    args: list = [month_v]
    if channel_v != "all":
        where += " AND channel = ?"
        args.append(channel_v)
    if outlet_v != "all":
        where += " AND outlet = ?"
        args.append(outlet_v)

    if group_by == "none":
        row = conn.execute(
            f"SELECT SUM(net_sales) net_sales, SUM(gross_sales) gross_sales, SUM(orders) orders FROM daily_sales {where}",
            args,
        ).fetchone()
        figures = {
            "net_sales": _round(row["net_sales"]),
            "gross_sales": _round(row["gross_sales"]),
            "orders": _round(row["orders"]),
        }
        rows = []
    else:
        col = group_by
        found = conn.execute(
            f"""
            SELECT {col} AS key, SUM(net_sales) net_sales, SUM(gross_sales) gross_sales, SUM(orders) orders
            FROM daily_sales {where}
            GROUP BY {col}
            ORDER BY net_sales DESC
            """,
            args,
        ).fetchall()
        rows = [
            {
                "name": r["key"],
                "net_sales": _round(r["net_sales"]),
                "gross_sales": _round(r["gross_sales"]),
                "orders": _round(r["orders"]),
            }
            for r in found
        ]
        figures = {
            "net_sales": _round(sum(r["net_sales"] for r in rows)),
            "gross_sales": _round(sum(r["gross_sales"] for r in rows)),
            "orders": _round(sum(r["orders"] for r in rows)),
        }
    return {
        "ok": True,
        "tool": tool,
        "filters": {"month": month_v, "channel": channel_v, "outlet": outlet_v, "group_by": group_by},
        "sheets": ["Daily sales"],
        "figures": figures,
        "rows": rows,
        "notes": "Net sales is the figure the Summary sheet uses.",
    }


def payout_vs_sales(
    conn: sqlite3.Connection,
    month: str,
    platform: str,
    outlet: str = "all",
    group_by: str = "none",
) -> dict:
    """Compare POS net sales with settlements whose payout date falls in the month.

    "How much did they pay us" is Amount received. The same rows also have
    Payout expected. POS net sales for that calendar month is a different set
    of rows, because a payout week is paid a few days after it ends.
    """
    tool = "payout_vs_sales"
    month_v = _month(month, tool)
    if isinstance(month_v, dict):
        return month_v
    platform_v = _platform(platform, tool)
    if isinstance(platform_v, dict):
        return platform_v
    outlet_v = _outlet(outlet, tool)
    if isinstance(outlet_v, dict):
        return outlet_v
    if group_by not in ("none", "outlet"):
        return _err(tool, "group_by must be none or outlet.")

    sales_where = "WHERE month = ? AND channel = ?"
    sales_args: list = [month_v, platform_v]
    pay_where = "WHERE substr(payout_date, 1, 7) = ? AND platform = ?"
    pay_args: list = [month_v, platform_v]
    if outlet_v != "all":
        sales_where += " AND outlet = ?"
        sales_args.append(outlet_v)
        pay_where += " AND outlet = ?"
        pay_args.append(outlet_v)

    def pack(sales_row, pay_row) -> dict:
        net_sales = _round(sales_row["net_sales"] if sales_row else 0)
        expected = _round(pay_row["expected"] if pay_row else 0)
        received = _round(pay_row["received"] if pay_row else 0)
        return {
            "net_sales": net_sales,
            "payout_expected": expected,
            "amount_received": received,
            "short_received": _round(expected - received),
            "sales_minus_received": _round(net_sales - received),
            "commission": _round(pay_row["commission"] if pay_row else 0),
            "gst_on_commission": _round(pay_row["gst_on_commission"] if pay_row else 0),
            "penalties": _round(pay_row["penalties"] if pay_row else 0),
            "ads": _round(pay_row["ads"] if pay_row else 0),
            "tds": _round(pay_row["tds"] if pay_row else 0),
            "settlements": int(pay_row["n"] if pay_row else 0),
        }

    pay_cols = """
        SUM(payout_expected) expected,
        SUM(amount_received) received,
        SUM(commission) commission,
        SUM(gst_on_commission) gst_on_commission,
        SUM(penalties) penalties,
        SUM(ads) ads,
        SUM(tds) tds,
        COUNT(*) n
    """
    if group_by == "none":
        sales_row = conn.execute(
            f"SELECT SUM(net_sales) net_sales FROM daily_sales {sales_where}",
            sales_args,
        ).fetchone()
        pay_row = conn.execute(
            f"SELECT {pay_cols} FROM payouts {pay_where}",
            pay_args,
        ).fetchone()
        figures = pack(sales_row, pay_row)
        rows = []
    else:
        sales_rows = {
            r["outlet"]: r
            for r in conn.execute(
                f"SELECT outlet, SUM(net_sales) net_sales FROM daily_sales {sales_where} GROUP BY outlet",
                sales_args,
            )
        }
        pay_rows = {
            r["outlet"]: r
            for r in conn.execute(
                f"SELECT outlet, {pay_cols} FROM payouts {pay_where} GROUP BY outlet",
                pay_args,
            )
        }
        names = [name for name in OUTLETS if outlet_v == "all" or name == outlet_v]
        rows = []
        for name in names:
            item = pack(sales_rows.get(name), pay_rows.get(name))
            item["name"] = name
            rows.append(item)
        rows.sort(key=lambda item: item["sales_minus_received"], reverse=True)
        if rows:
            rows[0]["biggest_gap"] = True
        figures = {
            "net_sales": _round(sum(r["net_sales"] for r in rows)),
            "payout_expected": _round(sum(r["payout_expected"] for r in rows)),
            "amount_received": _round(sum(r["amount_received"] for r in rows)),
            "short_received": _round(sum(r["short_received"] for r in rows)),
            "sales_minus_received": _round(sum(r["sales_minus_received"] for r in rows)),
            "biggest_gap_outlet": rows[0]["name"] if rows else None,
            "biggest_gap": rows[0]["sales_minus_received"] if rows else 0,
        }
    return {
        "ok": True,
        "tool": tool,
        "filters": {"month": month_v, "platform": platform_v, "outlet": outlet_v, "group_by": group_by},
        "sheets": ["Daily sales", "Aggregator payouts", "Outlets"],
        "figures": figures,
        "rows": rows,
        "notes": (
            "Amount received is settlements with a payout date in this month. "
            "POS net sales is every Daily sales row for this platform and month. "
            "Those are different sets of days, so they are not expected to be equal. "
            "Gap means POS net sales minus amount received. "
            "Short received means payout expected minus amount received on the same settlement rows."
        ),
    }


def unpaid_vendors(conn: sqlite3.Connection, overdue_only: bool = False, group_by: str = "none") -> dict:
    tool = "unpaid_vendors"
    if group_by not in ("none", "category"):
        return _err(tool, "group_by must be none or category.")
    rows = conn.execute(
        """
        SELECT vendor_id, vendor_name, category, credit_days, bills, outstanding, not_yet_due,
               (overdue_1_30 + overdue_31_60 + overdue_61_90 + overdue_90_plus) AS overdue
        FROM vendor_payables
        WHERE outstanding > ?
        ORDER BY outstanding DESC
        """,
        (MONEY_EPS,),
    ).fetchall()
    items = []
    for row in rows:
        overdue = _round(row["overdue"])
        if overdue_only and overdue <= MONEY_EPS:
            continue
        items.append(
            {
                "vendor_id": row["vendor_id"],
                "name": row["vendor_name"],
                "category": row["category"],
                "credit_days": row["credit_days"],
                "bills": row["bills"],
                "outstanding": _round(row["outstanding"]),
                "not_yet_due": _round(row["not_yet_due"]),
                "overdue": overdue,
            }
        )
    if group_by == "category":
        grouped: dict[str, dict] = {}
        for item in items:
            bucket = grouped.setdefault(
                item["category"],
                {"name": item["category"], "outstanding": 0.0, "overdue": 0.0, "vendors": 0},
            )
            bucket["outstanding"] = _round(bucket["outstanding"] + item["outstanding"])
            bucket["overdue"] = _round(bucket["overdue"] + item["overdue"])
            bucket["vendors"] += 1
        shown = sorted(grouped.values(), key=lambda item: item["outstanding"], reverse=True)
    else:
        shown = items
    return {
        "ok": True,
        "tool": tool,
        "filters": {"overdue_only": bool(overdue_only), "as_of": "2026-11-30", "group_by": group_by},
        "sheets": ["Vendor payables", "Purchase invoices", "Vendors"],
        "figures": {
            "vendors": len(items),
            "outstanding": _round(sum(item["outstanding"] for item in items)),
            "overdue": _round(sum(item["overdue"] for item in items)),
        },
        "rows": shown,
        "notes": (
            "Outstanding and overdue buckets are the Vendor payables sheet as of 30 Nov 2026. "
            "Names are the vendor master. Bill spellings that differ are joined on vendor id."
        ),
    }


def outlet_ranking(conn: sqlite3.Connection, month: str, metric: str = "net_sales", limit: int = 8) -> dict:
    tool = "outlet_ranking"
    month_v = _month(month, tool)
    if isinstance(month_v, dict):
        return month_v
    if metric not in ("net_sales", "gross_sales", "orders"):
        return _err(tool, "metric must be net_sales, gross_sales, or orders.")
    try:
        limit_n = int(limit)
    except (TypeError, ValueError):
        return _err(tool, "limit must be a number.")
    limit_n = min(max(limit_n, 1), 8)
    found = conn.execute(
        f"""
        SELECT outlet, SUM(net_sales) net_sales, SUM(gross_sales) gross_sales, SUM(orders) orders
        FROM daily_sales
        WHERE month = ?
        GROUP BY outlet
        ORDER BY {metric} DESC
        LIMIT ?
        """,
        (month_v, limit_n),
    ).fetchall()
    rows = [
        {
            "name": r["outlet"],
            "net_sales": _round(r["net_sales"]),
            "gross_sales": _round(r["gross_sales"]),
            "orders": _round(r["orders"]),
        }
        for r in found
    ]
    winner = rows[0]["name"] if rows else None
    return {
        "ok": True,
        "tool": tool,
        "filters": {"month": month_v, "metric": metric, "limit": limit_n},
        "sheets": ["Daily sales"],
        "figures": {"winner": winner, "metric": metric, "value": rows[0][metric] if rows else 0},
        "rows": rows,
        "notes": "Best means this metric across all channels, which is how the Summary sheet ranks outlets.",
    }


def cash_after_paying(conn: sqlite3.Connection, which: str = "overdue") -> dict:
    tool = "cash_after_paying"
    if which not in ("overdue", "all_unpaid"):
        return _err(tool, "which must be overdue or all_unpaid.")
    balance_row = conn.execute("SELECT balance FROM bank_txns ORDER BY rowid DESC LIMIT 1").fetchone()
    balance = _round(balance_row["balance"] if balance_row else 0)
    owing = unpaid_vendors(conn, overdue_only=(which == "overdue"))
    if which == "overdue":
        pay = owing["figures"]["overdue"]
    else:
        pay = owing["figures"]["outstanding"]
    return {
        "ok": True,
        "tool": tool,
        "filters": {"which": which, "as_of": "2026-11-30"},
        "sheets": ["Bank statement", "Vendor payables"],
        "figures": {
            "bank_balance": balance,
            "vendors": owing["figures"]["vendors"],
            "amount_to_pay": pay,
            "cash_left": _round(balance - pay),
        },
        "rows": [],
        "notes": (
            "Bank balance is the last running balance on the Bank statement, 30 Nov 2026. "
            "overdue pays only the overdue buckets. all_unpaid pays the full outstanding, including bills not yet due."
        ),
    }


TOOL_FNS = {
    "sales": sales,
    "payout_vs_sales": payout_vs_sales,
    "unpaid_vendors": unpaid_vendors,
    "outlet_ranking": outlet_ranking,
    "cash_after_paying": cash_after_paying,
}


def run_tool(conn: sqlite3.Connection, name: str, args: dict | None) -> dict:
    fn = TOOL_FNS.get(name)
    if fn is None:
        return _err(name or "unknown", f"Unknown tool {name}.")
    clean = dict(args or {})
    clean.pop("conn", None)
    try:
        return fn(conn, **clean)
    except TypeError as exc:
        return _err(name, f"Could not call {name}: {exc}")

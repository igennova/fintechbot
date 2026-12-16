"""Turn tool results into the reply. This file owns every rupee figure."""

from __future__ import annotations


def inr(value) -> str:
    number = float(value or 0)
    sign = "-" if number < 0 else ""
    whole, frac = f"{abs(number):.2f}".split(".")
    if len(whole) <= 3:
        grouped = whole
    else:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.append(head[-2:])
            head = head[:-2]
        if head:
            parts.append(head)
        grouped = ",".join(reversed(parts)) + "," + tail
    return f"{sign}₹{grouped}.{frac}"


def _audit(result: dict) -> str:
    filters = result.get("filters") or {}
    bits = []
    for key in ("platform", "month", "outlet", "channel", "which", "as_of", "metric"):
        if key in filters and filters[key] not in (None, "none"):
            bits.append(str(filters[key]))
    if filters.get("group_by") not in (None, "none"):
        bits.append(f"by {filters['group_by']}")
    if filters.get("overdue_only"):
        bits.append("overdue only")
    sheets = ", ".join(result.get("sheets") or [])
    return " · ".join(bits + [f"Sheets: {sheets}"])


def _sales(result: dict) -> list[str]:
    figures = result["figures"]
    lines = [
        _audit(result),
        f"Net sales {inr(figures['net_sales'])}",
        f"Gross sales {inr(figures['gross_sales'])}",
        f"Orders {figures['orders']:,.0f}",
    ]
    for row in result["rows"]:
        lines.append(f"- {row['name']}: net {inr(row['net_sales'])}")
    return lines


def _payout(result: dict) -> list[str]:
    figures = result["figures"]
    lines = [
        _audit(result),
        f"POS net sales {inr(figures['net_sales'])}",
        f"Payout expected (payout date in this month) {inr(figures['payout_expected'])}",
        f"Amount received {inr(figures['amount_received'])}",
        f"Short received {inr(figures['short_received'])}",
        f"Sales minus received {inr(figures['sales_minus_received'])}",
    ]
    if "biggest_gap_outlet" in figures:
        lines.append(
            f"Biggest gap: {figures['biggest_gap_outlet']} {inr(figures['biggest_gap'])}"
        )
    for row in result["rows"]:
        mark = "  ← biggest gap" if row.get("biggest_gap") else ""
        lines.append(
            f"- {row['name']}: sales {inr(row['net_sales'])}, received {inr(row['amount_received'])}, "
            f"gap {inr(row['sales_minus_received'])}{mark}"
        )
    lines.append(result["notes"])
    return lines


def _vendors(result: dict) -> list[str]:
    figures = result["figures"]
    lines = [
        _audit(result),
        f"Vendors {figures['vendors']}",
        f"Outstanding {inr(figures['outstanding'])}",
        f"Of which overdue {inr(figures['overdue'])}",
    ]
    for row in result["rows"]:
        if "vendor_id" in row:
            lines.append(
                f"- {row['name']} ({row['vendor_id']}): outstanding {inr(row['outstanding'])}, "
                f"overdue {inr(row['overdue'])}, credit {row['credit_days']} days"
            )
        else:
            lines.append(
                f"- {row['name']}: {row['vendors']} vendors, outstanding {inr(row['outstanding'])}, "
                f"overdue {inr(row['overdue'])}"
            )
    lines.append(result["notes"])
    return lines


def _ranking(result: dict) -> list[str]:
    figures = result["figures"]
    lines = [
        _audit(result),
        f"Best outlet: {figures['winner']} by {figures['metric']} {inr(figures['value']) if figures['metric'] != 'orders' else figures['value']}",
    ]
    for index, row in enumerate(result["rows"], start=1):
        value = row[result["filters"]["metric"]]
        shown = inr(value) if result["filters"]["metric"] != "orders" else f"{value:,.0f}"
        lines.append(f"{index}. {row['name']} {shown}")
    lines.append(result["notes"])
    return lines


def _cash(result: dict) -> list[str]:
    figures = result["figures"]
    return [
        _audit(result),
        f"Bank balance {inr(figures['bank_balance'])}",
        f"Vendors in this payment {figures['vendors']}",
        f"Amount to pay {inr(figures['amount_to_pay'])}",
        f"Cash left {inr(figures['cash_left'])}",
        result["notes"],
    ]


FORMATTERS = {
    "sales": _sales,
    "payout_vs_sales": _payout,
    "unpaid_vendors": _vendors,
    "outlet_ranking": _ranking,
    "cash_after_paying": _cash,
}


def format_results(results: list[dict]) -> str:
    blocks = []
    for result in results:
        if not result.get("ok"):
            blocks.append(result.get("error") or "That filter is not in the books.")
            continue
        formatter = FORMATTERS[result["tool"]]
        blocks.append("\n".join(formatter(result)))
    return "\n\n".join(blocks).strip()

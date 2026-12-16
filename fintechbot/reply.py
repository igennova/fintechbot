"""Turn tool results into the reply. This file owns every rupee figure."""

from __future__ import annotations

import html


def _esc(value) -> str:
    return html.escape(str(value), quote=False)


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


def _header(title: str, result: dict) -> list[str]:
    filters = result.get("filters") or {}
    bits = []
    for key in ("platform", "month", "outlet", "channel", "which", "as_of", "metric"):
        if key in filters and filters[key] not in (None, "none", "all", ""):
            bits.append(_esc(filters[key]))
    if filters.get("outlet") == "all":
        bits.append("all outlets")
    if filters.get("group_by") not in (None, "none"):
        bits.append(f"by {_esc(filters['group_by'])}")
    if filters.get("overdue_only"):
        bits.append("overdue only")
    sheets = ", ".join(_esc(s) for s in (result.get("sheets") or []))
    suffix = f" · {' · '.join(bits)}" if bits else ""
    return [
        f"<b>{_esc(title)}</b>{suffix}",
        f"<i>Sheets: {sheets}</i>",
        "",
    ]


def _sales(result: dict) -> list[str]:
    figures = result["figures"]
    lines = _header("Sales Summary", result)
    lines.extend(
        [
            f"• <b>Net sales:</b> {inr(figures['net_sales'])}",
            f"• <b>Gross sales:</b> {inr(figures['gross_sales'])}",
            f"• <b>Orders:</b> {figures['orders']:,.0f}",
        ]
    )
    if result["rows"]:
        lines.extend(["", "<b>Breakdown</b>"])
        for row in result["rows"]:
            lines.append(f"• <b>{_esc(row['name'])}:</b> {inr(row['net_sales'])}")
    return lines


def _payout(result: dict) -> list[str]:
    figures = result["figures"]
    platform = (result.get("filters") or {}).get("platform") or "Aggregator"
    lines = _header(f"{platform} Payout vs Sales", result)
    lines.extend(
        [
            f"• <b>POS net sales:</b> {inr(figures['net_sales'])}",
            f"• <b>Payout expected:</b> {inr(figures['payout_expected'])}",
            f"• <b>Amount received:</b> {inr(figures['amount_received'])}",
            f"• <b>Short received:</b> {inr(figures['short_received'])}",
            f"• <b>Sales − received:</b> {inr(figures['sales_minus_received'])}",
        ]
    )
    if "biggest_gap_outlet" in figures:
        lines.append(
            f"• <b>Biggest gap:</b> {_esc(figures['biggest_gap_outlet'])} ({inr(figures['biggest_gap'])})"
        )
    if result["rows"]:
        lines.extend(["", "<b>By Outlet</b>"])
        for row in result["rows"]:
            mark = "  <b>← biggest gap</b>" if row.get("biggest_gap") else ""
            lines.append(
                f"• <b>{_esc(row['name'])}:</b> sales {inr(row['net_sales'])} | "
                f"received {inr(row['amount_received'])} | gap {inr(row['sales_minus_received'])}{mark}"
            )
    lines.extend(["", f"<i>{_esc(result['notes'])}</i>"])
    return lines


def _vendors(result: dict) -> list[str]:
    figures = result["figures"]
    overdue_only = (result.get("filters") or {}).get("overdue_only")
    title = "Overdue Vendors" if overdue_only else "Unpaid Vendors"
    lines = _header(title, result)
    lines.extend(
        [
            f"• <b>Vendors:</b> {figures['vendors']}",
            f"• <b>Total outstanding:</b> {inr(figures['outstanding'])}",
            f"• <b>Of which overdue:</b> {inr(figures['overdue'])}",
        ]
    )
    if result["rows"]:
        lines.extend(["", "<b>Details</b>"])
        for row in result["rows"]:
            if "vendor_id" in row:
                lines.append(
                    f"• <b>{_esc(row['name'])}</b> (<code>{_esc(row['vendor_id'])}</code>) — "
                    f"{inr(row['outstanding'])} (overdue {inr(row['overdue'])}, {row['credit_days']}d)"
                )
            else:
                lines.append(
                    f"• <b>{_esc(row['name'])}:</b> {row['vendors']} vendors — "
                    f"{inr(row['outstanding'])} (overdue {inr(row['overdue'])})"
                )
    lines.extend(["", f"<i>{_esc(result['notes'])}</i>"])
    return lines


def _ranking(result: dict) -> list[str]:
    figures = result["figures"]
    metric = figures["metric"]
    top_val = inr(figures["value"]) if metric != "orders" else f"{figures['value']:,.0f}"
    lines = _header("Outlet Ranking", result)
    lines.append(f"<b>Best outlet:</b> {_esc(figures['winner'])} ({top_val})")
    if result["rows"]:
        lines.append("")
        for index, row in enumerate(result["rows"], start=1):
            value = row[result["filters"]["metric"]]
            shown = inr(value) if metric != "orders" else f"{value:,.0f}"
            lines.append(f"{index}. <b>{_esc(row['name'])}</b> — {shown}")
    lines.extend(["", f"<i>{_esc(result['notes'])}</i>"])
    return lines


def _cash(result: dict) -> list[str]:
    figures = result["figures"]
    lines = _header("Cash After Paying Vendors", result)
    lines.extend(
        [
            f"• <b>Bank balance:</b> {inr(figures['bank_balance'])}",
            f"• <b>Vendors in payment:</b> {figures['vendors']}",
            f"• <b>Amount to pay:</b> {inr(figures['amount_to_pay'])}",
            f"• <b>Cash left:</b> {inr(figures['cash_left'])}",
            "",
            f"<i>{_esc(result['notes'])}</i>",
        ]
    )
    return lines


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
            blocks.append(_esc(result.get("error") or "That filter is not in the books."))
            continue
        formatter = FORMATTERS[result["tool"]]
        blocks.append("\n".join(formatter(result)))
    return "\n\n".join(blocks).strip()

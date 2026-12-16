"""Bar charts for tool results. The text reply still carries the exact rupees."""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

SALES = "#1F4E46"
RECEIVED = "#E08A3C"
SINGLE = "#1F4E46"


def _compact(value: float) -> str:
    number = float(value)
    sign = "-" if number < 0 else ""
    amount = abs(number)
    if amount >= 10_000_000:
        return f"{sign}{amount / 10_000_000:.2f} Cr"
    if amount >= 100_000:
        return f"{sign}{amount / 100_000:.2f} L"
    return f"{sign}{amount:,.0f}"


def _title(result: dict) -> str:
    filters = result.get("filters") or {}
    bits = [str(filters[key]) for key in ("platform", "month", "outlet", "which", "metric") if filters.get(key)]
    if result["tool"] == "unpaid_vendors":
        bits = ["Overdue vendors" if filters.get("overdue_only") else "Unpaid vendors", "30 Nov 2026"]
    if result["tool"] == "cash_after_paying":
        bits = ["Cash if we pay", filters.get("which", "")]
    return " · ".join(bit for bit in bits if bit)


def _bars(result: dict) -> tuple[str, list[str], list[tuple[str, list[float]]]] | None:
    if not result.get("ok"):
        return None
    tool = result["tool"]
    figures = result["figures"]
    rows = result.get("rows") or []
    title = _title(result)

    if tool == "payout_vs_sales" and rows:
        ordered = list(reversed(rows))
        return (
            title,
            [row["name"] for row in ordered],
            [
                ("POS net sales", [row["net_sales"] for row in ordered]),
                ("Amount received", [row["amount_received"] for row in ordered]),
            ],
        )
    if tool == "payout_vs_sales":
        return (
            title,
            ["POS net sales", "Payout expected", "Amount received"],
            [("INR", [figures["net_sales"], figures["payout_expected"], figures["amount_received"]])],
        )
    if tool == "outlet_ranking" and rows:
        metric = result["filters"]["metric"]
        ordered = list(reversed(rows))
        return title, [row["name"] for row in ordered], [(metric, [row[metric] for row in ordered])]
    if tool == "sales" and rows:
        ordered = list(reversed(rows))
        return title, [row["name"] for row in ordered], [("Net sales", [row["net_sales"] for row in ordered])]
    if tool == "unpaid_vendors" and rows:
        top = rows[:12]
        ordered = list(reversed(top))
        key = "overdue" if result["filters"].get("overdue_only") else "outstanding"
        return title + " (top 12)", [row["name"] for row in ordered], [(key, [row[key] for row in ordered])]
    if tool == "cash_after_paying":
        return (
            title,
            ["Bank balance", "Amount to pay", "Cash left"],
            [("INR", [figures["bank_balance"], figures["amount_to_pay"], figures["cash_left"]])],
        )
    return None


def _render(title: str, labels: list[str], series: list[tuple[str, list[float]]]) -> bytes:
    count = len(labels)
    height = max(3.2, 0.48 * count + 1.4)
    fig, ax = plt.subplots(figsize=(8.2, height), dpi=140)
    colors = [SALES, RECEIVED]
    bar_height = 0.36 if len(series) > 1 else 0.62
    positions = list(range(count))
    for index, (name, values) in enumerate(series):
        offset = (index - (len(series) - 1) / 2) * bar_height
        y = [pos + offset for pos in positions]
        color = colors[index % len(colors)] if len(series) > 1 else SINGLE
        ax.barh(y, values, height=bar_height * 0.9, color=color, label=name if len(series) > 1 else None)
        for y_pos, value in zip(y, values):
            ax.text(value, y_pos, f"  {_compact(value)}", va="center", ha="left", fontsize=8, color="#1A1A1A")
    ax.set_yticks(positions)
    ax.set_yticklabels(labels, fontsize=9)
    ax.set_xlabel("₹  (L = lakh, Cr = crore)", fontsize=8, color="#444")
    ax.set_title(title, loc="left", fontsize=12, pad=10)
    peak = max(max(values) for _, values in series)
    ax.set_xlim(0, peak * 1.28 if peak else 1)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if len(series) > 1:
        ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png")
    plt.close(fig)
    return buffer.getvalue()


def chart_images(results: list[dict]) -> list[tuple[str, bytes]]:
    images = []
    for result in results:
        bars = _bars(result)
        if bars is None:
            continue
        title, labels, series = bars
        if not labels:
            continue
        images.append((title, _render(title, labels, series)))
    return images

"""Function totals must match the Summary sheet."""

from __future__ import annotations

import unittest

from openpyxl import load_workbook

from fintechbot.agent import lock_payout_args
from fintechbot.db import XLSX, load
from fintechbot.tools import cash_after_paying, outlet_ranking, payout_vs_sales, sales, unpaid_vendors

def summary_blocks():
    wb = load_workbook(XLSX, data_only=True)
    rows = list(wb["Summary"].iter_rows(values_only=True))
    wb.close()
    blocks = {}
    current = None
    for row in rows:
        label = row[0]
        if label in (
            "Net sales by outlet",
            "Net sales by channel",
            "Purchases by location (invoice total incl. GST)",
            "Open balances as of 30 Nov 2026",
        ):
            current = label
            blocks[current] = []
            continue
        if current and label not in (None, "Outlet", "Channel", "Bill to", "Item", "Total"):
            blocks[current].append(row)
        if label == "Total":
            blocks[current].append(row)
            current = None
    return blocks


class TieOutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = load()
        cls.summary = summary_blocks()

    def test_net_sales_by_outlet(self):
        months = ("2026-09", "2026-10", "2026-11")
        for row in self.summary["Net sales by outlet"]:
            if row[0] == "Total":
                continue
            for index, month in enumerate(months, start=1):
                result = sales(self.conn, month=month, outlet=row[0])
                self.assertTrue(result["ok"])
                self.assertAlmostEqual(result["figures"]["net_sales"], float(row[index]), places=2)

    def test_net_sales_by_channel(self):
        months = ("2026-09", "2026-10", "2026-11")
        for row in self.summary["Net sales by channel"]:
            if row[0] == "Total":
                continue
            for index, month in enumerate(months, start=1):
                result = sales(self.conn, month=month, channel=row[0])
                self.assertAlmostEqual(result["figures"]["net_sales"], float(row[index]), places=2)

    def test_october_zomato_matches_summary(self):
        result = payout_vs_sales(self.conn, month="2026-10", platform="Zomato")
        self.assertAlmostEqual(result["figures"]["net_sales"], 2883611, places=2)
        self.assertGreater(result["figures"]["amount_received"], 0)

    def test_best_outlet_october(self):
        result = outlet_ranking(self.conn, month="2026-10")
        self.assertEqual(result["figures"]["winner"], "Koramangala")
        self.assertAlmostEqual(result["figures"]["value"], 2910851, places=2)

    def test_best_outlet_november(self):
        result = outlet_ranking(self.conn, month="2026-11")
        self.assertEqual(result["figures"]["winner"], "Koramangala")
        self.assertAlmostEqual(result["figures"]["value"], 2401319, places=2)

    def test_payables_match_summary(self):
        balances = {row[0]: float(row[1]) for row in self.summary["Open balances as of 30 Nov 2026"]}
        owing = unpaid_vendors(self.conn)
        self.assertAlmostEqual(owing["figures"]["outstanding"], balances["Vendor payables outstanding"], places=2)
        cash = cash_after_paying(self.conn, which="all_unpaid")
        self.assertAlmostEqual(cash["figures"]["bank_balance"], balances["Bank closing balance"], places=2)
        self.assertAlmostEqual(
            cash["figures"]["cash_left"],
            balances["Bank closing balance"] - balances["Vendor payables outstanding"],
            places=2,
        )

    def test_purchase_balances_match_summary(self):
        total = self.conn.execute(
            "SELECT ROUND(SUM(invoice_total), 2) total, ROUND(SUM(amount_paid), 2) paid, ROUND(SUM(balance_due), 2) due FROM purchase_invoices"
        ).fetchone()
        summary_total = [row for row in self.summary["Purchases by location (invoice total incl. GST)"] if row[0] == "Total"][0]
        self.assertAlmostEqual(total["total"], float(summary_total[2]), places=2)
        self.assertAlmostEqual(total["paid"], float(summary_total[3]), places=2)
        self.assertAlmostEqual(total["due"], float(summary_total[4]), places=2)

    def test_followup_keeps_zomato_october(self):
        locked = lock_payout_args(
            "Break that down by outlet",
            {"month": "2026-11", "platform": "Swiggy", "group_by": "outlet"},
            {"month": "2026-10", "platform": "Zomato", "outlet": "all"},
        )
        self.assertEqual(locked["platform"], "Zomato")
        self.assertEqual(locked["month"], "2026-10")
        self.assertEqual(locked["group_by"], "outlet")

    def test_followup_without_memory_does_not_guess_platform(self):
        locked = lock_payout_args(
            "Break that down by outlet",
            {"month": "2026-11", "platform": "Swiggy"},
            {},
        )
        self.assertEqual(locked["platform"], "")
        self.assertEqual(locked["month"], "")

    def test_rejects_a_bad_month(self):
        result = payout_vs_sales(self.conn, month="2025-10", platform="Zomato")
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()

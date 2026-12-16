"""Tests for Telegram HTML formatting and newline-safe message splitting."""

from __future__ import annotations

import unittest

from fintechbot.bot import split_message
from fintechbot.db import load
from fintechbot.reply import format_results
from fintechbot.tools import cash_after_paying, outlet_ranking, payout_vs_sales, unpaid_vendors


class ReplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = load()

    def test_split_message_prefers_line_boundaries(self):
        lines = [f"- Vendor {i}: outstanding ₹1,000.00, credit 30 days" for i in range(40)]
        text = "\n".join(lines)
        chunks = split_message(text, limit=300)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 300)
            for line in chunk.splitlines():
                self.assertIn(line, lines)
        self.assertEqual("\n".join(chunks), text)

    def test_unpaid_vendors_reply_escapes_ampersands_and_formats_cleanly(self):
        result = unpaid_vendors(self.conn)
        formatted = format_results([result])
        self.assertIn("<b>Unpaid Vendors</b>", formatted)
        self.assertIn("Ashirwad Oil Mills &amp; Sons", formatted)
        self.assertIn("<code>V014</code>", formatted)
        self.assertIn("₹42,11,215.50", formatted)
        self.assertIn("₹18,60,082.70", formatted)
        # When split into Telegram-sized chunks, every chunk stays <= 4000 chars with intact HTML tags
        chunks = split_message(formatted, 4000)
        self.assertGreaterEqual(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 4000)
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))
            self.assertEqual(chunk.count("<code>"), chunk.count("</code>"))

    def test_other_formatters_produce_valid_sections(self):
        payout = format_results([payout_vs_sales(self.conn, month="2026-10", platform="Zomato", group_by="outlet")])
        self.assertIn("<b>Zomato Payout vs Sales</b>", payout)
        self.assertIn("<b>← biggest gap</b>", payout)

        ranking = format_results([outlet_ranking(self.conn, month="2026-11")])
        self.assertIn("<b>Outlet Ranking</b>", ranking)
        self.assertIn("1. <b>Koramangala</b>", ranking)

        cash = format_results([cash_after_paying(self.conn, which="overdue")])
        self.assertIn("<b>Cash After Paying Vendors</b>", cash)


if __name__ == "__main__":
    unittest.main()

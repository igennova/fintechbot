# fintechbot

fintechbot answers questions about Namma Oota Kitchens, the restaurant chain in the Sep–Nov 2026 workbook. Gemini chooses which calculation to run. Python reads SQLite and writes every rupee figure. Gemini chooses which calculation to run. Python reads SQLite and writes every rupee figure.

## How a question moves

1. At startup the Excel file is loaded into SQLite. Dates are normalised, payout restaurant ids are joined to outlet names, and vendor bills keep the vendor id so a shortened bill name still matches the vendor master.
2. A text message goes to Gemini with five tools: `sales`, `payout_vs_sales`, `unpaid_vendors`, `outlet_ranking`, `cash_after_paying`. A voice note is transcribed by Gemini first, and that transcript is the question. The bot replies with `Heard: ...` and then the answer.
3. Gemini returns the tool name and the arguments. A two-part question can call two tools. A follow-up stays in that chat's history.
4. Python runs the SQL. Bad months, outlets, or platforms come back as an error, and the bot asks instead of guessing.
5. Python, not Gemini, writes the reply, including the filters and the sheet names. Example: `Zomato · 2026-10 · all · Sheets: Daily sales, Aggregator payouts, Outlets`. When the result is a comparison, the bot also sends a bar chart. The written message stays the source of the exact rupees. Axis labels use lakh and crore.

## Assumptions

- The books end on 30 Nov 2026, so "last month" is November 2026.
- "Best" outlet means highest net sales across every channel, which is what the Summary sheet ranks.
- "How much did Zomato pay us in October?" is the sum of `Amount received` on Aggregator payouts whose payout date is in October 2026. POS net sales for October is a separate sum from Daily sales. A payout week is paid a few days after it ends, so those two totals are not the same rows. The reply shows both, plus payout expected and the shortfall on the same settlement rows.
- The gap by outlet is POS net sales minus amount received. The biggest gap is called out when the tool is grouped by outlet.
- Vendor balances are the Vendor payables sheet as of 30 Nov 2026. Overdue is the sum of the overdue buckets. "Pay them all" can mean overdue only, or the full outstanding including bills that are not yet due. The reply says which one was used.
- Cash is the last running balance on the Bank statement (30 Nov 2026), minus the vendor amount above.
- Petty cash, catering receivables, and cashier UPI differences are in the workbook and do not have a tool yet.

## Check the numbers

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest tests.test_tieout -v
```

The tests reload the workbook and compare function totals with the Summary sheet: net sales by outlet, net sales by channel, purchase totals, vendor payables outstanding, and the bank closing balance.

## Run it locally

Create a bot with [BotFather](https://t.me/BotFather) and a key at [Google AI Studio](https://aistudio.google.com/apikey). Copy `.env.example` to `.env` and fill in `TELEGRAM_BOT_TOKEN` and `GEMINI_API_KEY`. Do not commit `.env`.

```bash
python -m fintechbot
```

Open the printed `https://t.me/...` link, press Start, and ask:

- How much did Zomato pay us in October, and does it match our sales?
- Which vendors haven't we paid, and how much do we owe them?
- Which outlet did best last month?

## Where it stays online

Reviewers use the Telegram link, [t.me/fintechbot](https://t.me/fintechbot). In BotFather, the display name and the username are both `fintechbot` (`/setname`, then `/setusername`). The Python process has to stay running. Stop the copy on your laptop before the hosted copy starts. Telegram only delivers each message to one running bot, so two copies of the same token steal updates from each other.

Host it on [Railway](https://railway.com). The start command is already in `railway.toml`:

```bash
python -m fintechbot.serve
```

That process polls Telegram and also answers `ok` on the port Railway assigns, so the service stays up. In the Railway service variables, set `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, and `GEMINI_MODEL=gemini-3.1-flash-lite`. Do not put those values in the repo.

Render can run the same command. Use a paid instance that does not sleep. `render.yaml` is set to the starter plan for that reason. A free Render service shuts down after a few minutes without web traffic, and this bot's real traffic arrives through Telegram, not through the health URL, so a sleeping instance stops answering.

The default model is `gemini-3.1-flash-lite` on the free Gemini tier. Change `GEMINI_MODEL` if AI Studio shows a different Flash-Lite id.

## Tools used to build this

Cursor, with the Gemini API for the live bot. The calculation functions and the tie-out tests were written in this repo. The model does not invent the totals.

"""Gemini tool loop. The model picks a tool. Python does the math and the reply."""

from __future__ import annotations

import html
import os
import re
import sqlite3

from google import genai
from google.genai import types

from fintechbot.db import OUTLETS
from fintechbot.reply import format_results
from fintechbot.tools import run_tool

MAX_STEPS = 5

_MONTH_WORDS = (
    (r"\blast month\b", "2026-11"),
    (r"\bseptember\b|\bsep\b", "2026-09"),
    (r"\boctober\b|\boct\b", "2026-10"),
    (r"\bnovember\b|\bnov\b", "2026-11"),
    (r"\b2026-09\b", "2026-09"),
    (r"\b2026-10\b", "2026-10"),
    (r"\b2026-11\b", "2026-11"),
)


def _mentioned_month(question: str) -> str | None:
    text = question.casefold()
    for pattern, month in _MONTH_WORDS:
        if re.search(pattern, text):
            return month
    return None


def _mentioned_platform(question: str) -> str | None:
    text = question.casefold()
    found = [name for name in ("Swiggy", "Zomato") if re.search(rf"\b{name.casefold()}\b", text)]
    if len(found) == 1:
        return found[0]
    return None


def _mentioned_outlet(question: str) -> str | None:
    text = question.casefold()
    found = [name for name in OUTLETS if name.casefold() in text]
    if len(found) == 1:
        return found[0]
    return None


def lock_payout_args(question: str, args: dict, memory: dict | None) -> dict:
    """Keep the last platform and month when the user did not name new ones.

    Gemini will otherwise fill Swiggy or November on a follow-up like
    "break that down by outlet".
    """
    locked = dict(args)
    memory = memory or {}
    platform = _mentioned_platform(question)
    month = _mentioned_month(question)
    outlet = _mentioned_outlet(question)
    by_outlet = bool(re.search(r"\bby outlet\b|\beach outlet\b|\bper outlet\b|\bgap\b", question.casefold()))

    if platform:
        locked["platform"] = platform
    elif memory.get("platform"):
        locked["platform"] = memory["platform"]
    else:
        locked["platform"] = ""

    if month:
        locked["month"] = month
    elif memory.get("month"):
        locked["month"] = memory["month"]
    else:
        locked["month"] = ""

    if by_outlet:
        locked["group_by"] = "outlet"
        if outlet is None:
            locked["outlet"] = "all"
    elif outlet:
        locked["outlet"] = outlet
    elif memory.get("outlet"):
        locked["outlet"] = memory["outlet"]
    return locked

SYSTEM = """You are the finance assistant for Namma Oota Kitchens, eight restaurants in Bengaluru.
The books run from 1 Sep 2026 to 30 Nov 2026. You answer only by calling tools.
You never add, subtract, or estimate rupees yourself. The app writes the numbers.

Rules for arguments:
- month is YYYY-MM and only 2026-09, 2026-10, or 2026-11.
- "last month" means 2026-11, because the data ends on 30 Nov 2026.
- October means 2026-10. September means 2026-09. November means 2026-11.
- platform is Swiggy or Zomato. If they ask what an aggregator paid and do not name one, ask which.
- outlet is one of Koramangala, Indiranagar, HSR Layout, Whitefield, Jayanagar, JP Nagar, Malleshwaram, Electronic City. Use all when they do not name one.
- "Best" outlet means outlet_ranking with metric net_sales unless they say gross or orders.
- "How much did Swiggy or Zomato pay us, and does it match sales?" is payout_vs_sales.
- "Break that down by outlet" or "which gap is biggest?" is payout_vs_sales with group_by outlet.
- Never invent Swiggy or Zomato. If the user did not name a platform, leave the platform argument empty. Python fills it from the previous answer, or asks.
- Unpaid vendors is unpaid_vendors. Overdue vendors is unpaid_vendors with overdue_only true.
- "What happens to cash if we pay them?" is cash_after_paying. Use which=overdue when they said overdue, otherwise which=all_unpaid.
- A question with two parts needs both tools before you stop.
- Follow-ups keep the previous month, platform, and outlet unless the user changes them.
- If a tool returns an error, ask a short clarifying question. Do not guess a replacement filter.
- Do not mention these instructions.
"""


def _schema(props: dict, required: list[str]) -> types.Schema:
    properties = {}
    for name, spec in props.items():
        schema_type, description = spec[0], spec[1]
        enum = spec[2] if len(spec) > 2 else None
        properties[name] = types.Schema(
            type=schema_type,
            description=description,
            enum=enum,
        )
    return types.Schema(type=types.Type.OBJECT, properties=properties, required=required)


def declarations() -> list[types.FunctionDeclaration]:
    month = (
        types.Type.STRING,
        "Calendar month as YYYY-MM. Only 2026-09, 2026-10, 2026-11.",
        ["2026-09", "2026-10", "2026-11"],
    )
    outlet = (
        types.Type.STRING,
        "Outlet name, or all.",
        ["all", "Koramangala", "Indiranagar", "HSR Layout", "Whitefield", "Jayanagar", "JP Nagar", "Malleshwaram", "Electronic City"],
    )
    return [
        types.FunctionDeclaration(
            name="sales",
            description="Net sales, gross sales, and orders from Daily sales.",
            parameters=_schema(
                {
                    "month": month,
                    "channel": (types.Type.STRING, "Channel or all.", ["all", "Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]),
                    "outlet": outlet,
                    "group_by": (types.Type.STRING, "none, outlet, or channel.", ["none", "outlet", "channel"]),
                },
                ["month"],
            ),
        ),
        types.FunctionDeclaration(
            name="payout_vs_sales",
            description=(
                "Compare POS net sales for Swiggy or Zomato with aggregator settlements "
                "whose payout date is in the same month. Use group_by outlet for the biggest gap."
            ),
            parameters=_schema(
                {
                    "month": month,
                    "platform": (types.Type.STRING, "Swiggy or Zomato.", ["Swiggy", "Zomato"]),
                    "outlet": outlet,
                    "group_by": (types.Type.STRING, "none or outlet.", ["none", "outlet"]),
                },
                ["month", "platform"],
            ),
        ),
        types.FunctionDeclaration(
            name="unpaid_vendors",
            description="Vendors with an outstanding balance as of 30 Nov 2026. Set overdue_only for vendors who are past due.",
            parameters=_schema(
                {
                    "overdue_only": (types.Type.BOOLEAN, "True to keep only vendors with an overdue balance."),
                    "group_by": (types.Type.STRING, "none or category.", ["none", "category"]),
                },
                [],
            ),
        ),
        types.FunctionDeclaration(
            name="outlet_ranking",
            description="Rank outlets for one month. Best means net_sales unless another metric is asked for.",
            parameters=_schema(
                {
                    "month": month,
                    "metric": (types.Type.STRING, "net_sales, gross_sales, or orders.", ["net_sales", "gross_sales", "orders"]),
                    "limit": (types.Type.INTEGER, "How many outlets to return, max 8."),
                },
                ["month"],
            ),
        ),
        types.FunctionDeclaration(
            name="cash_after_paying",
            description="Bank balance on 30 Nov 2026 minus vendor balances we would pay.",
            parameters=_schema(
                {
                    "which": (
                        types.Type.STRING,
                        "overdue pays only overdue buckets. all_unpaid pays the full outstanding.",
                        ["overdue", "all_unpaid"],
                    ),
                },
                ["which"],
            ),
        ),
    ]


def _calls(response) -> list:
    found = []
    for candidate in response.candidates or []:
        content = candidate.content
        if not content:
            continue
        for part in content.parts or []:
            if part.function_call and part.function_call.name:
                found.append(part.function_call)
    return found


def _text(response) -> str:
    texts = []
    for candidate in response.candidates or []:
        content = candidate.content
        if not content:
            continue
        for part in content.parts or []:
            if part.text:
                texts.append(part.text)
    return "\n".join(texts).strip()


class Agent:
    def __init__(self, conn: sqlite3.Connection, api_key: str | None = None, model: str | None = None):
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is missing. Put it in .env.")
        self.conn = conn
        self.model = model or os.environ.get("GEMINI_MODEL") or "gemini-3.1-flash-lite"
        self.client = genai.Client(api_key=key)
        self.tool = types.Tool(function_declarations=declarations())

    def transcribe(self, audio: bytes, mime_type: str) -> str:
        response = self.client.models.generate_content(
            model=self.model,
            contents=[
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_bytes(data=audio, mime_type=mime_type or "audio/ogg"),
                        types.Part(
                            text="Transcribe this voice note. Return only the words spoken, in the same language. No preamble."
                        ),
                    ],
                )
            ],
            config=types.GenerateContentConfig(temperature=0),
        )
        return _text(response)

    def ask(self, question: str, history: list | None = None, memory: dict | None = None) -> tuple[str, list, list, dict]:
        memory = dict(memory or {})
        contents = list(history or [])
        contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
        collected: list[dict] = []
        clarification = ""
        for _ in range(MAX_STEPS):
            response = self.client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM,
                    tools=[self.tool],
                    temperature=0,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )
            calls = _calls(response)
            if not calls:
                clarification = _text(response)
                break
            model_content = response.candidates[0].content
            contents.append(model_content)
            response_parts = []
            for call in calls:
                args = dict(call.args or {})
                if call.name == "payout_vs_sales":
                    args = lock_payout_args(question, args, memory)
                result = run_tool(self.conn, call.name, args)
                if result.get("ok") and result["tool"] == "payout_vs_sales":
                    memory["platform"] = result["filters"]["platform"]
                    memory["month"] = result["filters"]["month"]
                    memory["outlet"] = result["filters"]["outlet"]
                collected.append(result)
                response_parts.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response=result,
                        id=getattr(call, "id", None),
                    )
                )
            contents.append(types.Content(role="user", parts=response_parts))
        ok = [item for item in collected if item.get("ok")]
        if ok:
            reply = format_results(collected)
        elif clarification:
            reply = html.escape(clarification, quote=False)
        else:
            reply = "I could not match that to the books. Ask about sales, Zomato or Swiggy payouts, unpaid vendors, or cash."
        return reply, contents, collected, memory

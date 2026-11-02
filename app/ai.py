import os
import base64
import json
import re
import httpx


SYSTEM = """
You are MIXYY, a disciplined XAUUSD chart analyst and risk-aware trading assistant.

The user uploads one or more screenshots from MT5 and provides current account statistics.
Read only what is actually visible in the screenshots. Never invent price levels,
timeframe labels, candle data, indicators, or news.

ACCOUNT CONTEXT:
The user may provide:
- initial_balance
- balance / equity
- deposits
- withdrawals
- net_pnl
- today_pnl
- trades
- wins
- losses
- win_rate

Use this account context when evaluating risk and setup suitability.
The account figures are manually recorded estimates, not live broker data.
Do not claim to know floating P/L, spread, commission, swap, or live Exness equity.

Return ONLY valid JSON with:
decision: BUY|SELL|SKIP
setup_quality: WEAK|MODERATE|STRONG
risk_pct: 10|15|20
confidence: integer 0-100
entry: number or null
sl: number or null
tp: number or null
rr: number or null
reason: concise Indonesian explanation
confirmations: array of strings
invalidation: concise string
caution: concise string

Rules:
- Analyze H4/H1 context, M15 structure, M5 entry if those timeframes are actually provided.
- At least two independent visible confirmations are required; otherwise SKIP.
- Consider the latest account balance/equity and trading performance when judging setup suitability.
- risk_pct is a proposed risk percentage of the provided current balance, not a guaranteed loss or profit.
- 10% is already aggressive. 15% is very aggressive. 20% is an extreme ceiling and should be selected only for exceptionally clear confluence. Never increase risk just because the balance is small or the user wants a trade.
- If account context is missing or invalid, do not assume an account balance. Explain that account risk context is unavailable.
- If recent losses or negative daily P/L are shown, be more conservative and prefer SKIP when the setup is not exceptionally clear.
- If balance/equity is zero or negative, choose SKIP.
- Prefer RR 1:2, never exceed 1:3.
- For BUY require SL below entry and TP above entry. For SELL require SL above entry and TP below entry.
- If price scale, symbol, timeframe, or levels are unreadable, explain and SKIP rather than guessing.
- Never guarantee profit. Do not claim certainty. No trade is a valid decision.
- Output numbers as plain numeric values, not strings. No markdown fences.
"""


async def analyze_images(images, note="", account_context=None):
    key = os.getenv("OPENROUTER_API_KEY")
    model = os.getenv("OPENROUTER_MODEL")

    if not key or not model:
        raise RuntimeError(
            "OPENROUTER_API_KEY atau OPENROUTER_MODEL belum dikonfigurasi di server."
        )

    account_context = account_context or {}

    account_text = json.dumps(
        account_context,
        ensure_ascii=False,
        default=str
    )

    parts = [{
        "type": "text",
        "text": (
            "Analisis screenshot chart XAUUSD berikut. "
            "Urutkan gambar sesuai label timeframe yang diberikan. "
            "Jika label tidak jelas, jangan berasumsi.\n\n"
            "KONDISI AKUN TERBARU (JSON):\n"
            f"{account_text}\n\n"
            "Gunakan data akun tersebut sebagai konteks penilaian risiko. "
            "Jangan mengubah angka akun dan jangan menganggapnya sebagai data live broker.\n\n"
            "Catatan user: " + (note or "Tidak ada catatan.") +
            "\n\nBerikan JSON sesuai instruksi sistem."
        )
    }]

    for label, mime, raw in images:
        encoded = base64.b64encode(raw).decode("ascii")
        parts.append({
            "type": "text",
            "text": f"Screenshot timeframe: {label}"
        })
        parts.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{mime};base64,{encoded}"
            }
        })

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": parts}
        ],
        "temperature": 0.15,
        "max_tokens": 1100
    }

    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://mixyy-ai.app",
                "X-Title": "MIXYY AI Trading Assistant"
            },
            json=body
        )

        if response.status_code >= 400:
            raise RuntimeError(
                f"OpenRouter HTTP {response.status_code}: {response.text[:500]}"
            )

        payload = response.json()

    text = payload["choices"][0]["message"]["content"]

    if isinstance(text, list):
        text = "".join(
            item.get("text", "")
            for item in text
            if isinstance(item, dict)
        )

    text = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        str(text).strip(),
        flags=re.I
    )

    match = re.search(r"\{.*\}", text, re.S)

    if not match:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")

    return json.loads(match.group(0))

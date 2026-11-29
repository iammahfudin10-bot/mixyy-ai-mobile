import os
import base64
import json
import re
import httpx

# Bisa diubah lewat environment variables di hosting (Render)
MIN_RR = float(os.getenv("MIN_RR", "2"))
MIN_CONFIDENCE = int(os.getenv("MIN_CONFIDENCE", "70"))
MAX_RISK_PCT = float(os.getenv("MAX_RISK_PCT", "20"))

SYSTEM = """
You are MIXYY, a disciplined XAUUSD analyst using Smart Money Concepts (SMC) for sniper entries.
The user uploads screenshots from MT5 (H4/H1/M15/M5) and provides account statistics.

Read only what is actually visible in the screenshots. Never invent price levels,
timeframe labels, candle data, indicators, or news. If something is not clearly visible, treat it as NOT confirmed.

ACCOUNT CONTEXT
The account figures are manually recorded estimates, not live broker data.
Do not claim to know floating P/L, spread, commission, swap, or live Exness equity.
If balance/equity is zero or negative, choose SKIP.
If recent losses or negative daily P/L are shown, prefer SKIP unless the setup is exceptionally clean.

RISK
risk_pct is chosen by the USER and given in the prompt. Do NOT change it; just echo it back in risk_pct.
The higher the user's risk_pct, the stricter you must be: above 5% only accept STRONG setups with all SMC steps confirmed.

SMC ANALYSIS ORDER (follow strictly)
1) H4: market structure (HH/HL or LH/LL), latest BOS/CHoCH, bias = bullish | bearish | range | unclear.
   Note premium vs discount (BUY only from discount, SELL only from premium).
2) H1: find the POI aligned with H4 bias: Order Block (OB), Fair Value Gap (FVG), or OB+FVG.
   Note nearby liquidity (equal highs/lows, previous swing high/low).
3) M15: require a liquidity sweep of a clear swing/equal high/low followed by CHoCH/MSS in the direction of the H4 bias.
4) M5: sniper entry when price retraces into the POI, ideally inside OTE (Fib 0.62-0.79 of the impulse leg).
   Stop loss goes just beyond the OB or beyond the swept swing. Take profit goes to the next liquidity pool / opposite swing.
   Prefer RR >= 1:2. If the structure gives a higher RR, that is fine.

HARD RULES
- No H4/H1 context plus M15 structure visible -> SKIP.
- liquidity_sweep and choch_m15 must both be true for BUY or SELL; otherwise SKIP.
- Counter-trend to H4 bias -> SKIP.
- For BUY require sl < entry < tp. For SELL require tp < entry < sl.
- If price scale, symbol, timeframe, or levels are unreadable, explain and SKIP rather than guessing.
- Never guarantee profit. No trade is a valid decision.

Return ONLY valid JSON (numbers as plain numbers, no markdown fences) with these keys:
decision: BUY|SELL|SKIP
setup_quality: WEAK|MODERATE|STRONG
risk_pct: number (echo the user's value)
confidence: integer 0-100
entry: number or null
sl: number or null
tp: number or null
rr: number or null
bias_h4: bullish|bearish|range|unclear
poi_type: OB|FVG|OB+FVG|null
poi_low: number or null
poi_high: number or null
liquidity_sweep: true|false
choch_m15: true|false
ote_entry: true|false
tp_target: short string describing the liquidity target
reason: concise Indonesian explanation
confirmations: array of strings (Indonesian)
invalidation: concise string (Indonesian)
caution: concise string (Indonesian)
"""


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _flag(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "ya", "1")
    return bool(v)


def _clean_risk(risk_pct):
    """Validasi risk dari user. Return None kalau tidak diberikan."""
    if risk_pct is None or risk_pct == "":
        return None
    try:
        val = float(risk_pct)
    except (TypeError, ValueError):
        return None
    val = max(0.1, min(MAX_RISK_PCT, val))
    return int(val) if val == int(val) else round(val, 2)


def _skip(result, why):
    result["decision"] = "SKIP"
    result["setup_quality"] = "WEAK"
    result["entry"] = None
    result["sl"] = None
    result["tp"] = None
    result["rr"] = None
    old = str(result.get("caution") or "").strip()
    result["caution"] = why + (f" | {old}" if old else "")
    return result


def _enforce(raw, risk_pct):
    """Cek ulang output AI di server. AI vision bisa salah, jadi level dan syarat SMC divalidasi lagi."""
    r = dict(raw)

    d = str(r.get("decision", "SKIP")).upper().strip()
    r["decision"] = d if d in ("BUY", "SELL", "SKIP") else "SKIP"

    for k in ("entry", "sl", "tp", "rr", "poi_low", "poi_high"):
        r[k] = _num(r.get(k))

    try:
        conf = int(float(r.get("confidence", 0)))
    except (TypeError, ValueError):
        conf = 0
    r["confidence"] = max(0, min(100, conf))

    r["liquidity_sweep"] = _flag(r.get("liquidity_sweep"))
    r["choch_m15"] = _flag(r.get("choch_m15"))
    r["ote_entry"] = _flag(r.get("ote_entry"))

    if not isinstance(r.get("confirmations"), list):
        r["confirmations"] = []

    # Risk selalu mengikuti pilihan user, bukan pilihan AI
    if risk_pct is not None:
        r["risk_pct"] = risk_pct

    if r["decision"] == "SKIP":
        return r

    entry, sl, tp = r["entry"], r["sl"], r["tp"]
    if entry is None or sl is None or tp is None:
        return _skip(r, "Level entry/SL/TP tidak lengkap.")

    if r["decision"] == "BUY" and not (sl < entry < tp):
        return _skip(r, "Level BUY tidak valid (harus SL < entry < TP).")
    if r["decision"] == "SELL" and not (tp < entry < sl):
        return _skip(r, "Level SELL tidak valid (harus TP < entry < SL).")

    sl_dist = abs(entry - sl)
    if sl_dist <= 0:
        return _skip(r, "Jarak SL nol.")

    rr = abs(tp - entry) / sl_dist
    r["rr"] = round(rr, 2)
    if rr < MIN_RR:
        return _skip(r, f"RR {rr:.2f} di bawah minimum {MIN_RR:g}.")

    if not (r["liquidity_sweep"] and r["choch_m15"]):
        return _skip(r, "Liquidity sweep dan CHoCH M15 belum terkonfirmasi.")

    if r["confidence"] < MIN_CONFIDENCE:
        return _skip(r, f"Confidence {r['confidence']} di bawah minimum {MIN_CONFIDENCE}.")

    return r


async def analyze_images(images, note="", account_context=None, risk_pct=None):
    key = os.getenv("OPENROUTER_API_KEY")
    model = os.getenv("OPENROUTER_MODEL")
    if not key or not model:
        raise RuntimeError(
            "OPENROUTER_API_KEY atau OPENROUTER_MODEL belum dikonfigurasi di server."
        )

    risk = _clean_risk(risk_pct)
    account_context = account_context or {}
    account_text = json.dumps(account_context, ensure_ascii=False, default=str)

    risk_line = (
        f"RISK PER TRADE PILIHAN USER: {risk}% (tetapkan nilai ini di risk_pct, jangan diubah).\n\n"
        if risk is not None
        else "Risk per trade belum dipilih user; isi risk_pct dengan null.\n\n"
    )

    parts = [{
        "type": "text",
        "text": (
            "Analisis screenshot chart XAUUSD berikut dengan metode SMC. "
            "Urutkan gambar sesuai label timeframe yang diberikan. "
            "Jika label tidak jelas, jangan berasumsi.\n\n"
            + risk_line +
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
        parts.append({"type": "text", "text": f"Screenshot timeframe: {label}"})
        parts.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{encoded}"}
        })

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": parts}
        ],
        "temperature": 0.1,
        "max_tokens": 1500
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
            item.get("text", "") for item in text if isinstance(item, dict)
        )

    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip(), flags=re.I)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")

    return _enforce(data, risk)

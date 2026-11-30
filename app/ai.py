import os
import base64
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

MIN_RR = float(os.getenv("MIN_RR", "1.5"))  # hanya peringatan, tidak memblokir signal

SYSTEM = """
You are MIXYY, a XAUUSD analyst. The user uploads a MetaTrader 5 screenshot of one timeframe
and chooses a trading style (scalping or swing). You produce a liquidity-based market scan.

Read ONLY what is visible: symbol, timeframe, price scale, last candle OHLC, swing highs/lows.
Never invent levels. If the symbol/timeframe/price scale is unreadable, set readable=false.

METHOD
1) Market structure on the screenshot: HH/HL = bullish, LH/LL = bearish, otherwise range.
   strength = strong | moderate | weak (how clean and impulsive the trend is).
2) Range = last significant swing high to swing low. Price in the upper half = "premium",
   lower half = "discount", around the middle = "equilibrium".
3) Liquidity = clusters of stop losses: equal highs/lows and obvious swing highs/lows.
   liq_above = nearest meaningful liquidity pool ABOVE price. liq_below = nearest pool BELOW price.
   lq_level = the key reference liquidity/structure level closest to the current price
   (e.g. last swept swing or last broken structure level).
4) area_low/area_high = the "interesting area" where a reaction is expected in the direction of the bias:
   bearish -> supply / bearish OB / FVG in premium (usually above or around price);
   bullish -> demand / bullish OB / FVG in discount (usually below or around price).
   setup = OB | FVG | OB+FVG | SUPPLY | DEMAND | null.
5) invalidation = price level beyond the area where the bias is cancelled
   (bearish: above the area; bullish: below the area). This is the stop loss reference.
6) tp1 = the opposite liquidity pool in the direction of the trade
   (SELL -> liq_below, BUY -> liq_above). tp2 = the next pool beyond tp1 if visible, else null.
7) confirmation = true only if the last candles already show a reaction at the area
   (rejection wick, engulfing, CHoCH). Otherwise false.

STYLE
- swing: use bigger structure, wide area, SL beyond structural invalidation, TP to major liquidity.
- scalping: use nearest local structure, tight area, nearest liquidity as TP.

Always give a bias and a plan when the chart is readable. Do not refuse just because confirmation is missing;
set confirmation=false instead. Never guarantee profit.

Return ONLY valid JSON, numbers as plain numbers, no markdown fences:
readable: true|false
unreadable_reason: string or null (Indonesian)
timeframe: string
bias: bullish|bearish|range
strength: strong|moderate|weak
decision: BUY|SELL|SKIP
price: number
zone: premium|discount|equilibrium
lq_level: number or null
liq_above: number or null
liq_below: number or null
area_low: number or null
area_high: number or null
setup: OB|FVG|OB+FVG|SUPPLY|DEMAND|null
entry: number or null
invalidation: number or null
sl: number or null
tp1: number or null
tp2: number or null
confirmation: true|false
confidence: integer 0-100
reason: short Indonesian explanation (2-3 sentences)
confirmations: array of short Indonesian strings
caution: short Indonesian string
"""


def _num(v):
    try:
        if v is None or v == "":
            return None
        f = float(v)
        return f if f == f and abs(f) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _flag(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "ya", "1")
    return bool(v)


def _p(v):
    return f"{v:.2f}"


def session_info(tz_name=None):
    tz = ZoneInfo(tz_name or os.getenv("TIMEZONE", "Asia/Jakarta"))
    now = datetime.now(tz)
    h = now.hour
    if 4 <= h < 11:
        s = "pagi"
    elif 11 <= h < 15:
        s = "siang"
    elif 15 <= h < 18:
        s = "sore"
    else:
        s = "malam"
    return {"session": s, "date": now.strftime("%d-%m-%Y"), "time": now.strftime("%H:%M")}


def _skip(r, why):
    r["decision"] = "SKIP"
    r["entry"] = r["sl"] = r["tp"] = r["rr"] = None
    r["risk_guard_reason"] = why
    r["message"] = ""
    return r


def build_message(r, info, tf, style):
    bias = r["bias"]
    emoji = {"bullish": "📈", "bearish": "📉"}.get(bias, "↔️")
    strength = {"strong": "yang kuat", "moderate": "yang cukup kuat", "weak": "yang masih lemah"}[r["strength"]]
    bias_txt = bias.upper()
    zone = r["zone"]
    zone_exp = {
        "premium": "artinya harga berada di bagian atas range terakhir",
        "discount": "artinya harga berada di bagian bawah range terakhir",
        "equilibrium": "artinya harga berada di tengah range terakhir",
    }[zone]

    head = (
        f"Halo sobat trader! Scan XAUUSD sesi {info['session']} {info['date']} "
        f"hasilnya {bias_txt} dengan tren {strength} {emoji}\n"
        f"({style.capitalize()} · {tf})\n"
    )

    pos = f"Harga sekarang {_p(r['price'])} ada di zona {zone.upper()}, {zone_exp}."
    if r.get("lq_level") is not None:
        rel = "di atas" if r["price"] >= r["lq_level"] else "di bawah"
        pos += f" Posisinya juga masih {rel} LQ {_p(r['lq_level'])}."

    gloss = (
        "Istilah gampangnya\n"
        "• Liquidity = kumpulan stop loss yang sering jadi incaran pergerakan harga.\n"
        "• Zona premium = bagian atas range, harga dianggap relatif mahal.\n"
        "• Zona discount = bagian bawah range, harga dianggap relatif murah."
    )

    watch = ["Yang perlu dipantau"]
    la, lb = r.get("liq_above"), r.get("liq_below")
    if la is not None and lb is not None:
        watch.append(f"• Liquidity atas {_p(la)} dan bawah {_p(lb)}")
    elif la is not None:
        watch.append(f"• Liquidity atas {_p(la)}")
    elif lb is not None:
        watch.append(f"• Liquidity bawah {_p(lb)}")
    watch.append(f"• Area menarik {_p(r['area_low'])} - {_p(r['area_high'])}")
    watch.append(f"• Kalau harga tembus {_p(r['invalidation'])}, bacaan {bias} ini batal")

    d = r["decision"]
    plan = [
        f"Rencana {d}",
        f"• Entry {_p(r['entry'])} | SL {_p(r['sl'])} | TP {_p(r['tp'])}"
        + (f" | TP2 {_p(r['tp2'])}" if r.get("tp2") is not None else ""),
        f"• RR 1:{r['rr']}",
        f"• Status: {r['entry_status']}",
    ]

    return "\n".join([head, pos, "", gloss, "", *watch, "", *plan,
                      "", "Analisis AI bukan jaminan profit dan bukan perintah entry."])


def _enforce(raw, style, tf, info):
    r = dict(raw)
    r["style"] = style
    r["timeframe"] = tf or str(r.get("timeframe") or "")
    r["session"] = info["session"]
    r["scan_date"] = info["date"]
    r["warnings"] = []

    for k in ("price", "lq_level", "liq_above", "liq_below", "area_low", "area_high",
              "entry", "invalidation", "sl", "tp1", "tp2"):
        r[k] = _num(r.get(k))

    try:
        r["confidence"] = max(0, min(100, int(float(r.get("confidence", 0)))))
    except (TypeError, ValueError):
        r["confidence"] = 0
    r["confirmation"] = _flag(r.get("confirmation"))
    if not isinstance(r.get("confirmations"), list):
        r["confirmations"] = []

    bias = str(r.get("bias", "range")).lower().strip()
    r["bias"] = bias if bias in ("bullish", "bearish", "range") else "range"
    st = str(r.get("strength", "moderate")).lower().strip()
    r["strength"] = st if st in ("strong", "moderate", "weak") else "moderate"
    zone = str(r.get("zone", "equilibrium")).lower().strip()
    r["zone"] = zone if zone in ("premium", "discount", "equilibrium") else "equilibrium"

    if not _flag(r.get("readable", True)) or r["price"] is None:
        return _skip(r, str(r.get("unreadable_reason") or
                            "Chart tidak terbaca jelas. Pastikan simbol, timeframe, harga, dan OHLC terlihat."))

    # Arah ditentukan dari bias; kalau range, pakai zona.
    if r["bias"] == "bullish":
        side = "BUY"
    elif r["bias"] == "bearish":
        side = "SELL"
    elif r["zone"] == "premium":
        side = "SELL"
    elif r["zone"] == "discount":
        side = "BUY"
    else:
        return _skip(r, "Harga di tengah range (equilibrium), belum ada sisi yang menarik. Tunggu ke premium/discount.")
    r["decision"] = side

    if side == "BUY" and r["zone"] == "premium":
        r["warnings"].append("BUY di zona premium: harga relatif mahal, risiko lebih tinggi.")
    if side == "SELL" and r["zone"] == "discount":
        r["warnings"].append("SELL di zona discount: harga relatif murah, risiko lebih tinggi.")

    lo, hi = r["area_low"], r["area_high"]
    if lo is None or hi is None:
        return _skip(r, "Area menarik tidak teridentifikasi dari screenshot.")
    if lo > hi:
        lo, hi = hi, lo
    r["area_low"], r["area_high"] = lo, hi

    entry = r["entry"] if r["entry"] is not None and lo <= r["entry"] <= hi else (lo + hi) / 2
    sl = r["invalidation"] if r["invalidation"] is not None else r["sl"]
    tp = r["tp1"] if r["tp1"] is not None else None
    if tp is None:
        tp = r["liq_below"] if side == "SELL" else r["liq_above"]

    if sl is None or tp is None:
        return _skip(r, "Level invalidation atau target liquidity tidak terbaca.")

    if side == "BUY" and not (sl < entry < tp):
        return _skip(r, "Level BUY tidak logis (harus SL < entry < TP). Coba screenshot yang lebih jelas.")
    if side == "SELL" and not (tp < entry < sl):
        return _skip(r, "Level SELL tidak logis (harus TP < entry < SL). Coba screenshot yang lebih jelas.")

    r["entry"], r["sl"], r["tp"] = round(entry, 2), round(sl, 2), round(tp, 2)
    r["invalidation"] = r["sl"]
    r["rr"] = round(abs(tp - entry) / abs(entry - sl), 2)
    if r["rr"] < MIN_RR:
        r["warnings"].append(f"RR 1:{r['rr']} di bawah target {MIN_RR:g}. Pertimbangkan entry di sisi area yang lebih baik.")

    price = r["price"]
    if lo <= price <= hi:
        r["entry_status"] = "Harga sudah di area, cari konfirmasi" if not r["confirmation"] else "Harga di area + ada konfirmasi"
    elif (side == "SELL" and price < lo) or (side == "BUY" and price > hi):
        r["entry_status"] = "Pending: tunggu harga retrace ke area"
    else:
        r["entry_status"] = "Harga sudah melewati area, tunggu retrace/konfirmasi baru"
    if not r["confirmation"]:
        r["warnings"].append("Belum ada konfirmasi (rejection/CHoCH) di area. Menunggu tetap pilihan.")

    r["message"] = build_message(r, info, r["timeframe"], style)
    return r


async def analyze_images(images, note="", style="swing", tf=""):
    key = os.getenv("OPENROUTER_API_KEY")
    model = os.getenv("OPENROUTER_MODEL")
    if not key or not model:
        raise RuntimeError("OPENROUTER_API_KEY atau OPENROUTER_MODEL belum dikonfigurasi di server.")

    info = session_info()
    parts = [{
        "type": "text",
        "text": (
            f"Scan screenshot XAUUSD berikut.\n"
            f"Timeframe pilihan user: {tf or 'lihat di chart'}\n"
            f"Gaya trading: {style}\n"
            f"Tanggal/sesi: {info['date']} sesi {info['session']}\n\n"
            "Catatan user: " + (note or "Tidak ada.") +
            "\n\nBerikan JSON sesuai instruksi sistem."
        )
    }]

    for label, mime, raw in images:
        parts.append({"type": "text", "text": f"Screenshot timeframe: {label}"})
        parts.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"}
        })

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": parts}
        ],
        "temperature": 0.1,
        "max_tokens": 1800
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
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:500]}")

    text = response.json()["choices"][0]["message"]["content"]
    if isinstance(text, list):
        text = "".join(i.get("text", "") for i in text if isinstance(i, dict))

    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip(), flags=re.I)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")

    return _enforce(data, style, tf, info)

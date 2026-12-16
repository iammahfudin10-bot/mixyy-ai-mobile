import os
import base64
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

DEFAULT_MODEL = "anthropic/claude-haiku-5.5"   # override lewat env OPENROUTER_MODEL
MIN_RR = float(os.getenv("MIN_RR", "1.5"))   # hanya peringatan, tidak memblokir signal
PIP = float(os.getenv("PIP_SIZE", "0.1"))    # 1 pip XAUUSD = 0.1 harga

SYSTEM = """
You are MIXYY, a XAUUSD analyst. The user uploads a MetaTrader 5 screenshot of ONE timeframe
and chooses a trading style (scalping or swing). You produce a liquidity-based market scan.

Read ONLY what is visible: symbol, timeframe, price scale, the OHLC header of the last CLOSED candle,
swing highs/lows. Never invent levels. If symbol/timeframe/price scale is unreadable, set readable=false.

METHOD
1) OHLC: copy open/high/low/close from the chart header (last closed candle). price = close of that candle
   (or the current price label if clearly visible).
2) Structure: HH/HL = bullish, LH/LL = bearish, otherwise range.
   strength = strong | moderate | weak (how clean and impulsive the move is).
3) Range: range_high = last significant swing high, range_low = last significant swing low.
   lq_level = the midpoint (equilibrium) of that range.
4) Liquidity = clusters of stop losses (equal highs/lows, obvious swing highs/lows).
   liq_above = nearest meaningful pool ABOVE price, liq_below = nearest pool BELOW price.
   liquidity_sweep = true if a recent candle swept one of those pools and rejected (wick/engulfing).
5) resistances = up to 4 key levels ABOVE price (ascending). supports = up to 4 key levels BELOW price (descending).
6) area_low/area_high = the "interesting area" (entry zone) where a reaction is expected in direction of the bias:
   bearish -> supply / bearish OB / FVG ABOVE or around price (premium side);
   bullish -> demand / bullish OB / FVG BELOW or around price (discount side).
   It is fine (and common) for the zone to be away from current price: that becomes a pending entry.
   setup = OB | FVG | OB+FVG | SUPPLY | DEMAND | null.
7) sl = invalidation level just beyond the area (bearish: above area_high, bullish: below area_low).
8) tp1/tp2/tp3 = successive liquidity/support/resistance targets in the trade direction, nearest first.
9) candle_pattern = last candle pattern in short Indonesian (e.g. "Bearish Engulfing dengan volume tinggi") or null.
10) confirmation = true only if the last candles already react at the area (rejection, engulfing, CHoCH).

STYLE
- swing: bigger structure, wide area, SL beyond structural invalidation, TP to major liquidity.
- scalping: nearest local structure, tight area, nearest liquidity as TP.

Always give a bias and a plan when the chart is readable. Do not refuse because confirmation is missing;
set confirmation=false instead. Never guarantee profit.

Return ONLY valid JSON, numbers as plain numbers, no markdown fences:
readable: true|false
unreadable_reason: string or null (Indonesian)
timeframe: string
open: number or null
high: number or null
low: number or null
close: number or null
price: number
bias: bullish|bearish|range
strength: strong|moderate|weak
decision: BUY|SELL|SKIP
range_high: number or null
range_low: number or null
lq_level: number or null
zone: premium|discount|equilibrium
liq_above: number or null
liq_below: number or null
liquidity_sweep: true|false
candle_pattern: string or null
resistances: array of numbers
supports: array of numbers
area_low: number or null
area_high: number or null
setup: OB|FVG|OB+FVG|SUPPLY|DEMAND|null
sl: number or null
tp1: number or null
tp2: number or null
tp3: number or null
confirmation: true|false
confidence: integer 0-100
bias_explanation: Indonesian, 2-3 sentences (structure, sweep, candle, where price is heading)
reason: short Indonesian summary
warnings: array of short Indonesian strings
analyst_note: Indonesian, 2-3 sentences (what to wait for, risk of the setup)
"""


def _num(v):
    try:
        if v is None or v == "":
            return None
        f = float(v)
        return f if f == f and abs(f) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _numlist(v, n=6):
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        f = _num(x)
        if f is not None and f not in out:
            out.append(f)
    return out[:n]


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
    r["tps"] = []
    r["risk_guard_reason"] = why
    r["message"] = ""
    r.setdefault("warnings", [])
    return r


def build_message(r, info):
    bias = r["bias"]
    emoji = {"bullish": "📈", "bearish": "📉"}.get(bias, "↔️")
    strength = {"strong": "yang kuat", "moderate": "yang cukup kuat", "weak": "yang masih lemah"}[r["strength"]]
    if bias == "range":
        head_res = f"hasilnya SIDEWAYS (range) {emoji}"
    else:
        head_res = f"hasilnya {bias.upper()} dengan tren {strength} {emoji}"

    zone = r["zone"]
    zone_exp = {
        "premium": "artinya harga berada di bagian atas range terakhir",
        "discount": "artinya harga berada di bagian bawah range terakhir",
        "equilibrium": "artinya harga berada di tengah range terakhir",
    }[zone]

    lines = [
        f"Halo sobat trader! Scan XAUUSD sesi {info['session']} {info['date']} {head_res}",
        f"({r['style'].capitalize()} · {r['timeframe']})",
        "",
    ]

    o = r.get("ohlc") or {}
    if all(o.get(k) is not None for k in ("open", "high", "low", "close")):
        lines.append(f"OHLC candle close: O {_p(o['open'])} | H {_p(o['high'])} | L {_p(o['low'])} | C {_p(o['close'])}")

    pos = f"Harga sekarang {_p(r['price'])} ada di zona {zone.upper()}, {zone_exp}."
    if r.get("lq_level") is not None:
        rel = "di atas" if r["price"] >= r["lq_level"] else "di bawah"
        pos += f" Posisinya juga masih {rel} LQ {_p(r['lq_level'])} (jarak {abs(r['lq_distance']):.2f})."
    lines += [pos, ""]

    lines += [
        "Istilah gampangnya",
        "• Liquidity = kumpulan stop loss yang sering jadi incaran pergerakan harga.",
        "• LQ (Liquidity Quartile) = harga tengah/equilibrium dari range terakhir.",
        "• Zona premium = bagian atas range, harga dianggap relatif mahal.",
        "• Zona discount = bagian bawah range, harga dianggap relatif murah.",
        "",
        "Yang perlu dipantau",
    ]
    la, lb = r.get("liq_above"), r.get("liq_below")
    if la is not None and lb is not None:
        lines.append(f"• Liquidity atas {_p(la)} dan bawah {_p(lb)}")
    elif la is not None:
        lines.append(f"• Liquidity atas {_p(la)}")
    elif lb is not None:
        lines.append(f"• Liquidity bawah {_p(lb)}")
    lines.append(f"• Area menarik {_p(r['area_low'])} - {_p(r['area_high'])}")
    lines.append(f"• Kalau harga tembus {_p(r['sl'])}, bacaan {bias} ini batal")
    lines.append("")

    lines.append(f"Rencana {r['decision']} (validitas {r['validity']})")
    lines.append(f"• Entry zone {_p(r['area_low'])} - {_p(r['area_high'])}")
    lines.append(f"• SL {_p(r['sl'])} ({r['sl_pips']:.1f} pips)")
    for t in r["tps"]:
        lines.append(f"• {t['label']} {_p(t['price'])} (+{t['pips']:.1f} pips · 1:{t['rr']})")
    lines.append(f"• RR 1:{r['rr']} (ke TP2)")
    lines.append(f"• Status: {r['entry_status']}")
    lines += ["", "Analisis AI bukan jaminan profit dan bukan perintah entry."]
    return "\n".join(lines)


def _enforce(raw, style, tf, info):
    r = dict(raw)
    r["style"] = style
    r["timeframe"] = tf or str(r.get("timeframe") or "")
    r["session"] = info["session"]
    r["scan_date"] = info["date"]

    warnings = [str(w) for w in (r.get("warnings") or []) if isinstance(w, str) and w.strip()]
    r["warnings"] = warnings

    for k in ("price", "open", "high", "low", "close", "range_high", "range_low", "lq_level",
              "liq_above", "liq_below", "area_low", "area_high", "sl", "tp1", "tp2", "tp3"):
        r[k] = _num(r.get(k))
    r["resistances"] = sorted(_numlist(r.get("resistances")))
    r["supports"] = sorted(_numlist(r.get("supports")), reverse=True)

    try:
        r["confidence"] = max(0, min(100, int(float(r.get("confidence", 0)))))
    except (TypeError, ValueError):
        r["confidence"] = 0
    r["confirmation"] = _flag(r.get("confirmation"))
    r["liquidity_sweep"] = _flag(r.get("liquidity_sweep"))
    r["candle_pattern"] = str(r["candle_pattern"]).strip() if r.get("candle_pattern") else None
    r["bias_explanation"] = str(r.get("bias_explanation") or r.get("reason") or "")
    r["analyst_note"] = str(r.get("analyst_note") or "")

    bias = str(r.get("bias", "range")).lower().strip()
    r["bias"] = bias if bias in ("bullish", "bearish", "range") else "range"
    st = str(r.get("strength", "moderate")).lower().strip()
    r["strength"] = st if st in ("strong", "moderate", "weak") else "moderate"

    r["ohlc"] = {k: r[k] for k in ("open", "high", "low", "close")}

    price = r["price"] if r["price"] is not None else r["close"]
    if not _flag(r.get("readable", True)) or price is None:
        r["price"] = price
        return _skip(r, str(r.get("unreadable_reason") or
                            "Chart tidak terbaca jelas. Pastikan simbol, timeframe, harga, dan OHLC terlihat."))
    r["price"] = price

    auto = False  # true kalau ada level yang dibuat otomatis (validitas dibatasi LEMAH)

    # ---- LQ + zona (dihitung server dari range, bukan percaya mentah ke AI) ----
    rh, rl = r["range_high"], r["range_low"]
    if rh is not None and rl is not None and rh > rl:
        lq = (rh + rl) / 2
        band = (rh - rl) * 0.05
    elif r["lq_level"] is not None:
        lq = r["lq_level"]
        band = price * 0.0005
    else:
        lq, band = None, 0

    if lq is not None:
        zone = "premium" if price > lq + band else "discount" if price < lq - band else "equilibrium"
        r["lq_level"] = round(lq, 2)
        r["lq_distance"] = round(price - lq, 2)
    else:
        zone = str(r.get("zone", "equilibrium")).lower().strip()
        zone = zone if zone in ("premium", "discount", "equilibrium") else "equilibrium"
        r["lq_distance"] = None
    r["zone"] = zone

    # ---- Arah: bias dulu, kalau range pakai candle terakhir lalu zona ----
    if r["bias"] == "bullish":
        side = "BUY"
    elif r["bias"] == "bearish":
        side = "SELL"
    elif r["open"] is not None and r["close"] is not None and r["open"] != r["close"]:
        side = "BUY" if r["close"] > r["open"] else "SELL"
        warnings.append("Market range: arah diambil dari candle close terakhir, validitas rendah.")
        auto = True
    elif zone == "premium":
        side = "SELL"
        auto = True
    elif zone == "discount":
        side = "BUY"
        auto = True
    else:
        side = "BUY" if (r["lq_level"] is not None and price < r["lq_level"]) else "SELL"
        warnings.append("Arah ditebak dari posisi terhadap LQ, validitas rendah.")
        auto = True
    r["decision"] = side

    if side == "BUY" and zone == "premium":
        warnings.append("BUY di zona premium: harga relatif mahal, risiko lebih tinggi.")
    if side == "SELL" and zone == "discount":
        warnings.append("SELL di zona discount: harga relatif murah, tunggu retracement ke area sebelum entry.")

    # ---- Entry zone ----
    lo, hi = r["area_low"], r["area_high"]
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    if lo is None or hi is None:
        pool = r["resistances"] if side == "SELL" else r["supports"]
        anchors = [x for x in pool if (x > price if side == "SELL" else x < price)]
        if side == "SELL":
            anchor = min(anchors) if anchors else (r["liq_above"] or price)
        else:
            anchor = max(anchors) if anchors else (r["liq_below"] or price)
        half = max(price * 0.0004, 0.5)
        lo, hi = anchor - half, anchor + half
        warnings.append("Area entry dibuat otomatis dari level terdekat karena AI tidak menemukan zona jelas.")
        auto = True
    r["area_low"], r["area_high"] = round(lo, 2), round(hi, 2)
    entry = (lo + hi) / 2

    # ---- SL ----
    buf = max((hi - lo) * 0.5, price * 0.0008)
    sl = r["sl"]
    if side == "SELL" and (sl is None or sl <= entry):
        sl = hi + buf
        warnings.append("SL dihitung otomatis di atas area entry.")
        auto = True
    if side == "BUY" and (sl is None or sl >= entry):
        sl = lo - buf
        warnings.append("SL dihitung otomatis di bawah area entry.")
        auto = True
    risk = abs(entry - sl)

    # ---- TP1..TP3: terdekat dulu ----
    gap = max(price * 0.0002, PIP * 3)
    pool = [r["tp1"], r["tp2"], r["tp3"]]
    pool += r["supports"] if side == "SELL" else r["resistances"]
    pool.append(r["liq_below"] if side == "SELL" else r["liq_above"])
    cand = [c for c in pool if c is not None and ((c < entry - gap) if side == "SELL" else (c > entry + gap))]
    cand.sort(key=lambda c: abs(c - entry))
    tps = []
    for c in cand:
        if all(abs(c - t) > gap for t in tps):
            tps.append(c)
        if len(tps) == 3:
            break
    if len(tps) < 3:
        k = 1.0
        while len(tps) < 3 and k <= 12:
            c = entry - k * risk if side == "SELL" else entry + k * risk
            if all(abs(c - t) > gap for t in tps):
                tps.append(c)
            k += 1.0
        warnings.append("Sebagian TP dibuat otomatis dari kelipatan jarak SL (level liquidity tidak cukup terbaca).")
        auto = True
        tps.sort(key=lambda c: abs(c - entry))

    labels = ["TP1 - Terdekat", "TP2 - Menengah", "TP3 - Terjauh"]
    r["tps"] = [
        {
            "label": labels[i],
            "price": round(t, 2),
            "pips": round(abs(t - entry) / PIP, 1),
            "rr": round(abs(t - entry) / risk, 2) if risk > 0 else 0,
        }
        for i, t in enumerate(tps)
    ]
    r["tp1"], r["tp2"], r["tp3"] = (round(t, 2) for t in tps)

    r["entry"] = round(entry, 2)
    r["sl"] = round(sl, 2)
    r["tp"] = r["tp2"]                      # TP utama untuk jurnal + RR
    r["sl_pips"] = round(risk / PIP, 1)
    r["rr"] = round(abs(r["tp"] - entry) / risk, 2) if risk > 0 else 0
    if r["rr"] < MIN_RR:
        warnings.append(f"RR 1:{r['rr']} ke TP2 di bawah target {MIN_RR:g}. Pertimbangkan entry di sisi area yang lebih baik.")

    # ---- Status entry ----
    if lo <= price <= hi:
        r["entry_status"] = "Harga sudah di area, cari konfirmasi" if not r["confirmation"] else "Harga di area + ada konfirmasi"
    elif (side == "SELL" and price < lo) or (side == "BUY" and price > hi):
        r["entry_status"] = "Pending: tunggu harga retrace ke area"
    else:
        r["entry_status"] = "Harga sudah melewati area, tunggu retrace/konfirmasi baru"
    if not r["confirmation"]:
        warnings.append("Belum ada konfirmasi (rejection/CHoCH) di area. Menunggu tetap pilihan.")

    # ---- Validitas (info saja, tidak memblokir) ----
    pts = {"strong": 2, "moderate": 1, "weak": 0}[r["strength"]]
    pts += int(r["liquidity_sweep"]) + int(r["confirmation"]) + int(r["confidence"] >= 70)
    r["validity"] = "KUAT" if pts >= 4 else "SEDANG" if pts >= 2 else "LEMAH"
    if auto:
        r["validity"] = "LEMAH"

    r["message"] = build_message(r, info)
    return r


async def analyze_images(images, note="", style="swing", tf=""):
    key = os.getenv("OPENROUTER_API_KEY")
    model = os.getenv("OPENROUTER_MODEL") or DEFAULT_MODEL
    if not key or not model:
        raise RuntimeError("OPENROUTER_API_KEY atau OPENROUTER_MODEL belum dikonfigurasi di server.")

    info = session_info()
    parts = [{
        "type": "text",
        "text": (
            "Scan screenshot XAUUSD berikut.\n"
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
        "max_tokens": 3500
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

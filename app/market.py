"""Data market XAUUSD: candle + harga terakhir.

Urutan provider:
  1. Twelve Data  (kalau TWELVEDATA_API_KEY diisi)  -> XAU/USD spot
  2. Yahoo Finance (tanpa key)                       -> XAUUSD=X (kadang telat/bolong)
Harga terakhir punya fallback ke gold-api.com.

Semua hasil di-cache singkat supaya banyak perusahaan tidak menghabiskan kuota API.
Candle = dict {t: epoch detik waktu OPEN (UTC), o, h, l, c}, urut lama -> baru.
"""
import os
import time
import asyncio
from datetime import datetime, timezone

import httpx

TD_KEY = lambda: os.getenv("TWELVEDATA_API_KEY", "").strip()
TD_SYMBOL = lambda: os.getenv("TWELVEDATA_SYMBOL", "XAU/USD")
YAHOO_SYMBOL = lambda: os.getenv("YAHOO_SYMBOL", "XAUUSD=X,GC=F")

TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}
TD_INTERVAL = {"M1": "1min", "M5": "5min", "M15": "15min", "H1": "1h", "H4": "4h"}
# Yahoo tidak punya 4h -> dibangun dari 1h
YAHOO_INTERVAL = {"M1": ("1m", "5d"), "M5": ("5m", "5d"), "M15": ("15m", "1mo"),
                  "H1": ("60m", "3mo"), "H4": ("60m", "3mo")}
CACHE_TTL = {"M1": 25, "M5": 55, "M15": 110, "H1": 300, "H4": 600}

_cache: dict = {}
_locks: dict = {}


class MarketError(RuntimeError):
    pass


def provider_name():
    return "twelvedata" if TD_KEY() else "yahoo"


def is_weekend_closed(now=None):
    """XAUUSD tutup sekitar Jumat 22:00 UTC sampai Minggu 22:00 UTC."""
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour  # Mon=0 ... Sun=6
    if wd == 5:
        return True
    if wd == 4 and h >= 22:
        return True
    if wd == 6 and h < 22:
        return True
    return False


def _resample(candles, seconds):
    out, cur = [], None
    for c in candles:
        bucket = c["t"] - (c["t"] % seconds)
        if cur is None or cur["t"] != bucket:
            if cur:
                out.append(cur)
            cur = {"t": bucket, "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"]}
        else:
            cur["h"] = max(cur["h"], c["h"])
            cur["l"] = min(cur["l"], c["l"])
            cur["c"] = c["c"]
    if cur:
        out.append(cur)
    return out


async def _twelvedata(tf, count):
    params = {
        "symbol": TD_SYMBOL(), "interval": TD_INTERVAL[tf], "outputsize": min(count, 5000),
        "timezone": "UTC", "order": "ASC", "apikey": TD_KEY(),
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get("https://api.twelvedata.com/time_series", params=params)
    data = r.json()
    if r.status_code >= 400 or data.get("status") == "error" or "values" not in data:
        raise MarketError(f"Twelve Data: {data.get('message', r.text[:200])}")
    out = []
    for v in data["values"]:
        dt = datetime.strptime(v["datetime"][:19].replace("T", " "), "%Y-%m-%d %H:%M:%S" if len(v["datetime"]) > 10 else "%Y-%m-%d")
        out.append({"t": int(dt.replace(tzinfo=timezone.utc).timestamp()),
                    "o": float(v["open"]), "h": float(v["high"]),
                    "l": float(v["low"]), "c": float(v["close"])})
    out.sort(key=lambda c: c["t"])
    return out


async def _yahoo(tf, count):
    """Coba beberapa simbol/host. XAUUSD=X sering 404; GC=F (futures emas) hampir selalu ada,
    tapi harganya beda beberapa dolar dari spot, jadi hanya cadangan."""
    interval, rng = YAHOO_INTERVAL[tf]
    symbols = [x.strip() for x in YAHOO_SYMBOL().split(",") if x.strip()]
    last = "tidak ada respons"
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}) as client:
        for sym in symbols:
            for host in ("query1", "query2"):
                try:
                    r = await client.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{sym}",
                                         params={"interval": interval, "range": rng})
                    res = r.json()["chart"]["result"][0]
                    ts, q = res["timestamp"], res["indicators"]["quote"][0]
                except Exception:
                    last = f"{sym} HTTP {getattr(r, 'status_code', '?') if 'r' in dir() else '?'}"
                    continue
                out = []
                for i, t in enumerate(ts):
                    o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                    if None in (o, h, l, c):
                        continue
                    out.append({"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c)})
                if len(out) < 20:
                    last = f"{sym} datanya terlalu sedikit"
                    continue
                if tf == "H4":
                    out = _resample(out, 14400)
                return out
    raise MarketError(f"Yahoo Finance tidak memberi data XAUUSD ({last}). Isi TWELVEDATA_API_KEY di Render supaya data stabil.")


async def get_candles(tf, count=300, force=False):
    """Candle terbaru (candle terakhir bisa masih berjalan)."""
    tf = tf.upper()
    if tf not in TF_SECONDS:
        raise MarketError(f"Timeframe tidak didukung: {tf}")
    key = (provider_name(), tf)
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _cache.get(key)
        if hit and not force and time.time() - hit[0] < CACHE_TTL[tf] and hit[2] >= count:
            return hit[1][-count:]
        try:
            data = await (_twelvedata(tf, count) if TD_KEY() else _yahoo(tf, count))
        except MarketError:
            if hit and time.time() - hit[0] < 1800:  # pakai data lama max 30 menit kalau provider error
                return hit[1][-count:]
            raise
        except httpx.HTTPError as e:
            if hit and time.time() - hit[0] < 1800:
                return hit[1][-count:]
            raise MarketError(f"Koneksi ke penyedia data gagal: {e}")
        _cache[key] = (time.time(), data, count)
        return data[-count:]


def closed_only(candles, tf, now=None):
    """Buang candle terakhir kalau belum selesai."""
    now = now or time.time()
    if candles and candles[-1]["t"] + TF_SECONDS[tf] > now:
        return candles[:-1]
    return candles


async def get_price():
    """Harga terakhir: close candle M1 terbaru, fallback gold-api."""
    try:
        c = await get_candles("M1", 30)
        if c:
            return {"price": c[-1]["c"], "t": c[-1]["t"] + 60, "source": provider_name()}
    except Exception:
        pass
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get("https://api.gold-api.com/price/XAU")
        p = float(r.json()["price"])
        return {"price": p, "t": int(time.time()), "source": "gold-api"}
    except Exception as e:
        raise MarketError(f"Harga XAUUSD tidak bisa diambil: {e}")


async def get_m1_since(ts):
    """Candle M1 yang sudah selesai dan open-time > ts (untuk tracker)."""
    need = int((time.time() - ts) / 60) + 5
    candles = await get_candles("M1", min(max(need, 30), 5000))
    candles = closed_only(candles, "M1")
    return [c for c in candles if c["t"] > ts]


def data_age_minutes(candles):
    if not candles:
        return None
    return (time.time() - (candles[-1]["t"] + 0)) / 60


def cached_price(max_age=300):
    """Harga terakhir dari cache M1 saja (tidak memanggil API). Untuk UI polling."""
    hit = _cache.get((provider_name(), "M1"))
    if hit and time.time() - hit[0] < max_age and hit[1]:
        return {"price": hit[1][-1]["c"], "t": hit[1][-1]["t"] + 60, "source": provider_name()}
    return None


# ------------------------------------------------------------------ harga live (untuk ticker UI)
_live = {"t": 0.0, "data": None}
_live_lock = asyncio.Lock()


def cached_live(max_age=90):
    d = _live["data"]
    if d and time.time() - _live["t"] < max_age:
        return d
    return cached_price()


async def get_live_price(max_age=4):
    """Harga spot terbaru. Default pakai gold-api.com (gratis, tanpa key, tidak memakai kuota candle).
    Cadangan: harga dari candle M1. Hasil di-cache beberapa detik dan dibagi ke semua user."""
    if _live["data"] and time.time() - _live["t"] < max_age:
        return _live["data"]
    async with _live_lock:
        if _live["data"] and time.time() - _live["t"] < max_age:
            return _live["data"]
        data = None
        if os.getenv("LIVE_PRICE_SOURCE", "goldapi") == "goldapi":
            try:
                async with httpx.AsyncClient(timeout=6) as client:
                    r = await client.get("https://api.gold-api.com/price/XAU")
                j = r.json()
                p = float(j.get("price", j.get("priceUsd")))
                if p > 0:
                    data = {"price": p, "t": int(time.time()), "source": "gold-api.com"}
            except Exception:
                data = None
        if data is None:
            try:
                data = await get_price()
            except Exception:
                data = _live["data"] if time.time() - _live["t"] < 120 else None
        if data:
            _live.update({"t": time.time(), "data": data})
        return data

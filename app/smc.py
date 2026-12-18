"""Mesin teknikal SMC (Smart Money Concepts) untuk XAUUSD.

Input : candle closed per timeframe (dict t,o,h,l,c).
Output: satu rencana trade (BUY/SELL) atau SKIP, lengkap dengan alasan.

Yang dihitung:
  - struktur (BOS / CHoCH) dengan state machine swing, kekuatan tren
  - dealing range + premium / discount / equilibrium (LQ)
  - liquidity pool (equal high/low + swing belum tersapu) dan liquidity sweep
  - FVG dan Order Block yang belum termitigasi, confluence OB+FVG
  - konfirmasi di zona (rejection / engulfing)
  - multi-timeframe: arah tren timeframe konteks (HTF) ikut menilai
  - SL di luar zona + buffer ATR, TP1-3 di liquidity berikutnya (fallback kelipatan R)
  - skor confidence 0-100 dari semua faktor di atas
Ini aturan mekanis, bukan jaminan profit. Backtest sendiri sebelum percaya angkanya.
"""
import math
from datetime import datetime, timezone

from .instruments import DEFAULT as DEFAULT_INST

TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240}
SIGMA_DIV = 1.6   # rentang rata-rata candle ~ 1.6 x simpangan baku pergerakan (random walk)


def atr(c, n=14):
    trs = []
    for i in range(1, len(c)):
        trs.append(max(c[i]["h"] - c[i]["l"], abs(c[i]["h"] - c[i - 1]["c"]), abs(c[i]["l"] - c[i - 1]["c"])))
    if not trs:
        return 0.0
    tail = trs[-n:]
    return sum(tail) / len(tail)


def find_swings(c, n=3):
    highs, lows = [], []
    for i in range(n, len(c) - n):
        h, l = c[i]["h"], c[i]["l"]
        if all(h > c[j]["h"] for j in range(i - n, i)) and all(h >= c[j]["h"] for j in range(i + 1, i + n + 1)):
            highs.append((i, h))
        if all(l < c[j]["l"] for j in range(i - n, i)) and all(l <= c[j]["l"] for j in range(i + 1, i + n + 1)):
            lows.append((i, l))
    return highs, lows


def structure(c, n=3):
    """State machine: swing terkonfirmasi di i+n; close menembus level = BOS/CHoCH."""
    highs, lows = find_swings(c, n)
    hmap = {i + n: (i, v) for i, v in highs}
    lmap = {i + n: (i, v) for i, v in lows}
    trend, hl, ll = None, None, None
    events = []
    for k in range(len(c)):
        if k in hmap:
            hl = hmap[k][1]
        if k in lmap:
            ll = lmap[k][1]
        cl = c[k]["c"]
        if hl is not None and cl > hl:
            events.append({"idx": k, "kind": "CHoCH" if trend == "bear" else "BOS", "dir": "bull", "level": hl})
            trend, hl = "bull", None
        elif ll is not None and cl < ll:
            events.append({"idx": k, "kind": "CHoCH" if trend == "bull" else "BOS", "dir": "bear", "level": ll})
            trend, ll = "bear", None
    consec = 0
    for e in reversed(events):
        if trend and e["dir"] == trend:
            consec += 1
        else:
            break
    last = events[-1] if events else None
    if trend is None:
        strength = "weak"
    elif consec >= 2:
        strength = "strong"
    elif last and last["kind"] == "BOS":
        strength = "moderate"
    else:
        strength = "weak"
    bias = {"bull": "bullish", "bear": "bearish"}.get(trend, "range")
    return {"bias": bias, "strength": strength, "events": events, "last_event": last,
            "highs": highs, "lows": lows}


def find_fvgs(c, a):
    out = []
    min_gap = max(0.15 * a, 1e-9)
    for i in range(2, len(c)):
        c1, c3 = c[i - 2], c[i]
        if c3["l"] - c1["h"] >= min_gap:
            lo, hi, kind = c1["h"], c3["l"], "bull"
        elif c1["l"] - c3["h"] >= min_gap:
            lo, hi, kind = c3["h"], c1["l"], "bear"
        else:
            continue
        later = c[i + 1:]
        if kind == "bull":
            dead = any(x["c"] < lo for x in later)
            touched = any(x["l"] <= hi for x in later)
        else:
            dead = any(x["c"] > hi for x in later)
            touched = any(x["h"] >= lo for x in later)
        if not dead:
            out.append({"type": "FVG", "kind": kind, "lo": lo, "hi": hi, "idx": i - 1, "touched": touched})
    return out


def find_obs(c, a):
    out = []
    for i in range(6, len(c)):
        x = c[i]
        body, rng = abs(x["c"] - x["o"]), x["h"] - x["l"]
        if body < 1.1 * a or (rng and body / rng < 0.55):
            continue
        prev_hi = max(p["h"] for p in c[i - 5:i])
        prev_lo = min(p["l"] for p in c[i - 5:i])
        if x["c"] > x["o"] and x["c"] > prev_hi:       # displacement naik -> cari candle turun sebelumnya
            kind = "bull"
            ob = next((k for k in range(i - 1, max(i - 4, -1), -1) if c[k]["c"] < c[k]["o"]), None)
        elif x["c"] < x["o"] and x["c"] < prev_lo:     # displacement turun -> cari candle naik sebelumnya
            kind = "bear"
            ob = next((k for k in range(i - 1, max(i - 4, -1), -1) if c[k]["c"] > c[k]["o"]), None)
        else:
            continue
        if ob is None:
            continue
        lo, hi = c[ob]["l"], c[ob]["h"]
        later = c[i + 1:]
        if kind == "bull":
            dead = any(y["c"] < lo for y in later)
            touched = any(y["l"] <= hi for y in later)
        else:
            dead = any(y["c"] > hi for y in later)
            touched = any(y["h"] >= lo for y in later)
        if not dead:
            out.append({"type": "OB", "kind": kind, "lo": lo, "hi": hi, "idx": ob, "touched": touched})
    return out


def liquidity(c, sw, a):
    """Pool stop-loss: swing high/low yang belum tersapu, equal high/low dapat bonus."""
    tol = max(0.2 * a, 1e-9)
    highs, lows = sw["highs"], sw["lows"]
    pools_hi, pools_lo = [], []
    for j, (i, v) in enumerate(highs):
        if any(x["h"] > v for x in c[i + 1:]):
            continue
        equal = any(abs(v - w) <= tol for k, (_, w) in enumerate(highs) if k != j)
        pools_hi.append({"level": v, "equal": equal, "idx": i})
    for j, (i, v) in enumerate(lows):
        if any(x["l"] < v for x in c[i + 1:]):
            continue
        equal = any(abs(v - w) <= tol for k, (_, w) in enumerate(lows) if k != j)
        pools_lo.append({"level": v, "equal": equal, "idx": i})
    return pools_hi, pools_lo


def find_sweep(c, sw, lookback=6):
    """Candle terbaru yang menyapu swing sebelumnya lalu ditolak (wick + close balik)."""
    n = len(c)
    for k in range(n - 1, max(n - 1 - lookback, 0), -1):
        x = c[k]
        for i, v in reversed(sw["highs"]):
            if i < k - 1 and x["h"] > v and x["c"] < v and not any(y["h"] > v for y in c[i + 1:k]):
                return {"type": "high", "level": v, "idx": k}
        for i, v in reversed(sw["lows"]):
            if i < k - 1 and x["l"] < v and x["c"] > v and not any(y["l"] < v for y in c[i + 1:k]):
                return {"type": "low", "level": v, "idx": k}
    return None


def session_levels(c):
    """PDH/PDL (hari trading sebelumnya, UTC) dan range Asia 00-07 UTC hari ini (setelah sesi Asia selesai)."""
    if not c:
        return {}
    t_last = c[-1]["t"]
    day = t_last - t_last % 86400
    out = {}
    for back in range(1, 5):                       # lewati akhir pekan: cari hari sebelumnya yang punya candle
        prev = [x for x in c if day - back * 86400 <= x["t"] < day - (back - 1) * 86400]
        if len(prev) >= 8:
            out["PDH"], out["PDL"] = max(x["h"] for x in prev), min(x["l"] for x in prev)
            break
    asia = [x for x in c if day <= x["t"] < day + 7 * 3600]
    if len(asia) >= 4 and t_last >= day + 7 * 3600:
        out["AsiaH"], out["AsiaL"] = max(x["h"] for x in asia), min(x["l"] for x in asia)
    return out


def find_level_sweep(c, levels, lookback=6):
    """Candle terbaru yang menyapu PDH/PDL/Asia lalu ditolak (wick melewati level, close kembali)."""
    n = len(c)
    for k in range(n - 1, max(n - 1 - lookback, 1), -1):
        x, pv = c[k], c[k - 1]
        for name, lv in levels.items():
            if name in ("PDH", "AsiaH") and x["h"] > lv and x["c"] < lv and pv["h"] <= lv:
                return {"type": "high", "level": lv, "idx": k, "name": name}
            if name in ("PDL", "AsiaL") and x["l"] < lv and x["c"] > lv and pv["l"] >= lv:
                return {"type": "low", "level": lv, "idx": k, "name": name}
    return None


def confirmation(c, zone, side):
    if len(c) < 2:
        return None
    x, p = c[-1], c[-2]
    if not (x["h"] >= zone["lo"] and x["l"] <= zone["hi"]):
        return None
    rng = (x["h"] - x["l"]) or 1e-9
    if side == "SELL":
        if x["c"] < x["o"] and p["c"] > p["o"] and x["o"] >= p["c"] and x["c"] <= p["o"]:
            return "Bearish Engulfing di zona"
        if (x["h"] - max(x["o"], x["c"])) / rng >= 0.5 and x["c"] < (x["h"] + x["l"]) / 2:
            return "Rejection wick atas di zona"
    else:
        if x["c"] > x["o"] and p["c"] < p["o"] and x["o"] <= p["c"] and x["c"] >= p["o"]:
            return "Bullish Engulfing di zona"
        if (min(x["o"], x["c"]) - x["l"]) / rng >= 0.5 and x["c"] > (x["h"] + x["l"]) / 2:
            return "Rejection wick bawah di zona"
    return None


def _lattice(b, a, steps):
    n = a + b + 1
    v = [0.0] * n
    v[a] = 1.0
    hit = 0.0
    for _ in range(steps):
        nv = [0.0] * n
        for j in range(1, n - 1):
            x = v[j]
            if x:
                nv[j - 1] += 0.5 * x
                nv[j + 1] += 0.5 * x
        hit += nv[n - 1]
        nv[n - 1] = 0.0
        nv[0] = 0.0
        v = nv
    return hit


def fill_prob(d_e, d_i, sigma_T, steps=240):
    """Peluang harga menyentuh entry (jarak d_e) SEBELUM menyentuh batas batal (jarak d_i di sisi sebaliknya)
    dalam satu horizon waktu, untuk random walk tanpa arah. sigma_T = simpangan baku pergerakan selama horizon.
    Lattice deterministik dengan interpolasi antar barrier agar tidak terlalu optimis. Ini perkiraan; kalibrasi
    dengan hasil nyata ada di laporan (tabel peluang vs kenyataan)."""
    if d_e <= 0:
        return 1.0
    if sigma_T <= 0:
        return 0.0
    delta = sigma_T / math.sqrt(steps)
    br = max(1.0, d_e / delta)                       # lattice +-1 sudah setara pemantauan kontinu (tanpa koreksi)
    ar = max(1.0, d_i / delta)
    b0, a0 = int(br), int(round(ar))
    f = br - b0
    p0 = _lattice(b0, a0, steps)
    return p0 if f < 1e-6 else p0 * (1 - f) + _lattice(b0 + 1, a0, steps) * f


def session_of(ts=None):
    h = (datetime.fromtimestamp(ts, timezone.utc) if ts else datetime.now(timezone.utc)).hour
    if 7 <= h < 10:
        return "London", True
    if 12 <= h < 16:
        return "New York", True
    if 10 <= h < 12 or 16 <= h < 20:
        return "Transisi", False
    return "Asia/sepi", False


def _merge_confluence(obs, fvgs):
    zones = []
    for o in obs:
        z = dict(o)
        for f in fvgs:
            if f["kind"] == o["kind"] and f["lo"] <= o["hi"] and f["hi"] >= o["lo"]:
                z.update({"type": "OB+FVG", "touched": o["touched"] and f["touched"],
                          "lo": min(o["lo"], f["lo"]), "hi": max(o["hi"], f["hi"])})
                break
        zones.append(z)
    for f in fvgs:
        if not any(z["kind"] == f["kind"] and z["lo"] <= f["hi"] and z["hi"] >= f["lo"] for z in zones):
            zones.append(dict(f))
    return zones


def _targets(side, entry, risk, pools, swings_lvl, a):
    """TP1-3: liquidity berikutnya di arah trade, minimal 1R / 1.8R / 2.8R; fallback kelipatan R."""
    cands = []
    for p in pools:
        cands.append((p["level"], p.get("name") or ("liquidity" + (" (equal)" if p["equal"] else ""))))
    for v in swings_lvl:
        cands.append((v, "swing"))
    cands = [(v, s) for v, s in cands if (v < entry if side == "SELL" else v > entry)]
    cands.sort(key=lambda t: abs(t[0] - entry))
    mins = [1.0, 1.8, 2.8]
    fall = [1.0, 2.0, 3.0]
    gap = max(0.3 * a, 1e-9)
    picked, src = [], []
    prev_d = 0.0
    for m, fb in zip(mins, fall):
        pick = None
        for v, s in cands:
            d = abs(v - entry)
            if d >= m * risk and d > prev_d + gap:
                pick = (v, s)
                break
        if pick is None:
            d = max(fb * risk, prev_d + max(0.5 * risk, gap))
            v = entry - d if side == "SELL" else entry + d
            label = f"{fb:g}R" if abs(d - fb * risk) < 1e-9 else f"{d / risk:.1f}R"
            pick = (v, label)
        picked.append(pick[0])
        src.append(pick[1])
        prev_d = abs(pick[0] - entry)
    return picked, src


def _bias_dir(b):
    return {"bullish": "BUY", "bearish": "SELL"}.get(b)


def scan(primary, context, style="scalping", primary_tf="M15", context_tf="H1", now_ts=None, live_price=None, sl_buf_mult=1.0,
         entry_depth=0.3, max_dist_atr=None, pd_mode="soft", inst=None,
         min_fill=0.55, horizon_min=90, inv_atr=1.5):
    """primary/context: list candle CLOSED. Mengembalikan dict hasil scan."""
    inst = inst or DEFAULT_INST
    PIP = inst.pip
    dec = inst.decimals
    out = {"ok": False, "decision": "SKIP", "timeframe": primary_tf, "context_tf": context_tf,
           "style": style, "notes": [], "reason": ""}
    if len(primary) < 60 or len(context) < 40:
        out["reason"] = "Data candle belum cukup untuk dianalisa."
        return out

    price = float(live_price) if live_price else primary[-1]["c"]
    a = atr(primary)
    out.update({"price": round(price, dec), "atr": round(a, dec)})
    if a <= 0 or a / price < 0.00012:
        out["reason"] = "Pasar terlalu sepi (ATR sangat kecil), tidak ada setup yang layak."
        return out

    st = structure(primary)
    cx = structure(context)
    sw = {"highs": st["highs"], "lows": st["lows"]}
    pools_hi, pools_lo = liquidity(primary, sw, a)
    sweep = find_sweep(primary, sw)
    levels = session_levels(primary)
    if not sweep and levels:
        sweep = find_level_sweep(primary, levels)
    # dealing range timeframe atas (untuk premium/discount HTF)
    chs, cls_ = [v for _, v in cx["highs"][-2:]], [v for _, v in cx["lows"][-2:]]
    crh = max(chs + [price]) if chs else None
    crl = min(cls_ + [price]) if cls_ else None

    # dealing range dari 2 swing terakhir (diperluas kalau harga di luar)
    hs, ls = [v for _, v in st["highs"][-2:]], [v for _, v in st["lows"][-2:]]
    rh = max(hs + [price]) if hs else max(x["h"] for x in primary[-60:])
    rl = min(ls + [price]) if ls else min(x["l"] for x in primary[-60:])
    lq = (rh + rl) / 2
    band = (rh - rl) * 0.05
    zone_pos = "premium" if price > lq + band else "discount" if price < lq - band else "equilibrium"

    for nm in ("PDH", "AsiaH"):
        if nm in levels and levels[nm] > price:
            pools_hi.append({"level": levels[nm], "equal": False, "name": nm})
    for nm in ("PDL", "AsiaL"):
        if nm in levels and levels[nm] < price:
            pools_lo.append({"level": levels[nm], "equal": False, "name": nm})
    above = sorted([p["level"] for p in pools_hi if p["level"] > price])
    below = sorted([p["level"] for p in pools_lo if p["level"] < price], reverse=True)
    out.update({
        "bias": st["bias"], "strength": st["strength"], "htf_bias": cx["bias"], "htf_strength": cx["strength"],
        "zone": zone_pos, "range_high": round(rh, dec), "range_low": round(rl, dec), "lq_level": round(lq, dec),
        "lq_distance": round(price - lq, dec),
        "liq_above": round(above[0], dec) if above else None,
        "liq_below": round(below[0], dec) if below else None,
        "liquidity_sweep": bool(sweep), "sweep": sweep,
        "structure_event": ({"kind": st["last_event"]["kind"], "dir": st["last_event"]["dir"],
                             "level": round(st["last_event"]["level"], dec)} if st["last_event"] else None),
        "levels": {k: round(v, dec) for k, v in levels.items()}, "pd_mode": pd_mode,
        "resistances": [round(x, dec) for x in above[:4]],
        "supports": [round(x, dec) for x in below[:4]],
    })

    zones = _merge_confluence(find_obs(primary, a), find_fvgs(primary, a))
    sess, kill = session_of(now_ts)
    out["session"] = sess
    max_dist = (max_dist_atr or (1.5 if style == "scalping" else 3.0)) * a
    max_risk = (3.0 if style == "scalping" else 5.0) * a

    best = None
    skipped = []
    best_pf_seen = 0.0
    tf_m = TF_MIN.get(primary_tf, 15)
    sigma_T = (a / SIGMA_DIV) * math.sqrt(max(0.5, horizon_min / tf_m))
    inv_dist = inv_atr * a
    for side in ("SELL", "BUY"):
        want = "bear" if side == "SELL" else "bull"
        for z in zones:
            if z["kind"] != want:
                continue
            if side == "SELL":
                if z["hi"] < price - 0.2 * a:      # zona sudah di bawah harga = bukan supply
                    continue
                dist = max(z["lo"] - price, 0)
            else:
                if z["lo"] > price + 0.2 * a:
                    continue
                dist = max(price - z["hi"], 0)
            if dist > max_dist:
                continue
            in_zone = z["lo"] <= price <= z["hi"]
            conf_txt = confirmation(primary, z, side) if in_zone or dist < 0.3 * a else None
            mid = (z["lo"] + z["hi"]) / 2
            span = z["hi"] - z["lo"]
            # entry di kedalaman tertentu dari tepi zona yang pertama disentuh harga (0 = tepi, 0.5 = tengah)
            prox_entry = z["lo"] + entry_depth * span if side == "SELL" else z["hi"] - entry_depth * span
            if in_zone and conf_txt:
                entry, pf = price, 1.0
            else:
                entry, pf = None, 0.0
                for dep in [entry_depth] + [d for d in (0.15, 0.0) if d < entry_depth]:   # makin dekat kalau peluang kena kecil
                    pe = z["lo"] + dep * span if side == "SELL" else z["hi"] - dep * span
                    if in_zone and ((side == "SELL" and price > pe) or (side == "BUY" and price < pe)):
                        continue
                    pf_try = fill_prob(abs(pe - price), inv_dist, sigma_T)
                    best_pf_seen = max(best_pf_seen, pf_try)
                    if pf_try >= min_fill:
                        entry, pf = pe, pf_try
                        break
                if entry is None:
                    skipped.append("Harga sudah di dalam zona tapi belum ada konfirmasi candle: tunggu, jangan dikejar." if in_zone else
                                   f"Zona terlalu jauh: peluang entry kena hanya {best_pf_seen * 100:.0f}% (minimal {min_fill * 100:.0f}%), setup dilewati supaya tidak sia-sia.")
                    continue
            zone_ok = (side == "SELL" and mid > lq) or (side == "BUY" and mid < lq)
            hz = "netral"
            if crh is not None and crl is not None and crh > crl:
                clq = (crh + crl) / 2
                bnd = (crh - crl) * 0.05
                pos_h = "premium" if mid > clq + bnd else ("discount" if mid < clq - bnd else "eq")
                hz = "netral" if pos_h == "eq" else ("benar" if ((side == "SELL" and pos_h == "premium") or (side == "BUY" and pos_h == "discount")) else "salah")
            if pd_mode == "strict" and (not zone_ok or hz == "salah"):
                skipped.append("Mode ketat: zona berada di sisi premium/discount yang salah, setup dilewati.")
                continue
            span_r = rh - rl
            ratio = ((entry - rl) / span_r if side == "SELL" else (rh - entry) / span_r) if span_r > 0 else 0
            ote = 0.62 <= ratio <= 0.79
            # momentum: kalau harga sedang lari menjauh dari zona, limit hampir pasti tidak kena
            if not in_zone and len(primary) >= 3:
                mv = (primary[-3]["o"] - primary[-1]["c"]) if side == "SELL" else (primary[-1]["c"] - primary[-3]["o"])
                if mv >= 1.2 * a:
                    skipped.append("Harga sedang lari menjauh dari zona (momentum kuat), setup ditunda.")
                    continue
            buf = max(0.35 * a, 1.3 * inst.spread) * sl_buf_mult
            sl = z["hi"] + buf if side == "SELL" else z["lo"] - buf
            risk = abs(sl - entry)
            if risk < 0.6 * a:
                sl = entry + 0.6 * a if side == "SELL" else entry - 0.6 * a
                risk = 0.6 * a
            if risk > max_risk:
                continue
            tgt_pools = pools_lo if side == "SELL" else pools_hi
            swl = [v for _, v in (st["lows"] if side == "SELL" else st["highs"])]
            tps, tp_src = _targets(side, entry, risk, tgt_pools, swl, a)
            rr2 = abs(tps[1] - entry) / risk

            # ---- skor ----
            score, why = 35, []
            htf = _bias_dir(cx["bias"])
            if htf == side:
                score += 15; why.append(f"searah tren {context_tf} ({cx['bias']})")
            elif htf:
                score -= 12; why.append(f"melawan tren {context_tf}")
            pd = _bias_dir(st["bias"])
            if pd == side:
                score += 10 + (4 if st["strength"] == "strong" else 0)
                why.append(f"searah struktur {primary_tf} ({st['bias']}, {st['strength']})")
            elif pd:
                le = st["last_event"]
                if le and le["kind"] == "CHoCH" and _bias_dir("bullish" if le["dir"] == "bull" else "bearish") == side:
                    score += 5; why.append("CHoCH baru searah setup")
                else:
                    score -= 10; why.append(f"counter-trend terhadap struktur {primary_tf}")
            right_half = (zone_pos == "premium" and side == "SELL") or (zone_pos == "discount" and side == "BUY")
            mid_pos = "premium" if mid > lq else "discount"
            if (side == "SELL" and mid_pos == "premium") or (side == "BUY" and mid_pos == "discount"):
                score += 8; why.append(f"zona di {mid_pos}")
            else:
                score -= 8; why.append("zona di sisi yang salah dari equilibrium")
            if sweep and ((sweep["type"] == "high" and side == "SELL") or (sweep["type"] == "low" and side == "BUY")):
                score += 10; why.append("liquidity sweep searah")
            if z["type"] == "OB+FVG":
                score += 8; why.append("confluence OB+FVG")
            if not z["touched"]:
                score += 4; why.append("zona masih fresh")
            if conf_txt:
                score += 8; why.append(conf_txt)
            if rr2 >= 2:
                score += 4
            if hz == "benar":
                score += 6; why.append("zona di premium/discount timeframe atas")
            elif hz == "salah":
                score -= 6; why.append("zona di sisi salah premium/discount timeframe atas")
            if ote:
                score += 5; why.append("entry di area OTE (retracement 62-79%)")
            if kill:
                score += 3
            elif sess == "Asia/sepi":
                score -= 4
            score = max(0, min(95, score))
            le2 = st["last_event"]
            choch_ok = bool(le2 and le2["kind"] == "CHoCH" and _bias_dir("bullish" if le2["dir"] == "bull" else "bearish") == side)
            feats = {
                "setup": z["type"], "side": side, "session": sess,
                "htf": "netral" if not htf else ("searah" if htf == side else "lawan"),
                "struct": "netral" if not pd else ("searah" if pd == side else ("choch" if choch_ok else "lawan")),
                "zone": "benar" if ((side == "SELL" and mid_pos == "premium") or (side == "BUY" and mid_pos == "discount")) else "salah",
                "sweep": "ya" if (sweep and ((sweep["type"] == "high" and side == "SELL") or (sweep["type"] == "low" and side == "BUY"))) else "tidak",
                "confirm": "ya" if conf_txt else "tidak",
                "rr": "<2" if rr2 < 2 else ("2-3" if rr2 < 3 else ">3"),
                "ote": "ya" if ote else "tidak", "htfzone": hz,
                "pfill": ">=70" if pf >= 0.70 else ("55-70" if pf >= 0.55 else "<55"),
            }
            cand = {"features": feats, "side": side, "zone": z, "entry": entry, "sl": sl, "tps": tps, "tp_src": tp_src,
                    "risk": risk, "rr2": rr2, "score": score, "why": why, "conf": conf_txt,
                    "in_zone": in_zone, "dist": dist, "pf": pf}
            if best is None or score > best["score"] or (score == best["score"] and dist < best["dist"]):
                best = cand

    if best is None or best["score"] < 40:
        out["reason"] = ((skipped[0] if skipped else "Belum ada zona OB/FVG yang jernih dan dekat harga. Tunggu.") if best is None
                         else f"Setup terbaik skornya {best['score']} (di bawah 40). Tunggu yang lebih bersih.")
        if best:
            out["notes"] = best["why"]
        return out

    z, side = best["zone"], best["side"]
    entry, sl, tps = best["entry"], best["sl"], best["tps"]
    risk = best["risk"]
    if best["rr2"] < 1.5:
        out["notes"].append(f"RR ke TP2 cuma 1:{best['rr2']:.1f}, di bawah 1:1.5.")
    if best["in_zone"] and not best["conf"]:
        out["notes"].append("Harga sudah di zona tapi belum ada konfirmasi. Entry pakai limit, jangan kejar.")

    if best["in_zone"] and best["conf"]:
        status = "Harga di zona + konfirmasi: entry sekarang"
        mode = "MARKET"
    elif best["in_zone"]:
        status = "Harga di zona, belum ada konfirmasi"
        mode = "LIMIT"
    else:
        status = "Pending: tunggu harga ke zona"
        mode = "LIMIT"

    out.update({
        "ok": True, "decision": side, "setup": z["type"], "confirmation": bool(best["conf"]),
        "candle_pattern": best["conf"],
        "area_low": round(z["lo"], dec), "area_high": round(z["hi"], dec),
        "entry": round(entry, inst.decimals), "sl": round(sl, inst.decimals),
        "tp1": round(tps[0], dec), "tp2": round(tps[1], dec), "tp3": round(tps[2], dec),
        "tp_sources": best["tp_src"], "rr": round(best["rr2"], 2),
        "sl_pips": round(risk / PIP, 1),
        "tps": [{"label": f"TP{i + 1}", "price": round(t, dec), "pips": round(abs(t - entry) / PIP, 1),
                 "rr": round(abs(t - entry) / risk, 2)} for i, t in enumerate(tps)],
        "confidence": int(best["score"]), "order_mode": mode, "entry_status": status,
        "p_fill": round(best["pf"], 2),
        "inv_price": (None if mode == "MARKET" else round(price - inv_dist if side == "SELL" else price + inv_dist, 5)),
        "why": best["why"], "features": dict(best["features"], mode=mode),
        "reason": f"{side} dari zona {z['type']} {z['lo']:.2f}-{z['hi']:.2f}; " + "; ".join(best["why"][:4]) + ".",
    })
    return out

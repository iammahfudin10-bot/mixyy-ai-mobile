"""Empat karyawan AI: Teknikal, Fundamental, Execution Order, Report.

Alur run_pipeline(): Teknikal -> Fundamental -> Execution -> (sinyal / tunggu).
Report ada di reports.py; pelacak hasil SL/TP ada di tracker.py.
"""
import asyncio
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import lessons, market, smc, tracker
from . import office_db as odb

RUNNING: dict = {}          # company_id -> {"step":..., "started":...}
STALE_RUN_SEC = 240


def active_run(cid):
    """Run yang masih jalan. Run yang menggantung > 4 menit dianggap mati supaya tombol tidak terkunci."""
    r = RUNNING.get(cid)
    if r and time.time() - r["started"] > STALE_RUN_SEC:
        RUNNING.pop(cid, None)
        try:
            for role in odb.ROLES:
                odb.set_agent(cid, role, status="idle")
            odb.add_activity(cid, "execution", "Run sebelumnya menggantung dan dihentikan. Coba jalankan lagi.")
        except Exception:
            pass
        return None
    return r
_fund_lock = asyncio.Lock()
FUND_KEY = "fundamental:xauusd:v1"
FUND_TIMEOUT = int(os.getenv("FUNDAMENTAL_TIMEOUT_SEC", "50"))


def _p(v):
    return f"{v:,.2f}"


def _clean_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip(), flags=re.I)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        raise RuntimeError("Jawaban AI bukan JSON yang valid.")


# ============================================================ TEKNIKAL
ENTRY_DEPTH = {"edge": 0.0, "balanced": 0.3, "deep": 0.5}


async def technical_agent(style, sl_mult=1.0, entry_style="balanced", max_dist_atr=0, pd_mode="soft",
                           min_fill=0.55, horizon_min=90):
    ptf, ctf = ("M15", "H1") if style == "scalping" else ("H1", "H4")
    prim = await market.get_candles(ptf, 300)
    ctx = await market.get_candles(ctf, 200)
    age = time.time() - prim[-1]["t"] if prim else 1e9
    if age > market.TF_SECONDS[ptf] * 4 + 600:
        raise market.MarketError("Data harga tidak update (pasar tutup atau penyedia data bermasalah).")
    try:
        live = (await market.get_price())["price"]
    except Exception:
        live = None
    res = smc.scan(market.closed_only(prim, ptf), market.closed_only(ctx, ctf), style, ptf, ctf,
                   now_ts=time.time(), live_price=live, sl_buf_mult=sl_mult,
                   entry_depth=ENTRY_DEPTH.get(entry_style, 0.3), max_dist_atr=(max_dist_atr or None), pd_mode=pd_mode,
                   min_fill=min_fill, horizon_min=horizon_min)
    res["data_source"] = market.provider_name()
    return res


def technical_bubble(r):
    if r.get("decision") in ("BUY", "SELL"):
        return (f"{r['decision']} dari zona {r['setup']} {_p(r['area_low'])}-{_p(r['area_high'])} · "
                f"{r['timeframe']} · skor {r['confidence']} · peluang kena {int(round((r.get('p_fill') or 0) * 100))}%")
    return r.get("reason") or "Belum ada setup jernih."


# ============================================================ FUNDAMENTAL
FUND_SYSTEM = """You are the fundamental analyst on a gold (XAUUSD) trading desk.
Current UTC time: {utc}.
Use web search to get the CURRENT picture (last 24h). Never invent numbers, dates or quotes; if you cannot find
something, say so. Decide where the US dollar is heading over the next few hours and what that means for gold.
Cover: Fed expectations and speakers, US 2y/10y yields, DXY, latest and upcoming US data (CPI, NFP, PCE, jobless
claims, ISM, FOMC minutes), risk sentiment, geopolitics (wars, sanctions, tariffs), central-bank gold buying, ETF flows.

Return ONLY valid JSON, no markdown fences:
{{
 "usd_bias": "strengthening|weakening|neutral",
 "gold_bias": "bullish|bearish|neutral",
 "confidence": integer 0-100,
 "drivers": [{{"label": "short", "effect": "USD+|USD-|neutral", "note": "Indonesian, 1 sentence"}}],
 "events": [{{"name": "string", "time_utc": "ISO-8601 UTC or null", "impact": "high|medium|low"}}],
 "geopolitics": "Indonesian, 1-2 sentences or null",
 "summary": "Indonesian, 2-3 sentences: where USD is going right now and why",
 "sources": ["site or article title", "..."]
}}
At most 5 drivers, only events in the next 24 hours (plus any high-impact release in the last 2 hours)."""


def _fund_default(reason):
    return {"available": False, "usd_bias": "neutral", "gold_bias": "neutral", "confidence": 0, "drivers": [],
            "events": [], "geopolitics": None, "web": False, "sources": [],
            "summary": reason, "as_of": datetime.now(timezone.utc).isoformat()}


def _norm_fund(d, web):
    usd = str(d.get("usd_bias", "neutral")).lower().strip()
    usd = usd if usd in ("strengthening", "weakening", "neutral") else "neutral"
    gold = str(d.get("gold_bias", "")).lower().strip()
    if gold not in ("bullish", "bearish", "neutral"):
        gold = {"strengthening": "bearish", "weakening": "bullish"}.get(usd, "neutral")
    try:
        conf = max(0, min(100, int(float(d.get("confidence", 0)))))
    except (TypeError, ValueError):
        conf = 0
    drivers = []
    for x in (d.get("drivers") or [])[:5]:
        if isinstance(x, dict) and x.get("label"):
            eff = str(x.get("effect", "neutral"))
            drivers.append({"label": str(x["label"])[:60], "effect": eff if eff in ("USD+", "USD-") else "neutral",
                            "note": str(x.get("note", ""))[:240]})
    events = []
    for x in (d.get("events") or [])[:8]:
        if isinstance(x, dict) and x.get("name"):
            imp = str(x.get("impact", "low")).lower()
            events.append({"name": str(x["name"])[:80], "time_utc": x.get("time_utc"),
                           "impact": imp if imp in ("high", "medium", "low") else "low"})
    return {"available": True, "usd_bias": usd, "gold_bias": gold, "confidence": conf, "drivers": drivers,
            "events": events, "geopolitics": (str(d["geopolitics"])[:400] if d.get("geopolitics") else None),
            "summary": str(d.get("summary", ""))[:700], "web": web,
            "sources": [str(s)[:80] for s in (d.get("sources") or [])[:4]],
            "as_of": datetime.now(timezone.utc).isoformat()}


async def _llm_fundamental(use_web, use_reasoning=True, engine=None):
    key = os.getenv("OPENROUTER_API_KEY")
    model = os.getenv("FUNDAMENTAL_MODEL") or os.getenv("OPENROUTER_MODEL") or "anthropic/claude-haiku-5.5"
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY belum dikonfigurasi.")
    utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    body = {"model": model, "temperature": 0.2, "max_tokens": 3000,
            "messages": [{"role": "system", "content": FUND_SYSTEM.format(utc=utc)},
                         {"role": "user", "content": "Give the current fundamental read for XAUUSD now."}]}
    if use_web:
        plug = {"id": "web", "max_results": int(os.getenv("FUNDAMENTAL_WEB_RESULTS", "3"))}
        if engine:                                   # tanpa engine = native (untuk Claude: tagihan provider, MAHAL)
            plug["engine"] = engine
            if engine == "parallel":
                plug["mode"] = os.getenv("FUNDAMENTAL_WEB_MODE", "turbo")   # ~$0.001 per pencarian
        body["plugins"] = [plug]
    eff = os.getenv("FUNDAMENTAL_REASONING", "low")
    if use_reasoning and eff != "off":
        body["reasoning"] = {"effort": eff}      # model reasoning jadi lebih cepat; diabaikan model yang tidak mendukung
    async with httpx.AsyncClient(timeout=FUND_TIMEOUT + 5) as client:
        r = await client.post("https://openrouter.ai/api/v1/chat/completions",
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                       "HTTP-Referer": "https://mixyy-ai.app", "X-Title": "MIXYY AI Office"},
                              json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"OpenRouter HTTP {r.status_code}: {r.text[:300]}")
    text = r.json()["choices"][0]["message"]["content"]
    if isinstance(text, list):
        text = "".join(i.get("text", "") for i in text if isinstance(i, dict))
    return _clean_json(text)


async def fundamental_agent(force=False):
    """Dibagi ke semua perusahaan lewat cache DB supaya hemat biaya (default 30 menit)."""
    ttl = int(os.getenv("FUNDAMENTAL_TTL_MIN", "60")) * 60
    if not force:
        hit = odb.kv_get(FUND_KEY, ttl)
        if hit:
            return hit
    async with _fund_lock:
        if not force:
            hit = odb.kv_get(FUND_KEY, ttl)
            if hit:
                return hit
        try:
            use_web = os.getenv("FUNDAMENTAL_WEB", "1") != "0"
            eng = os.getenv("FUNDAMENTAL_WEB_ENGINE", "parallel").strip().lower()
            engines = [e for e in (eng, "exa") if e and e != "native"] if eng != "native" else [None]
            attempts = ([(True, True, e) for e in engines] if use_web else []) + [(False, True, None), (False, False, None)]
            raw, web, last_err = None, False, None
            for w, rs, en in attempts:
                try:
                    raw = await asyncio.wait_for(_llm_fundamental(w, rs, en), FUND_TIMEOUT)
                    web = w
                    break
                except asyncio.TimeoutError:
                    last_err = RuntimeError(f"timeout {FUND_TIMEOUT} detik")
                    break                      # lambat = jangan diulang, langsung fallback
                except RuntimeError as e:
                    last_err = e
                    if "HTTP 4" not in str(e):
                        break                  # bukan salah parameter: ulang tidak membantu
            if raw is None:
                raise last_err or RuntimeError("tidak ada jawaban")
            res = _norm_fund(raw, web)
            if not web:
                res["summary"] = "(Tanpa pencarian web, mungkin tidak terkini) " + res["summary"]
        except Exception as e:
            old = odb.kv_get(FUND_KEY, 3 * 3600)
            if old:
                old = dict(old)
                old["summary"] = "(Data lama, update gagal) " + str(old.get("summary", ""))
                return old
            return _fund_default(f"Fundamental belum bisa dianalisa: {e}")
        odb.kv_set(FUND_KEY, res)
        return res


def fundamental_bubble(f):
    if not f.get("available"):
        return "Belum bisa baca fundamental. Teknikal jalan sendiri."
    usd = {"strengthening": "USD menguat", "weakening": "USD melemah", "neutral": "USD netral"}[f["usd_bias"]]
    gold = {"bullish": "emas condong naik", "bearish": "emas condong turun", "neutral": "emas netral"}[f["gold_bias"]]
    return f"{usd} · {gold} · yakin {f['confidence']}%"


def _parse_dt(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def news_blocker(fund, blackout_min):
    """Event high-impact dalam +/- blackout_min menit -> (nama, menit) atau None."""
    now = datetime.now(timezone.utc)
    for e in fund.get("events") or []:
        if e.get("impact") != "high":
            continue
        t = _parse_dt(e.get("time_utc"))
        if not t:
            continue
        mins = (t - now).total_seconds() / 60
        if -10 <= mins <= blackout_min:
            return e["name"], round(mins)
    return None


# ============================================================ EXECUTION
def size_lot(balance, risk_pct, entry, sl):
    contract = float(os.getenv("XAU_CONTRACT_SIZE", "100"))
    min_lot = float(os.getenv("XAU_MIN_LOT", "0.01"))
    step = float(os.getenv("XAU_LOT_STEP", "0.01"))
    max_lot = float(os.getenv("XAU_MAX_LOT", "0"))
    warns = []
    dist = abs(entry - sl)
    if dist <= 0 or balance <= 0:
        return 0.0, 0.0, ["Saldo atau jarak SL tidak valid."]
    budget = balance * risk_pct / 100
    raw = budget / (dist * contract)
    lot = math.floor((raw + 1e-12) / step) * step
    if lot < min_lot:
        lot = min_lot
        warns.append(f"Lot minimum {min_lot:g} membuat risiko lebih besar dari {risk_pct:g}% saldo.")
    if max_lot > 0:
        lot = min(lot, max_lot)
    lot = round(lot, 8)
    risk_money = round(dist * contract * lot, 2)
    return lot, risk_money, warns


def execution_agent(comp, tech, fund, active, balance, model=None):
    """Gabungkan teknikal + fundamental jadi keputusan. Deterministik supaya bisa dipertanggungjawabkan."""
    reasons = []
    out = {"verdict": "WAIT", "headline": "", "reasons": reasons, "confidence": 0}
    if tech.get("decision") not in ("BUY", "SELL"):
        out["headline"] = "Belum ada setup, kita tunggu."
        reasons.append(tech.get("reason") or "Teknikal belum menemukan zona yang layak.")
        return out
    side = tech["decision"]
    conf = int(tech["confidence"])
    reasons.append(f"Teknikal: {tech['reason']}")

    fund_feat = "none"
    if fund.get("available"):
        gb = fund["gold_bias"]
        want = "bullish" if side == "BUY" else "bearish"
        w = fund["confidence"] / 100
        fund_feat = "searah" if gb == want else ("netral" if gb == "neutral" else "lawan")
        if gb == want:
            bonus = round(10 * w)
            conf += bonus
            reasons.append(f"Fundamental searah ({fund['usd_bias']} USD): skor +{bonus}.")
        elif gb == "neutral":
            reasons.append("Fundamental netral: tidak menambah atau mengurangi.")
        else:
            malus = round(25 * max(w, 0.4))
            conf -= malus
            reasons.append(f"Fundamental berlawanan ({fund['usd_bias']} USD, emas {gb}): skor -{malus}.")
            if fund["confidence"] >= 70:
                out["headline"] = f"{side} ditahan: fundamental kuat melawan arah teknikal."
                out["verdict"] = "HOLD"
                out["confidence"] = max(0, min(95, conf))
                return out
        blk = news_blocker(fund, int(comp["news_blackout_min"]))
        if blk:
            out["headline"] = f"Tunggu rilis {blk[0]} ({'sebentar lagi' if blk[1] > 0 else 'baru rilis'}), volatilitas tinggi."
            out["verdict"] = "HOLD"
            out["confidence"] = max(0, min(95, conf))
            reasons.append("Ada berita high-impact di sekitar waktu ini, tidak buka posisi baru.")
            return out
    else:
        reasons.append("Fundamental tidak tersedia, keputusan dari teknikal saja (skor tidak dinaikkan).")

    # ---- pelajaran dari SL sebelumnya (Lina) ----
    feats = dict(tech.get("features") or {})
    feats["fund"] = fund_feat
    learn = {"delta": 0, "notes": [], "sl_mult": 1.0}
    if model is not None and model.enabled:
        delta, lnotes = model.adjust(feats, conf)
        learn = {"delta": delta, "notes": lnotes, "sl_mult": round(model.sl_mult, 2)}
        if delta:
            conf += delta
            reasons.append(f"Pelajaran Lina: skor {delta:+d}. " + " | ".join(lnotes[:3]))
        if model.sl_mult > 1.0:
            reasons.append(f"SL setup ini dilebarkan x{model.sl_mult:.2f} karena SL sebelumnya sering tersapu lalu harga lanjut ke TP1.")
    out["learn"] = learn

    conf = max(0, min(95, conf))
    out["confidence"] = conf
    if conf < int(comp["min_confidence"]):
        out["headline"] = f"Setup {side} skor {conf}, di bawah batas {comp['min_confidence']}. Tunggu yang lebih bagus."
        return out
    if balance <= 0:
        out["headline"] = "Saldo perusahaan habis. Reset akun di Pengaturan untuk lanjut."
        return out

    # ---- bandingkan dengan sinyal aktif ----
    mine = None
    for s in active:
        if s["status"] == "OPEN":
            out["headline"] = f"Posisi {s['side']} #{s['id']} masih jalan. Tidak membuka posisi baru."
            return out
        mine = s
    replace_id = None
    if mine:
        same = mine["side"] == side and abs(mine["entry"] - tech["entry"]) <= 0.5 * tech.get("atr", 1)
        better = conf >= (mine["confidence"] or 0) + 10
        if same:
            out["headline"] = f"Sinyal {side} #{mine['id']} masih yang terbaik. Tetap menunggu entry."
            return out
        if not better and mine["side"] == side:
            out["headline"] = f"Setup baru tidak cukup lebih baik dari #{mine['id']}. Tetap yang lama."
            return out
        if mine["side"] != side and conf < (mine["confidence"] or 0):
            out["headline"] = f"Setup {side} berlawanan tapi skornya di bawah #{mine['id']}. Tetap yang lama."
            return out
        replace_id = mine["id"]
        reasons.append(f"Menggantikan sinyal #{mine['id']} yang belum kena karena ada setup yang lebih bagus.")

    lot, risk_money, warns = size_lot(balance, float(comp["risk_pct"]), tech["entry"], tech["sl"])
    feats["conf"] = lessons.conf_bucket(conf)
    pf_ = tech.get("p_fill") or 0.0
    grade = "A" if (conf >= 75 and pf_ >= 0.70 and (tech.get("rr") or 0) >= 2) else ("B" if (conf >= 65 and pf_ >= 0.55) else "C")
    out.update({"grade": grade, "p_fill": pf_, "features": feats, "verdict": "SIGNAL", "side": side, "replace_id": replace_id, "lot": lot, "risk_money": risk_money,
                "warnings": warns + list(tech.get("notes") or []),
                "headline": f"EKSEKUSI {side}: {tech['order_mode'].lower()} di {_p(tech['entry'])}, SL {_p(tech['sl'])}, "
                            f"TP1 {_p(tech['tp1'])}."})
    return out


# ============================================================ PIPELINE
async def _step(cid, role, text, status="working", pause=0.0):
    odb.set_agent(cid, role, status=status, bubble=text)
    odb.add_activity(cid, role, text)
    if pause:
        await asyncio.sleep(pause)


def _trim_tech(t):
    keys = ("decision", "setup", "timeframe", "context_tf", "bias", "strength", "htf_bias", "zone", "price",
            "area_low", "area_high", "entry", "sl", "tp1", "tp2", "tp3", "tps", "rr", "confidence", "order_mode",
            "entry_status", "why", "reason", "session", "lq_level", "liq_above", "liq_below", "liquidity_sweep",
            "structure_event", "confirmation", "candle_pattern", "atr", "sl_pips", "tp_sources", "notes",
            "data_source", "features", "levels", "pd_mode", "p_fill", "inv_price")
    return {k: t.get(k) for k in keys if k in t}


async def run_pipeline(cid, trigger="manual", pause=1.1):
    if active_run(cid):
        return {"status": "busy", "step": RUNNING[cid]["step"]}
    RUNNING[cid] = {"step": "technical", "started": time.time(), "trigger": trigger}
    try:
        comp = odb.get_company(cid)
        await tracker.process_company(cid)          # rapikan dulu sinyal lama

        if market.is_weekend_closed():
            await _step(cid, "execution", "Pasar emas sedang tutup (akhir pekan). Kita istirahat.", "idle")
            odb.touch_run(cid, "Pasar tutup")
            return {"status": "market_closed"}

        # 1) TEKNIKAL
        ptf = "M15/H1" if comp["style"] == "scalping" else "H1/H4"
        await _step(cid, "technical", f"Scan chart XAUUSD {ptf}: struktur, liquidity, OB/FVG...")
        model = lessons.build_model(comp)
        try:
            tech = await technical_agent(comp["style"], model.sl_mult, comp["entry_style"], comp["max_dist_atr"], comp["pd_mode"],
                                      comp["min_fill_pct"] / 100.0, comp["pending_expiry_min"])
        except Exception as e:
            msg = f"Data market bermasalah: {e}"
            await _step(cid, "technical", msg, "idle")
            await _step(cid, "execution", "Tanpa data harga aku tidak bisa menyimpulkan.", "idle")
            odb.touch_run(cid, msg[:200])
            return {"status": "error", "error": str(e)}
        await _step(cid, "technical", technical_bubble(tech), "idle", pause)
        odb.set_agent(cid, "technical", detail=_trim_tech(tech))

        # 2) FUNDAMENTAL
        RUNNING[cid]["step"] = "fundamental"
        if tech.get("decision") in ("BUY", "SELL"):
            await _step(cid, "fundamental", "Cek DXY, yield, berita USD, dan geopolitik...")
            fund = await fundamental_agent()
            await _step(cid, "fundamental", fundamental_bubble(fund), "idle", pause)
        else:                                       # tidak ada setup -> tidak perlu menghabiskan kredit AI
            fund = odb.kv_get(FUND_KEY, 6 * 3600) or _fund_default("Dilewati: tidak ada setup teknikal.")
            await _step(cid, "fundamental", "Belum ada setup, jadi aku tidak perlu cek berita (hemat kredit).", "idle", pause)
        odb.set_agent(cid, "fundamental", detail=fund)

        # 3) EXECUTION
        RUNNING[cid]["step"] = "execution"
        await _step(cid, "execution", "Menggabungkan teknikal + fundamental...", pause=pause)
        active = odb.get_active_signals(cid)
        balance = odb.balance(cid)[0]
        dec = execution_agent(comp, tech, fund, active, balance, model)

        sid = None
        if dec["verdict"] == "SIGNAL":
            now = time.time()
            minute_floor = int(now // 60 * 60)
            market_now = tech["order_mode"] == "MARKET"
            if dec.get("replace_id"):
                old = odb.get_signal(dec["replace_id"], cid)
                if old and old["status"] == "PENDING":
                    odb.update_signal(old["id"], {"status": "REPLACED", "close_reason": "REPLACED",
                                                  "closed_at": datetime.now(timezone.utc)})
                    odb.add_event(old["id"], cid, "REPLACED", None, 0.0, "Digantikan setup yang lebih bagus.")
                    odb.add_notification(cid, "REPLACED", f"Sinyal #{old['id']} diganti",
                                         "Ada setup yang lebih bagus, sinyal lama dibatalkan.", old["id"])
            plan = {"verdict": dec["verdict"], "headline": dec["headline"], "reasons": dec["reasons"],
                    "warnings": dec.get("warnings", []), "tech": _trim_tech(tech),
                    "fund": {k: fund.get(k) for k in ("available", "usd_bias", "gold_bias", "confidence", "summary",
                                                       "drivers", "events", "geopolitics", "web", "sources", "as_of")},
                    "management": {"be_after_tp1": comp["be_after_tp1"], "trail_after_tp2": comp["trail_after_tp2"]},
                    "learn": dec.get("learn"), "p_fill": dec.get("p_fill"), "grade": dec.get("grade")}
            sid = odb.insert_signal({
                "company_id": cid, "side": dec["side"], "status": "OPEN" if market_now else "PENDING",
                "order_mode": tech["order_mode"], "setup": tech["setup"], "confidence": dec["confidence"],
                "entry": tech["entry"], "entry_low": tech["area_low"], "entry_high": tech["area_high"],
                "sl": tech["sl"], "tp1": tech["tp1"], "tp2": tech["tp2"], "tp3": tech["tp3"],
                "lot": dec["lot"], "risk_money": dec["risk_money"], "split": comp["tp_split"],
                "expires_at": None if market_now else datetime.now(timezone.utc) + timedelta(minutes=comp["pending_expiry_min"]),
                "opened_at": datetime.now(timezone.utc) if market_now else None,
                "last_checked_ts": minute_floor - 60, "plan": plan, "features": dec.get("features"),
                "inv_price": tech.get("inv_price")})
            lr = dec.get("learn") or {}
            if lr.get("delta") or (lr.get("sl_mult") or 1) > 1:
                txt = "Pelajaran dipakai untuk setup ini: " + (f"skor {lr['delta']:+d}" if lr.get("delta") else "") + \
                      (f" SL x{lr['sl_mult']}" if (lr.get("sl_mult") or 1) > 1 else "")
                odb.set_agent(cid, "review", status="idle", bubble=txt.strip())
                odb.add_activity(cid, "review", txt.strip())
            odb.add_notification(cid, "SIGNAL", f"Sinyal baru: {dec['side']} XAUUSD", dec["headline"], sid)
            if market_now:
                odb.add_event(sid, cid, "ENTRY", tech["entry"], 0.0, "Entry langsung (harga di zona + konfirmasi).")

        await _step(cid, "execution", dec["headline"], "idle")
        odb.set_agent(cid, "execution", detail={"verdict": dec["verdict"], "headline": dec["headline"],
                                                "reasons": dec["reasons"], "confidence": dec["confidence"],
                                                "signal_id": sid, "at": datetime.now(timezone.utc).isoformat()})
        odb.touch_run(cid, dec["headline"][:240])
        return {"status": "ok", "verdict": dec["verdict"], "signal_id": sid}
    finally:
        RUNNING.pop(cid, None)

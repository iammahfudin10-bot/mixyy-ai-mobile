"""Pelacak nasib sinyal: PENDING -> OPEN -> TP1/TP2/TP3 / SL / BE / EXPIRED.

advance() murni (tanpa DB) supaya bisa dites. Aturan konservatif untuk candle M1:
  - kalau SL dan TP tersentuh di candle yang sama, SL dianggap kena duluan
  - SL baru (BE / TP1) tidak dicek lagi di candle yang sama saat TP-nya tersentuh
  - PENDING batal kalau harga sudah lari ke TP1 sebelum entry kena
Akun perusahaan adalah akun VIRTUAL (paper): tidak ada order yang dikirim ke broker.
"""
import asyncio
import os
import time
from datetime import datetime, timezone

from . import office_db as odb
from . import lessons, market

_locks: dict = {}
RAN_AWAY_FRAC = lambda: float(os.getenv("RAN_AWAY_FRAC", "0.7"))   # batal kalau harga sudah menempuh 70% jarak ke TP1 tanpa kena entry


def contract_size():
    return float(os.getenv("XAU_CONTRACT_SIZE", "100"))


def _leg_pnl(side, entry, price, lot, contract, frac):
    diff = (price - entry) if side == "BUY" else (entry - price)
    return frac * lot * contract * diff


def advance(sig, candles, contract, be_after_tp1=True, trail_after_tp2=True):
    """sig: dict (side,status,entry,sl,tp1..3,split,stage,remaining,realized_pnl,lot,expires_ts,last_checked_ts).
    Mengembalikan (state_baru, events). Tidak mengubah sig asli."""
    s = dict(sig)
    events = []
    side, entry, lot = s["side"], s["entry"], s["lot"]
    tps = [s["tp1"], s["tp2"], s["tp3"]]
    split = list(s["split"])
    tot = sum(split) or 1.0
    split = [x / tot for x in split]
    s.setdefault("filled_now", False)

    for k in candles:
        if s["status"] in ("CLOSED", "EXPIRED", "CANCELLED", "REPLACED"):
            break
        t, h, l = k["t"], k["h"], k["l"]
        s["last_checked_ts"] = t
        just_filled = False

        if s["status"] == "PENDING":
            if s.get("expires_ts") and t >= s["expires_ts"]:
                s["status"], s["closed_ts"], s["close_reason"] = "EXPIRED", t, "EXPIRED"
                events.append({"kind": "EXPIRED", "price": None, "pnl": 0.0, "t": t,
                               "note": "Entry tidak kena sampai batas waktu, sinyal dibatalkan."})
                break
            filled = (h >= entry) if side == "SELL" else (l <= entry)
            # batal kalau harga LARI MENJAUH dari entry melewati batas yang ditetapkan saat sinyal dibuat (inv_price).
            # Dulu memakai TP1, yang sering sudah berada di sisi salah dari harga -> sinyal langsung batal. Itu bug.
            inv = s.get("inv_price")
            ran_away = False if inv is None else ((l <= inv) if side == "SELL" else (h >= inv))
            if ran_away and not filled:
                s["status"], s["closed_ts"], s["close_reason"] = "CANCELLED", t, "RAN_AWAY"
                events.append({"kind": "CANCELLED", "price": None, "pnl": 0.0, "t": t,
                               "note": "Harga lari menjauh dari entry sebelum sempat kena. Sinyal dibatalkan supaya tidak mengejar."})
                break
            if not filled:
                continue
            s["status"], s["opened_ts"], s["filled_now"] = "OPEN", t, True
            s["mfe"] = entry
            just_filled = True
            events.append({"kind": "ENTRY", "price": entry, "pnl": 0.0, "t": t, "note": "Entry kena."})

        # ---- OPEN ----
        sl = s["sl"]
        sl_hit = (h >= sl) if side == "SELL" else (l <= sl)
        if sl_hit:
            pnl = _leg_pnl(side, entry, sl, lot, contract, s["remaining"])
            s["realized_pnl"] += pnl
            if s["stage"] == 0:
                reason, note = "SL", "Stop loss kena."
            elif abs(sl - entry) < 1e-9:
                reason, note = "BE", "Sisa posisi tertutup di break-even setelah TP1."
            else:
                reason, note = "TRAIL", "Sisa posisi tertutup di level TP1 (SL trailing)."
            s["remaining"] = 0.0
            s["status"], s["closed_ts"], s["close_reason"] = "CLOSED", t, reason
            events.append({"kind": reason, "price": sl, "pnl": pnl, "t": t, "note": note, "rng": h - l,
                           "stage": s["stage"]})
            break

        # MFE: gerakan terjauh yang menguntungkan (untuk evaluasi SL). Candle SL tidak dihitung.
        m0 = s.get("mfe") if s.get("mfe") is not None else entry
        s["mfe"] = max(m0, h) if side == "BUY" else min(m0, l)
        while s["stage"] < 3:
            tp = tps[s["stage"]]
            hit = (l <= tp) if side == "SELL" else (h >= tp)
            if not hit:
                break
            frac = min(split[s["stage"]], s["remaining"])
            pnl = _leg_pnl(side, entry, tp, lot, contract, frac)
            s["realized_pnl"] += pnl
            s["remaining"] = max(0.0, s["remaining"] - frac)
            s["stage"] += 1
            n = s["stage"]
            events.append({"kind": f"TP{n}", "price": tp, "pnl": pnl, "t": t,
                           "note": f"TP{n} kena, {frac * 100:.0f}% posisi ditutup."})
            if n == 1 and be_after_tp1:
                s["sl"] = entry
                events.append({"kind": "SL_MOVE", "price": entry, "pnl": 0.0, "t": t,
                               "note": f"SL digeser ke break-even {entry:.2f}."})
            elif n == 2 and trail_after_tp2:
                s["sl"] = tps[0]
                events.append({"kind": "SL_MOVE", "price": tps[0], "pnl": 0.0, "t": t,
                               "note": f"SL digeser ke TP1 {tps[0]:.2f}."})
            if n == 3 or s["remaining"] <= 1e-9:
                s["status"], s["closed_ts"], s["close_reason"] = "CLOSED", t, "TP3"
                break
        if s["status"] == "CLOSED":
            break
    return s, events


# ------------------------------------------------------------------ penerapan ke DB
def _fmt_money(v):
    return f"{'+' if v >= 0 else '-'}${abs(v):.2f}"


def _row_to_state(r):
    return {
        "side": r["side"], "status": r["status"], "entry": r["entry"], "sl": r["sl"],
        "tp1": r["tp1"], "tp2": r["tp2"], "tp3": r["tp3"], "split": r["split"], "stage": r["stage"],
        "remaining": r["remaining"], "realized_pnl": r["realized_pnl"], "lot": r["lot"],
        "last_checked_ts": r["last_checked_ts"], "mfe": r["mfe"], "inv_price": r["inv_price"],
        "expires_ts": r["expires_at"].timestamp() if r["expires_at"] else None,
    }


def _ts(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


def _announce(cid, row, ev, new_state, balance_after):
    sid, side = row["id"], row["side"]
    tag = f"{side} #{sid}"
    pips = lambda p: abs(p - row["entry"]) / 0.1
    kind = ev["kind"]
    if kind == "ENTRY":
        t, b, text = f"Entry kena: {tag}", f"Posisi aktif di {row['entry']:.2f}. SL {row['sl_initial']:.2f}.", \
            f"{tag} masuk di {row['entry']:.2f}"
    elif kind in ("TP1", "TP2", "TP3"):
        extra = ""
        if kind == "TP1" and new_state["sl"] == row["entry"]:
            extra = f" SL digeser ke BE {row['entry']:.2f}."
        if kind == "TP2" and new_state["sl"] == row["tp1"]:
            extra = f" SL digeser ke TP1 {row['tp1']:.2f}."
        t = f"{kind} kena: {tag}"
        b = f"{_fmt_money(ev['pnl'])} ({pips(ev['price']):.1f} pips) di {ev['price']:.2f}.{extra}"
        text = f"{tag} {kind} {_fmt_money(ev['pnl'])}"
    elif kind in ("SL", "BE", "TRAIL"):
        total = new_state["realized_pnl"]
        lbl = {"SL": "SL kena", "BE": "Tutup di BE", "TRAIL": "Tutup di TP1 (trailing)"}[kind]
        t = f"{lbl}: {tag}"
        b = f"Leg ini {_fmt_money(ev['pnl'])}. Total trade {_fmt_money(total)}. Saldo ${balance_after:.2f}."
        text = f"{tag} {lbl} · total {_fmt_money(total)}"
    elif kind == "EXPIRED":
        t, b, text = f"Sinyal kedaluwarsa: {tag}", ev["note"], f"{tag} kedaluwarsa tanpa kena"
    elif kind == "CANCELLED":
        t, b, text = f"Sinyal batal: {tag}", ev["note"], f"{tag} batal (harga lari)"
    else:
        return
    odb.add_notification(cid, kind, t, b, sid)
    odb.add_activity(cid, "report", text)
    odb.set_agent(cid, "report", status="working", bubble=text)


async def process_company(cid):
    """Cek semua sinyal aktif perusahaan terhadap candle M1 terbaru. Aman dipanggil berkali-kali."""
    lock = _locks.setdefault(cid, asyncio.Lock())
    async with lock:
        active = odb.get_active_signals(cid)
        if not active:
            return {"checked": 0}
        comp = odb.get_company(cid)
        err = None
        candles = []
        try:
            candles = await market.get_m1_since(min(r["last_checked_ts"] for r in active))
        except Exception as e:  # provider error -> tetap cek kedaluwarsa berbasis jam
            err = str(e)

        for row in active:
            st = _row_to_state(row)
            mine = [c for c in candles if c["t"] > row["last_checked_ts"]]
            new, events = advance(st, mine, contract_size(), comp["be_after_tp1"], comp["trail_after_tp2"])

            # kedaluwarsa berbasis jam dinding (pasar tutup / tidak ada candle)
            if new["status"] == "PENDING" and new.get("expires_ts") and time.time() >= new["expires_ts"]:
                new["status"], new["closed_ts"], new["close_reason"] = "EXPIRED", int(time.time()), "EXPIRED"
                events.append({"kind": "EXPIRED", "price": None, "pnl": 0.0, "t": int(time.time()),
                               "note": "Entry tidak kena sampai batas waktu, sinyal dibatalkan."})

            if not events and new["last_checked_ts"] == row["last_checked_ts"]:
                continue
            fields = {"status": new["status"], "stage": new["stage"], "remaining": new["remaining"],
                      "realized_pnl": new["realized_pnl"], "sl": new["sl"],
                      "last_checked_ts": int(new["last_checked_ts"])}
            if new.get("mfe") is not None:
                fields["mfe"] = new["mfe"]
            if new.get("opened_ts") and not row["opened_at"]:
                fields["opened_at"] = _ts(new["opened_ts"])
            if new["status"] in ("CLOSED", "EXPIRED", "CANCELLED"):
                fields["closed_at"] = _ts(new.get("closed_ts") or time.time())
                fields["close_reason"] = new.get("close_reason")
            odb.update_signal(row["id"], fields)
            bal_running = odb.balance(cid)[0]
            for ev in events:
                odb.add_event(row["id"], cid, ev["kind"], ev.get("price"), ev["pnl"], ev["note"])
                _announce(cid, row, ev, new, bal_running)
                if ev["kind"] == "SL" and ev.get("stage", 0) == 0 and comp["learn_enabled"]:
                    try:
                        lessons.record_loss(cid, odb.get_signal(row["id"]), ev)
                    except Exception:
                        pass                                  # belajar tidak boleh mengganggu pelacakan
        return {"checked": len(active), "error": err}


def floating_pnl(row, price):
    """P/L mengambang sisa posisi (hanya status OPEN)."""
    if row["status"] != "OPEN" or price is None:
        return 0.0
    return _leg_pnl(row["side"], row["entry"], price, row["lot"], contract_size(), row["remaining"])

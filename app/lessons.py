"""Agen Review (Lina): belajar dari trade yang kena SL.

Prinsip supaya belajar TIDAK menghambat setup bagus:
  - belum ada pengaruh sebelum ada >= LEARN_MIN_TRADES trade selesai
  - hanya fitur dengan sampel efektif >= 5 yang dihitung, dengan shrinkage ke rata-rata (tidak overfit satu kejadian)
  - trade lama makin kecil bobotnya (half-life 30 hari), jendela 60 hari
  - penalti per fitur maks -4, total dibatasi LEARN_CAP (default 8 poin); setup skor >= 80 hanya kena separuh
  - fitur yang berhasil malah dapat bonus kecil (maks +4 total)
  - SL hanya dilebarkan (maks x1.4) kalau SL sering "tersapu" lalu harga lanjut ke TP1
  - user bisa mematikan belajar, mengecilkan kekuatannya, atau mematikan satu pelajaran
Diagnosis memakai data (fitur setup, lonjakan volatilitas, MFE, jalur harga setelah SL), bukan tebakan AI, jadi gratis."""
import os
import time
from datetime import datetime, timezone

from . import market
from . import office_db as odb

LEARN_DAYS = lambda: int(os.getenv("LEARN_DAYS", "60"))
MIN_TOTAL = lambda: int(os.getenv("LEARN_MIN_TRADES", "8"))
FINAL_WAIT_MIN = lambda: int(os.getenv("LEARN_FINAL_WAIT_MIN", "45"))
HALF_LIFE, PRIOR_K, MIN_N = 30.0, 4.0, 5.0
KEYS = ("setup", "side", "session", "htf", "struct", "zone", "sweep", "confirm", "rr", "mode", "fund", "conf", "ote", "htfzone")

FEAT_TEXT = {
    ("htf", "lawan"): "setup melawan tren timeframe atas", ("htf", "searah"): "setup searah tren timeframe atas",
    ("struct", "lawan"): "setup melawan struktur utama", ("struct", "searah"): "setup searah struktur utama",
    ("zone", "salah"): "zona di sisi premium/discount yang kurang tepat", ("zone", "benar"): "zona di sisi premium/discount yang tepat",
    ("sweep", "tidak"): "tanpa liquidity sweep", ("sweep", "ya"): "ada liquidity sweep",
    ("confirm", "tidak"): "tanpa konfirmasi candle", ("confirm", "ya"): "ada konfirmasi candle",
    ("fund", "lawan"): "fundamental berlawanan", ("fund", "searah"): "fundamental searah",
    ("session", "Asia/sepi"): "sesi Asia yang sepi",
    ("htfzone", "salah"): "zona di sisi premium/discount timeframe atas yang kurang tepat", ("htfzone", "benar"): "zona di sisi premium/discount timeframe atas yang tepat",
    ("ote", "ya"): "entry di area OTE", ("ote", "tidak"): "entry di luar area OTE",
}


def _label(k, v):
    return FEAT_TEXT.get((k, v)) or f"{k} = {v}"


def outcome(pnl):
    if pnl > 0.005:
        return 1
    if pnl < -0.005:
        return 0
    return None


def conf_bucket(c):
    return "80+" if c >= 80 else ("70-79" if c >= 70 else ("60-69" if c >= 60 else "<60"))


class Model:
    def __init__(self, enabled, cap):
        self.enabled, self.cap = enabled, cap
        self.n_total, self.baseline, self.stats = 0, None, {}
        self.sl_mult, self.stop_hunts, self.lessons_done = 1.0, 0, 0

    def adjust(self, feats, base_conf):
        """-> (delta skor, catatan). Aman dipanggil walau belum ada data (hasil 0)."""
        if not self.enabled or not self.stats:
            return 0, []
        total, notes = 0.0, []
        for k in KEYS:
            st = self.stats.get((k, (feats or {}).get(k)))
            if st and st["adj"]:
                total += st["adj"]
                if st["adj"] <= -1:
                    notes.append(f"{_label(k, feats[k])}: {st['wins']} menang dari {st['n']} trade ({st['adj']:+.0f})")
        delta = int(round(max(-self.cap, min(4, total))))
        if base_conf >= 80 and delta < 0:
            delta = int(round(delta * 0.5))       # setup sangat bagus jangan dihambat
        return delta, (notes if delta < 0 else [])

    def summary(self):
        rows = []
        for (k, v), st in self.stats.items():
            rows.append({"key": k, "value": v, "label": _label(k, v), "n": st["n"], "wins": st["wins"],
                         "win_rate": round(st["wins"] / st["n"] * 100) if st["n"] else 0, "adj": round(st["adj"], 1)})
        rows.sort(key=lambda r: (r["adj"], -r["n"]))
        return {"enabled": self.enabled, "cap": self.cap, "n_total": self.n_total, "min_trades": MIN_TOTAL(),
                "ready": self.n_total >= MIN_TOTAL(), "baseline": None if self.baseline is None else round(self.baseline * 100),
                "sl_mult": round(self.sl_mult, 2), "stop_hunts": self.stop_hunts,
                "features": [r for r in rows if r["adj"] != 0][:12]}


def build_model(comp):
    m = Model(bool(comp["learn_enabled"]), int(comp["learn_cap"]))
    if not m.enabled or m.cap <= 0:
        m.enabled = False
        return m
    cid = comp["id"]
    data = []
    for r in odb.learning_rows(cid, LEARN_DAYS()):
        o = outcome(r["realized_pnl"])
        if o is None or not r["features"]:
            continue
        data.append((r["features"], o, 0.5 ** (max(0.0, float(r["age_days"])) / HALF_LIFE)))
    m.n_total = len(data)
    # SL melebar: berdasar pelajaran yang sudah selesai dan masih aktif (30 hari terakhir)
    done = [l for l in odb.get_lessons(cid, 60) if l["status"] == "done" and l["active"]
            and (datetime.now(timezone.utc) - l["created_at"]).days <= 30]
    m.lessons_done = len(done)
    m.stop_hunts = sum(1 for l in done if "STOP_HUNT" in (l["tags"] or []))
    if m.stop_hunts >= 2 and m.lessons_done and m.stop_hunts / m.lessons_done >= 0.4:
        m.sl_mult = 1.0 + min(0.4, 0.12 * m.stop_hunts)
    if m.n_total < MIN_TOTAL():
        return m
    W = sum(w for _, _, w in data)
    Wwin = sum(w for _, o, w in data if o)
    m.baseline = base = (Wwin + PRIOR_K * 0.45) / (W + PRIOR_K)
    agg = {}
    for f, o, w in data:
        for k in KEYS:
            v = f.get(k)
            if v is None:
                continue
            a = agg.setdefault((k, v), {"n": 0, "wins": 0, "ne": 0.0, "we": 0.0})
            a["n"] += 1; a["wins"] += o; a["ne"] += w; a["we"] += w * o
    for key, a in agg.items():
        p = (a["we"] + PRIOR_K * base) / (a["ne"] + PRIOR_K)
        adj = max(-4.0, min(2.0, (p - base) * 40)) if a["ne"] >= MIN_N else 0.0
        if abs(adj) < 0.75:
            adj = 0.0
        m.stats[key] = {"n": a["n"], "wins": a["wins"], "p": p, "adj": adj}
    return m


# ---------------------------------------------------------------- diagnosis
TAG_TEXT = {
    "LAWAN_HTF": "setup melawan tren timeframe atas",
    "LAWAN_STRUKTUR": "setup melawan struktur utama",
    "ZONA_SALAH": "zona entry ada di sisi premium/discount yang kurang tepat",
    "SESI_SEPI": "entry saat sesi Asia yang sepi",
    "FUNDAMENTAL_LAWAN": "fundamental berlawanan dengan arah entry",
    "SKOR_RENDAH": "skor setup mepet batas minimum",
    "TANPA_KONFIRMASI": "tanpa liquidity sweep dan tanpa konfirmasi candle",
    "LONJAKAN": "SL tersentuh candle besar (lonjakan volatilitas, kemungkinan berita)",
    "HAMPIR_TP1": "sempat hampir TP1 lalu berbalik",
    "STOP_HUNT": "setelah SL, harga lanjut ke TP1: arah benar tapi SL terlalu ketat (tersapu)",
    "MOVED_AGAINST": "setelah SL, harga terus melawan: idenya memang tidak valid",
}


def diagnose_now(sig, ev):
    f = sig["features"] or {}
    tech = (sig["plan"] or {}).get("tech") or {}
    tags, det = [], {}
    if f.get("htf") == "lawan": tags.append("LAWAN_HTF")
    if f.get("struct") == "lawan": tags.append("LAWAN_STRUKTUR")
    if f.get("zone") == "salah": tags.append("ZONA_SALAH")
    if f.get("session") == "Asia/sepi": tags.append("SESI_SEPI")
    if f.get("fund") == "lawan": tags.append("FUNDAMENTAL_LAWAN")
    if (sig["confidence"] or 0) < 65: tags.append("SKOR_RENDAH")
    if f.get("sweep") == "tidak" and f.get("confirm") == "tidak": tags.append("TANPA_KONFIRMASI")
    atr = tech.get("atr")
    if atr and ev.get("rng") and ev["rng"] >= 3 * atr:
        tags.append("LONJAKAN"); det["spike_x_atr"] = round(ev["rng"] / atr, 1)
    if sig.get("mfe") is not None:
        full = abs(sig["tp1"] - sig["entry"]) or 1e-9
        fav = (sig["mfe"] - sig["entry"]) if sig["side"] == "BUY" else (sig["entry"] - sig["mfe"])
        det["mfe_pct_tp1"] = round(max(0.0, fav) / full * 100)
        if det["mfe_pct_tp1"] >= 60:
            tags.append("HAMPIR_TP1")
    return tags, det


def compose(sig, tags, det, final_note=None):
    head = f"{sig['side']} #{sig['id']} kena SL"
    causes = []
    for t in tags:
        txt = TAG_TEXT.get(t, t)
        if t == "HAMPIR_TP1" and det.get("mfe_pct_tp1") is not None:
            txt = f"sempat mencapai {det['mfe_pct_tp1']}% jarak ke TP1 lalu berbalik"
        if t == "LONJAKAN" and det.get("spike_x_atr"):
            txt += f" ({det['spike_x_atr']}x ATR)"
        causes.append(txt)
    body = ("Faktor yang terdeteksi: " + "; ".join(causes) + ".") if causes else \
        "Tidak ada faktor lemah yang jelas di setup ini, jadi ini kemungkinan kerugian wajar (bukan kesalahan sistematis)."
    out = f"{head}. {body}"
    if final_note:
        out += " " + final_note
    return out


def record_loss(cid, sig, ev):
    """Dipanggil tracker saat SL kena (stage 0). Membuat catatan pelajaran + gelembung Lina."""
    if odb.lesson_for_signal(sig["id"]):
        return
    tags, det = diagnose_now(sig, ev)
    text = compose(sig, tags, det)
    sl_ts = int(ev.get("t") or time.time())
    odb.insert_lesson(cid, sig["id"], sl_ts, tags, text, det)
    short = "Belajar dari " + f"{sig['side']} #{sig['id']}: " + (TAG_TEXT.get(tags[0], tags[0]) if tags else "kerugian wajar, tidak ada faktor lemah")
    odb.set_agent(cid, "review", status="working", bubble=short[:160])
    odb.add_activity(cid, "review", text)
    odb.add_notification(cid, "LESSON", f"Lina mencatat pelajaran #{sig['id']}", text[:240], sig["id"])


async def finalize_pending(cid):
    """>= 45 menit setelah SL: cek apakah harga lanjut ke TP1 (stop hunt) atau terus melawan."""
    pend = odb.pending_lessons(cid)
    if not pend:
        return 0
    now = time.time()
    due = [l for l in pend if now >= l["sl_ts"] + FINAL_WAIT_MIN() * 60]
    if not due:
        return 0
    try:
        candles = await market.get_m1_since(min(l["sl_ts"] for l in due))
    except Exception:
        candles = []
    n = 0
    for l in due:
        sig = odb.get_signal(l["signal_id"], cid)
        if not sig:
            odb.update_lesson(l["id"], cid, status="done"); continue
        win = [c for c in candles if l["sl_ts"] < c["t"] <= l["sl_ts"] + 90 * 60]
        if len(win) < 20 and now < l["sl_ts"] + 6 * 3600:
            continue                                   # data belum cukup, coba lagi nanti
        tags, det = list(l["tags"] or []), dict(l["detail"] or {})
        note = "Hasil pantauan 90 menit setelah SL tidak bisa diverifikasi (data harga kurang)."
        if len(win) >= 20:
            hit = any((c["h"] >= sig["tp1"]) if sig["side"] == "BUY" else (c["l"] <= sig["tp1"]) for c in win)
            tags.append("STOP_HUNT" if hit else "MOVED_AGAINST")
            det["tp1_after_sl"] = bool(hit)
            note = ("Setelah SL harga justru lanjut mencapai TP1: arahnya benar tapi SL tersapu, jadi SL setup berikutnya "
                    "akan sedikit dilonggarkan kalau pola ini berulang." if hit else
                    "Setelah SL harga terus melawan arah entry: ide trade memang tidak valid, bukan sekadar sapuan.")
        text = compose(sig, [t for t in tags if t not in ("STOP_HUNT", "MOVED_AGAINST")], det, note)
        odb.update_lesson(l["id"], cid, status="done", tags=tags, diagnosis=text, detail=det)
        odb.set_agent(cid, "review", status="idle", bubble=f"Evaluasi #{sig['id']} selesai: " + note[:110])
        odb.add_activity(cid, "review", f"Evaluasi #{sig['id']} selesai. {note}")
        n += 1
    return n

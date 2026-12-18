import asyncio
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import agents, auth, lessons, market, reports, tracker
from . import office_db as odb

router = APIRouter(prefix="/api/office")

ROLE_LABEL = {"technical": "Teknikal", "fundamental": "Fundamental", "execution": "Execution Order",
              "report": "Report", "review": "Review"}
_bg_tasks: set = set()


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _company_of(user):
    c = odb.get_company_by_user(user["id"])
    if not c:
        raise HTTPException(404, "Perusahaan belum dibuat.")
    return c


def _company_view(c):
    return {"id": c["id"], "name": c["name"], "initial_balance": c["initial_balance"], "risk_pct": c["risk_pct"],
            "style": c["style"], "auto_run_min": c["auto_run_min"], "pending_expiry_min": c["pending_expiry_min"],
            "min_confidence": c["min_confidence"], "news_blackout_min": c["news_blackout_min"],
            "be_after_tp1": c["be_after_tp1"], "trail_after_tp2": c["trail_after_tp2"], "tp_split": c["tp_split"],
            "learn_enabled": c["learn_enabled"], "learn_cap": c["learn_cap"],
            "entry_style": c["entry_style"], "max_dist_atr": c["max_dist_atr"], "pd_mode": c["pd_mode"], "min_fill_pct": c["min_fill_pct"],
            "last_run_at": _iso(c["last_run_at"]), "last_run_summary": c["last_run_summary"]}


def _pips(r, price):
    if not price or r["status"] != "OPEN":
        return None
    d = (price - r["entry"]) if r["side"] == "BUY" else (r["entry"] - price)
    return round(d / 0.1, 1)


def _signal_view(r, price=None, with_plan=False):
    entry = r["entry"]
    risk = abs(entry - r["sl_initial"]) or 1e-9
    tps = []
    for i, k in enumerate(("tp1", "tp2", "tp3")):
        tps.append({"label": f"TP{i + 1}", "price": r[k], "pips": round(abs(r[k] - entry) / 0.1, 1),
                    "rr": round(abs(r[k] - entry) / risk, 2), "hit": r["stage"] > i,
                    "share": round(float(r["split"][i]) * 100)})
    out = {"id": r["id"], "side": r["side"], "status": r["status"], "order_mode": r["order_mode"],
           "setup": r["setup"], "confidence": r["confidence"], "entry": entry, "entry_low": r["entry_low"],
           "entry_high": r["entry_high"], "sl": r["sl"], "sl_initial": r["sl_initial"], "sl_pips": round(risk / 0.1, 1),
           "tps": tps, "lot": r["lot"], "risk_money": r["risk_money"], "stage": r["stage"],
           "remaining": round(r["remaining"], 4), "realized_pnl": round(r["realized_pnl"], 2),
           "floating_pnl": round(tracker.floating_pnl(r, price), 2) if price else 0.0,
           "float_pips": _pips(r, price),
           "p_fill": (r["plan"] or {}).get("p_fill"), "grade": (r["plan"] or {}).get("grade"),
           "created_at": _iso(r["created_at"]), "opened_at": _iso(r["opened_at"]), "closed_at": _iso(r["closed_at"]),
           "expires_at": _iso(r["expires_at"]), "close_reason": r["close_reason"],
           "popup": (not r["popup_dismissed"]) and r["status"] in ("PENDING", "OPEN") and r["stage"] == 0}
    if with_plan:
        out["plan"] = r["plan"]
    return out


# ------------------------------------------------------------------ auth
class RegisterIn(BaseModel):
    username: str
    password: str
    company_name: str = Field(min_length=2, max_length=40)
    initial_balance: float = Field(default=10, gt=0, le=10_000_000, allow_inf_nan=False)
    style: str = Field(default="scalping", pattern="^(scalping|swing)$")


class LoginIn(BaseModel):
    username: str
    password: str


@router.get("/config")
def config():
    return {"registration_open": auth.registration_open(), "data_provider": market.provider_name(),
            "ai_configured": bool(os.getenv("OPENROUTER_API_KEY"))}


@router.post("/register")
def register(data: RegisterIn, request: Request):
    if not auth.registration_open():
        raise HTTPException(403, "Pendaftaran ditutup oleh admin.")
    username = auth.check_username(data.username)
    auth.check_password(data.password)
    uid = odb.create_user(username, auth.hash_password(data.password))
    if not uid:
        raise HTTPException(409, "Username sudah dipakai.")
    odb.create_company(uid, data.company_name.strip(), data.initial_balance, data.style)
    return {"token": auth.new_session(uid)}


@router.post("/login")
def login(data: LoginIn, request: Request):
    username = (data.username or "").strip().lower()
    ip = request.client.host if request.client else "?"
    auth.throttle_check(username, ip)
    user = odb.get_user_by_name(username)
    if not user or not auth.verify_password(data.password, user["pw_hash"]):
        auth.throttle_fail(username, ip)
        raise HTTPException(401, "Username atau password salah.")
    return {"token": auth.new_session(user["id"])}


@router.post("/logout")
def logout(request: Request, user=Depends(auth.current_user)):
    th = auth.token_hash_from_request(request)
    if th:
        odb.delete_session(th)
    return {"ok": True}


@router.get("/me")
def me(user=Depends(auth.current_user)):
    return {"username": user["username"], "has_company": bool(odb.get_company_by_user(user["id"]))}


# ------------------------------------------------------------------ state (dipolling UI tiap ~5 detik)
@router.get("/state")
def state(user=Depends(auth.current_user)):
    c = _company_of(user)
    cid = c["id"]
    cp = market.cached_live()
    price = cp["price"] if cp else None
    bal, init = odb.balance(cid)
    active = odb.get_active_signals(cid)
    floating = sum(tracker.floating_pnl(r, price) for r in active)
    tz_start = reports.period_bounds("day")[0]
    now = datetime.now(timezone.utc)

    ags = []
    for a in odb.get_agents(cid):
        age = (now - a["bubble_at"]).total_seconds() if a["bubble_at"] else None
        ags.append({"role": a["role"], "label": ROLE_LABEL[a["role"]], "name": a["name"], "color": a["color"],
                    "status": a["status"], "bubble": a["bubble"], "bubble_age": age})
    run = agents.active_run(cid)
    return {
        "server_time": time.time(),
        "company": _company_view(c),
        "balance": round(bal, 2), "equity": round(bal + floating, 2), "floating_pnl": round(floating, 2),
        "today_pnl": round(odb.pnl_since(cid, tz_start), 2), "stats": odb.overall_stats(cid),
        "price": cp, "market_open": not market.is_weekend_closed(),
        "running": ({"step": run["step"], "since": run["started"]} if run else None),
        "agents": ags,
        "active": [_signal_view(r, price, with_plan=True) for r in active],
        "unseen": [{"id": n["id"], "kind": n["kind"], "title": n["title"], "body": n["body"],
                    "signal_id": n["signal_id"], "ts": _iso(n["ts"])} for n in odb.get_unseen(cid)],
    }


@router.get("/activity")
def activity(limit: int = 40, user=Depends(auth.current_user)):
    c = _company_of(user)
    return [{"id": a["id"], "ts": _iso(a["ts"]), "role": a["role"], "text": a["text"]}
            for a in odb.get_activity(c["id"], max(1, min(limit, 100)))]


@router.get("/agent/{role}")
def agent_detail(role: str, user=Depends(auth.current_user)):
    if role not in odb.ROLES:
        raise HTTPException(404, "Agen tidak ada.")
    c = _company_of(user)
    a = next(x for x in odb.get_agents(c["id"]) if x["role"] == role)
    return {"role": role, "label": ROLE_LABEL[role], "name": a["name"], "color": a["color"], "detail": a["detail"]}


class AgentIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=20)
    color: str | None = Field(default=None, pattern="^#[0-9a-fA-F]{6}$")


@router.patch("/agent/{role}")
def agent_update(role: str, data: AgentIn, user=Depends(auth.current_user)):
    if role not in odb.ROLES:
        raise HTTPException(404, "Agen tidak ada.")
    c = _company_of(user)
    odb.rename_agent(c["id"], role, data.name.strip() if data.name else None, data.color)
    return {"ok": True}


# ------------------------------------------------------------------ jalankan tim
@router.post("/run")
async def run(user=Depends(auth.current_user)):
    c = _company_of(user)
    cid = c["id"]
    if agents.active_run(cid):
        return {"started": False, "busy": True}
    t = asyncio.create_task(_run_safe(cid))
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return {"started": True}


async def _run_safe(cid):
    try:
        await agents.run_pipeline(cid, "manual")
    except Exception as e:  # jangan biarkan task mati tanpa jejak
        odb.add_activity(cid, "execution", f"Pipeline error: {e}")
        odb.set_agent(cid, "execution", status="idle", bubble="Ada error internal, coba jalankan lagi.")


# ------------------------------------------------------------------ sinyal
@router.get("/signals")
def signals(limit: int = 40, user=Depends(auth.current_user)):
    c = _company_of(user)
    cp = market.cached_live()
    return [_signal_view(r, cp["price"] if cp else None) for r in odb.list_signals(c["id"], max(1, min(limit, 100)))]


@router.get("/signals/{sid}")
def signal_detail(sid: int, user=Depends(auth.current_user)):
    c = _company_of(user)
    r = odb.get_signal(sid, c["id"])
    if not r:
        raise HTTPException(404, "Sinyal tidak ditemukan.")
    cp = market.cached_live()
    v = _signal_view(r, cp["price"] if cp else None, with_plan=True)
    v["events"] = [{"ts": _iso(e["ts"]), "kind": e["kind"], "price": e["price"], "pnl": round(e["pnl"], 2),
                    "note": e["note"]} for e in odb.get_events(sid)]
    return v


@router.post("/signals/{sid}/dismiss")
def signal_dismiss(sid: int, user=Depends(auth.current_user)):
    c = _company_of(user)
    if not odb.get_signal(sid, c["id"]):
        raise HTTPException(404, "Sinyal tidak ditemukan.")
    odb.update_signal(sid, {"popup_dismissed": True})
    return {"ok": True}


@router.post("/signals/{sid}/cancel")
async def signal_cancel(sid: int, user=Depends(auth.current_user)):
    """PENDING -> batal. OPEN -> tutup manual di harga terakhir (akun virtual)."""
    c = _company_of(user)
    cid = c["id"]
    async with tracker._locks.setdefault(cid, asyncio.Lock()):
        r = odb.get_signal(sid, cid)
        if not r:
            raise HTTPException(404, "Sinyal tidak ditemukan.")
        now = datetime.now(timezone.utc)
        if r["status"] == "PENDING":
            odb.update_signal(sid, {"status": "CANCELLED", "close_reason": "USER", "closed_at": now})
            odb.add_event(sid, cid, "CANCELLED", None, 0.0, "Dibatalkan manual.")
            odb.add_activity(cid, "report", f"{r['side']} #{sid} dibatalkan manual")
            return {"ok": True}
        if r["status"] == "OPEN":
            try:
                price = (await market.get_price())["price"]
            except Exception as e:
                raise HTTPException(502, f"Harga belum bisa diambil: {e}")
            pnl = tracker._leg_pnl(r["side"], r["entry"], price, r["lot"], tracker.contract_size(), r["remaining"])
            odb.update_signal(sid, {"status": "CLOSED", "close_reason": "MANUAL", "closed_at": now,
                                    "realized_pnl": r["realized_pnl"] + pnl, "remaining": 0.0})
            odb.add_event(sid, cid, "MANUAL", price, pnl, "Ditutup manual.")
            txt = f"{r['side']} #{sid} ditutup manual {'+' if pnl >= 0 else '-'}${abs(pnl):.2f}"
            odb.add_activity(cid, "report", txt)
            odb.add_notification(cid, "MANUAL", f"Ditutup manual: {r['side']} #{sid}", txt, sid)
            return {"ok": True, "pnl": round(pnl, 2)}
        raise HTTPException(409, "Sinyal ini sudah selesai.")


class SeenIn(BaseModel):
    ids: list[int] = Field(max_length=50)


@router.post("/notifications/seen")
def seen(data: SeenIn, user=Depends(auth.current_user)):
    odb.mark_seen(_company_of(user)["id"], data.ids)
    return {"ok": True}


# ------------------------------------------------------------------ laporan
@router.get("/report")
def report(period: str = "day", user=Depends(auth.current_user)):
    if period not in ("day", "week", "month"):
        raise HTTPException(400, "Periode harus day, week, atau month.")
    return reports.build_report(_company_of(user)["id"], period)


# ------------------------------------------------------------------ pengaturan
class SettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=40)
    risk_pct: float | None = Field(default=None, gt=0, le=50, allow_inf_nan=False)
    style: str | None = Field(default=None, pattern="^(scalping|swing)$")
    auto_run_min: int | None = Field(default=None, ge=0, le=1440)
    pending_expiry_min: int | None = Field(default=None, ge=5, le=4320)
    min_confidence: int | None = Field(default=None, ge=30, le=95)
    news_blackout_min: int | None = Field(default=None, ge=0, le=180)
    be_after_tp1: bool | None = None
    trail_after_tp2: bool | None = None
    learn_enabled: bool | None = None
    learn_cap: int | None = Field(default=None, ge=0, le=15)
    entry_style: str | None = Field(default=None, pattern="^(edge|balanced|deep)$")
    max_dist_atr: float | None = Field(default=None, ge=0, le=8, allow_inf_nan=False)
    pd_mode: str | None = Field(default=None, pattern="^(soft|strict)$")
    min_fill_pct: int | None = Field(default=None, ge=30, le=90)
    tp_split: list[float] | None = None


@router.patch("/company")
def company_update(data: SettingsIn, user=Depends(auth.current_user)):
    c = _company_of(user)
    fields = {k: v for k, v in data.model_dump().items() if v is not None}
    if "name" in fields:
        fields["name"] = fields["name"].strip()
    if "auto_run_min" in fields and 0 < fields["auto_run_min"] < 5:
        raise HTTPException(400, "Auto-run minimal tiap 5 menit (0 = manual).")
    if "tp_split" in fields:
        sp = fields["tp_split"]
        if len(sp) != 3 or any(x < 0 or x != x for x in sp) or abs(sum(sp) - 1) > 0.011:
            raise HTTPException(400, "Pembagian TP harus 3 angka dengan total 1 (contoh 0.4, 0.3, 0.3).")
    odb.update_company(c["id"], fields)
    return _company_view(odb.get_company(c["id"]))


class ResetIn(BaseModel):
    initial_balance: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)


@router.post("/company/reset")
def company_reset(data: ResetIn, user=Depends(auth.current_user)):
    c = _company_of(user)
    if agents.active_run(c["id"]):
        raise HTTPException(409, "Tim sedang bekerja, tunggu selesai dulu.")
    odb.reset_company(c["id"], data.initial_balance)
    return {"ok": True}


# ------------------------------------------------------------------ harga live + posisi (dipolling UI tiap ~3 detik)
@router.get("/price")
async def live_price(user=Depends(auth.current_user)):
    c = await run_in_threadpool(_company_of, user)
    lp = await market.get_live_price()
    active = await run_in_threadpool(odb.get_active_signals, c["id"])
    price = lp["price"] if lp else None
    pos = []
    for r in active:
        item = {"id": r["id"], "side": r["side"], "status": r["status"], "entry": r["entry"], "sl": r["sl"],
                "tp1": r["tp1"], "stage": r["stage"]}
        if price:
            nxt = [r["tp1"], r["tp2"], r["tp3"]][min(r["stage"], 2)]
            sign = 1 if r["side"] == "BUY" else -1
            item.update({
                "pips": _pips(r, price),
                "floating_pnl": round(tracker.floating_pnl(r, price), 2),
                "total_pnl": round(r["realized_pnl"] + tracker.floating_pnl(r, price), 2),
                "to_sl_pips": round(sign * (price - r["sl"]) / 0.1, 1),
                "to_tp_pips": round(sign * (nxt - price) / 0.1, 1),
                "next_tp": f"TP{min(r['stage'], 2) + 1}",
                "to_entry_pips": round(abs(price - r["entry"]) / 0.1, 1),
            })
        pos.append(item)
    return {"price": lp, "positions": pos, "server_time": time.time()}


# ------------------------------------------------------------------ Review (Lina): buku pelajaran
@router.get("/lessons")
def lessons_list(user=Depends(auth.current_user)):
    c = _company_of(user)
    model = lessons.build_model(c)
    rows = odb.get_lessons(c["id"], 30)
    return {"summary": model.summary(),
            "lessons": [{"id": l["id"], "signal_id": l["signal_id"], "created_at": _iso(l["created_at"]),
                         "status": l["status"], "tags": l["tags"], "diagnosis": l["diagnosis"],
                         "active": l["active"],
                         "tag_text": [lessons.TAG_TEXT.get(t, t) for t in (l["tags"] or [])]} for l in rows]}


class LessonIn(BaseModel):
    active: bool


@router.patch("/lessons/{lid}")
def lesson_update(lid: int, data: LessonIn, user=Depends(auth.current_user)):
    c = _company_of(user)
    odb.update_lesson(lid, c["id"], active=data.active)
    return {"ok": True}

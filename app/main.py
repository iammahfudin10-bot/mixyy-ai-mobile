import os
import io
import math

from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image

from .db import (
    init_db,
    save_analysis,
    get_analyses,
    add_trade,
    get_trades,
    delete_trade,
    add_cashflow,
    get_cashflows,
    delete_cashflow,
    equity,
    equity_curve,
    setup_stats
)

from .ai import analyze_images
from .risk import validate_and_size


app = FastAPI(title="MIXYY AI Mobile")
app.mount("/static", StaticFiles(directory="static"), name="static")

# Risk per trade yang bisa dipilih user (persen dari balance)
MIN_RISK_PCT = 0.1
MAX_RISK_PCT = float(os.getenv("MAX_RISK_PCT", "20"))
DEFAULT_RISK_PCT = float(os.getenv("DEFAULT_RISK_PCT", "10"))


@app.on_event("startup")
def startup():
    init_db()


def authorize(request: Request):
    expected = os.getenv("APP_PASSWORD", "")

    if not expected or expected == "buat-password-dashboard-yang-panjang":
        raise HTTPException(503, "APP_PASSWORD belum dikonfigurasi.")

    if request.headers.get("X-App-Password", "") != expected:
        raise HTTPException(401, "Password dashboard salah.")


@app.get("/", response_class=HTMLResponse)
def home():
    return open("static/index.html", encoding="utf-8").read()


@app.get("/manifest.webmanifest")
def manifest():
    return {
        "name": "MIXYY AI Trading Assistant",
        "short_name": "MIXYY AI",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#090d16",
        "theme_color": "#090d16",
        "icons": [
            {
                "src": "/static/icons/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any"
            },
            {
                "src": "/static/icons/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any"
            }
        ]
    }


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def status(request: Request):
    authorize(request)

    return {
        "equity": equity(),
        "model": os.getenv("OPENROUTER_MODEL", "not set"),
        "mode": "manual screenshot only",
        "timezone": os.getenv("TIMEZONE", "Asia/Jakarta"),
        "risk": {
            "min": MIN_RISK_PCT,
            "max": MAX_RISK_PCT,
            "default": DEFAULT_RISK_PCT
        }
    }


@app.post("/api/analyze")
async def analyze(
    request: Request,
    files: list[UploadFile] = File(...),
    labels: list[str] = Form(...),
    note: str = Form(""),
    risk_pct: float | None = Form(None)
):
    authorize(request)

    if not files or len(files) > 4:
        raise HTTPException(400, "Upload 1 sampai 4 screenshot sekaligus.")

    if len(files) != len(labels):
        raise HTTPException(400, "Setiap gambar harus punya label timeframe.")

    # Risk dipilih user. Kalau tidak dikirim, pakai default.
    if risk_pct is None:
        risk_pct = DEFAULT_RISK_PCT

    if not math.isfinite(risk_pct) or not (MIN_RISK_PCT <= risk_pct <= MAX_RISK_PCT):
        raise HTTPException(
            400,
            f"Risk harus antara {MIN_RISK_PCT:g}% dan {MAX_RISK_PCT:g}%."
        )

    if risk_pct == int(risk_pct):
        risk_pct = int(risk_pct)
    else:
        risk_pct = round(risk_pct, 2)

    images = []

    for file, label in zip(files, labels):
        if file.content_type not in (
            "image/jpeg",
            "image/png",
            "image/webp"
        ):
            raise HTTPException(
                400,
                "Format gambar harus JPG, PNG, atau WEBP."
            )

        raw = await file.read()

        if len(raw) > 8 * 1024 * 1024:
            raise HTTPException(413, "Maksimal 8 MB per gambar.")

        try:
            image = Image.open(io.BytesIO(raw))
            image.verify()
        except Exception:
            raise HTTPException(400, "Ada file gambar yang tidak valid.")

        images.append((label, file.content_type, raw))

    try:
        # Ambil kondisi akun TERBARU sebelum meminta AI menganalisis.
        eq = equity()

        account_context = {
            "initial_balance": eq["initial_balance"],
            "balance": eq["balance"],
            "equity": eq.get("equity", eq["balance"]),
            "deposits": eq.get("deposits", 0),
            "withdrawals": eq.get("withdrawals", 0),
            "cashflow_net": eq.get("cashflow_net", 0),
            "net_pnl": eq["net_pnl"],
            "today_pnl": eq["today_pnl"],
            "trades": eq["trades"],
            "wins": eq["wins"],
            "losses": eq["losses"],
            "win_rate": eq["win_rate"]
        }

        # Kirim chart + konteks akun + risk pilihan user ke OpenRouter.
        result = await analyze_images(
            images,
            note,
            account_context,
            risk_pct=risk_pct
        )

        # Validasi dan sizing tetap dilakukan oleh risk.py.
        result = validate_and_size(
            result,
            eq["balance"],
            eq["today_pnl"]
        )

        saved = save_analysis(result, note)

        return {
            "id": saved["id"],
            "created_at": saved["created_at"].isoformat(),
            "result": result,
            "account_context": account_context
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(502, str(error))


@app.get("/api/analyses")
def analyses(request: Request):
    authorize(request)

    rows = get_analyses()

    for row in rows:
        row["created_at"] = row["created_at"].isoformat()

    return rows


class Trade(BaseModel):
    side: str = Field(pattern="^(BUY|SELL)$")
    entry: float | None = None
    sl: float | None = None
    tp: float | None = None
    lot: float | None = None
    pnl: float
    note: str = ""
    setup_type: str | None = Field(default=None, max_length=20)
    risk_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    analysis_id: int | None = Field(default=None, ge=1)
    request_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100
    )


@app.post("/api/journal")
def journal(request: Request, data: Trade):
    authorize(request)

    saved = add_trade(data.model_dump())

    return {
        "id": saved["id"],
        "equity": equity()
    }


@app.get("/api/journal")
def journal_list(request: Request):
    authorize(request)

    rows = get_trades()

    for row in rows:
        row["created_at"] = row["created_at"].isoformat()

    return rows


@app.delete("/api/journal/{trade_id}")
def journal_delete(request: Request, trade_id: int):
    authorize(request)

    if trade_id < 1:
        raise HTTPException(400, "ID jurnal tidak valid.")

    deleted = delete_trade(trade_id)

    if not deleted:
        raise HTTPException(
            404,
            "Jurnal tidak ditemukan atau sudah dihapus."
        )

    return {
        "deleted": True,
        "id": trade_id,
        "equity": equity()
    }


class Cashflow(BaseModel):
    flow_type: str = Field(pattern="^(DEPOSIT|WITHDRAW)$")
    amount: float = Field(gt=0, allow_inf_nan=False)
    note: str = Field(default="", max_length=500)
    request_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100
    )


@app.post("/api/cashflow")
def cashflow_create(request: Request, data: Cashflow):
    authorize(request)

    saved = add_cashflow(data.model_dump())

    return {
        "id": saved["id"],
        "equity": equity()
    }


@app.get("/api/cashflow")
def cashflow_list(request: Request):
    authorize(request)

    rows = get_cashflows()

    for row in rows:
        row["created_at"] = row["created_at"].isoformat()

    return rows


@app.delete("/api/cashflow/{cashflow_id}")
def cashflow_delete(request: Request, cashflow_id: int):
    authorize(request)

    if cashflow_id < 1:
        raise HTTPException(400, "ID cashflow tidak valid.")

    deleted = delete_cashflow(cashflow_id)

    if not deleted:
        raise HTTPException(
            404,
            "Transaksi tidak ditemukan atau sudah dihapus."
        )

    return {
        "deleted": True,
        "id": cashflow_id,
        "equity": equity()
    }


@app.get("/api/equity")
def equity_route(request: Request):
    authorize(request)
    return equity()


@app.get("/api/equity-curve")
def equity_curve_route(request: Request):
    authorize(request)
    return equity_curve()


@app.get("/api/stats/setups")
def setup_stats_route(request: Request):
    authorize(request)
    return setup_stats()

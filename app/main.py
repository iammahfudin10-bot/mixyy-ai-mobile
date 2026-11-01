import os, io
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image
from .db import init_db, save_analysis, get_analyses, add_trade, get_trades, equity
from .ai import analyze_images
from .risk import validate_and_size

app=FastAPI(title="MIXYY AI Mobile")
app.mount("/static",StaticFiles(directory="static"),name="static")

@app.on_event("startup")
def startup():
    init_db()

def authorize(request: Request):
    expected=os.getenv("APP_PASSWORD","")
    if not expected or expected=="buat-password-dashboard-yang-panjang":
        raise HTTPException(503,"APP_PASSWORD belum dikonfigurasi.")
    if request.headers.get("X-App-Password","")!=expected:
        raise HTTPException(401,"Password dashboard salah.")

@app.get("/",response_class=HTMLResponse)
def home():
    return open("static/index.html",encoding="utf-8").read()

@app.get("/manifest.webmanifest")
def manifest():
    return {"name":"MIXYY AI Trading Assistant","short_name":"MIXYY AI",
      "start_url":"/","display":"standalone","background_color":"#090d16",
      "theme_color":"#090d16","icons":[{"src":"/static/icons/icon-192.png","sizes":"192x192","type":"image/png","purpose":"any"},{"src":"/static/icons/icon-512.png","sizes":"512x512","type":"image/png","purpose":"any"}]}

@app.get("/health")
def health():
    return {"ok":True}

@app.get("/api/status")
def status(request: Request):
    authorize(request)
    return {"equity":equity(),"model":os.getenv("OPENROUTER_MODEL","not set"),
      "mode":"manual screenshot only","timezone":os.getenv("TIMEZONE","Asia/Jakarta")}

@app.post("/api/analyze")
async def analyze(request: Request, files: list[UploadFile]=File(...),
                  labels: list[str]=Form(...), note: str=Form("")):
    authorize(request)
    if not files or len(files)>4:
        raise HTTPException(400,"Upload 1 sampai 4 screenshot sekaligus.")
    if len(files)!=len(labels):
        raise HTTPException(400,"Setiap gambar harus punya label timeframe.")
    images=[]
    for f,label in zip(files,labels):
        if f.content_type not in ("image/jpeg","image/png","image/webp"):
            raise HTTPException(400,"Format gambar harus JPG, PNG, atau WEBP.")
        raw=await f.read()
        if len(raw)>8*1024*1024:
            raise HTTPException(413,"Maksimal 8 MB per gambar.")
        try:
            im=Image.open(io.BytesIO(raw)); im.verify()
        except Exception:
            raise HTTPException(400,"Ada file gambar yang tidak valid.")
        images.append((label,f.content_type,raw))
    try:
        result=await analyze_images(images,note)
        eq=equity()
        result=validate_and_size(result,eq["balance"],eq["today_pnl"])
        saved=save_analysis(result,note)
        return {"id":saved["id"],"created_at":saved["created_at"].isoformat(),"result":result}
    except Exception as e:
        raise HTTPException(502,str(e))

@app.get("/api/analyses")
def analyses(request: Request):
    authorize(request)
    rows=get_analyses()
    for r in rows: r["created_at"]=r["created_at"].isoformat()
    return rows

class Trade(BaseModel):
    side: str=Field(pattern="^(BUY|SELL)$")
    entry: float|None=None
    sl: float|None=None
    tp: float|None=None
    lot: float|None=None
    pnl: float
    note: str=""

@app.post("/api/journal")
def journal(request: Request,data: Trade):
    authorize(request)
    saved=add_trade(data.model_dump())
    return {"id":saved["id"],"equity":equity()}

@app.get("/api/journal")
def journal_list(request: Request):
    authorize(request)
    rows=get_trades()
    for r in rows: r["created_at"]=r["created_at"].isoformat()
    return rows

@app.get("/api/equity")
def equity_route(request: Request):
    authorize(request)
    return equity()

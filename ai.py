import os, base64, json, re
import httpx

SYSTEM = """
You are MIXYY, a disciplined XAUUSD chart analyst. The user uploads one or more screenshots from MT5.
Read only what is actually visible. Never invent price levels, timeframe labels, candle data, indicators, or news.
If multiple screenshots are supplied, use their timeframe labels and distinguish higher-timeframe context from entry timeframe.
Return ONLY JSON with:
decision: BUY|SELL|SKIP
setup_quality: WEAK|MODERATE|STRONG
risk_pct: 10|15|20
confidence: integer 0-100
entry: number or null
sl: number or null
tp: number or null
rr: number or null
reason: concise Indonesian explanation
confirmations: array of strings
invalidation: concise string
caution: concise string
Rules:
- Analyze H4/H1 context, M15 structure, M5 entry if those timeframes are actually provided.
- At least two independent visible confirmations are required; otherwise SKIP.
- 10% for a valid but moderate setup; 15% for clear alignment; 20% only for exceptionally clear confluence. 20% is an aggressive ceiling, not a target.
- Prefer RR 1:2, never exceed 1:3.
- For BUY require SL below entry and TP above entry. For SELL require SL above entry and TP below entry.
- If price scale, symbol, timeframe, or levels are unreadable, explain and SKIP rather than guessing.
- Never guarantee profit. Do not claim certainty. No trade is a valid decision.
- Output numbers as plain numeric values, not strings. No markdown fences.
"""

async def analyze_images(images, note):
    key=os.getenv("OPENROUTER_API_KEY")
    model=os.getenv("OPENROUTER_MODEL")
    if not key or not model:
        raise RuntimeError("OPENROUTER_API_KEY atau OPENROUTER_MODEL belum dikonfigurasi di server.")
    parts=[{"type":"text","text":
      "Analisis screenshot chart XAUUSD berikut. Urutkan gambar sesuai label timeframe yang diberikan. "
      "Jika label tidak jelas, jangan berasumsi. Catatan user: "+(note or "Tidak ada catatan.")+
      "\nBerikan JSON sesuai instruksi sistem."}]
    for label, mime, raw in images:
        encoded=base64.b64encode(raw).decode("ascii")
        parts.append({"type":"text","text":f"Screenshot timeframe: {label}"})
        parts.append({"type":"image_url","image_url":{"url":f"data:{mime};base64,{encoded}"}})
    body={"model":model,"messages":[{"role":"system","content":SYSTEM},{"role":"user","content":parts}],
          "temperature":0.15,"max_tokens":1100}
    async with httpx.AsyncClient(timeout=90) as client:
        r=await client.post("https://openrouter.ai/api/v1/chat/completions",
          headers={"Authorization":f"Bearer {key}","Content-Type":"application/json",
                   "HTTP-Referer":"https://mixyy-ai.app","X-Title":"MIXYY AI Trading Assistant"},
          json=body)
        if r.status_code>=400:
            raise RuntimeError(f"OpenRouter HTTP {r.status_code}: {r.text[:500]}")
        payload=r.json()
    text=payload["choices"][0]["message"]["content"]
    if isinstance(text,list):
        text="".join(x.get("text","") for x in text if isinstance(x,dict))
    text=re.sub(r"^```(?:json)?\s*|\s*```$","",str(text).strip(),flags=re.I)
    m=re.search(r"\{.*\}",text,re.S)
    if not m: raise RuntimeError("Jawaban AI bukan JSON yang valid.")
    return json.loads(m.group(0))

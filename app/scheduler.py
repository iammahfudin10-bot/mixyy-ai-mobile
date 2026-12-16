"""Loop latar belakang: cek sinyal aktif (SL/TP/entry) dan auto-run tim sesuai jadwal perusahaan.

Catatan hosting: kalau layanan tidur (mis. Render free), loop ini ikut berhenti. Begitu bangun,
tracker mengejar ketinggalan dari candle M1 sejak pengecekan terakhir (selama masih di jendela data provider)."""
import asyncio
import logging
import os
import time
from datetime import datetime, timezone

from . import agents, lessons, market, tracker
from . import office_db as odb

log = logging.getLogger("mixyy.scheduler")
_tasks: set = set()


async def _auto_run(cid):
    try:
        await agents.run_pipeline(cid, "auto", pause=0.8)
    except Exception as e:
        log.exception("auto-run gagal cid=%s", cid)
        odb.add_activity(cid, "execution", f"Auto-run error: {e}")
        odb.set_agent(cid, "execution", status="idle")


async def loop():
    interval = max(20, int(os.getenv("TRACK_INTERVAL_SEC", "60")))
    await asyncio.sleep(5)
    while True:
        try:
            for cid in odb.company_ids_with_active():
                try:
                    await tracker.process_company(cid)
                except Exception:
                    log.exception("tracker gagal cid=%s", cid)
            for cid in odb.companies_with_pending_lessons():
                try:
                    await lessons.finalize_pending(cid)
                except Exception:
                    log.exception("review gagal cid=%s", cid)
            if not market.is_weekend_closed():
                now = datetime.now(timezone.utc)
                for row in odb.company_ids_auto():
                    cid = row["id"]
                    last = row["last_run_at"]
                    due = last is None or (now - last).total_seconds() >= row["auto_run_min"] * 60
                    if not due or agents.active_run(cid):
                        continue
                    if any(s["status"] == "OPEN" for s in odb.get_active_signals(cid)):
                        continue
                    t = asyncio.create_task(_auto_run(cid))
                    _tasks.add(t)
                    t.add_done_callback(_tasks.discard)
        except Exception:
            log.exception("scheduler loop error")
        await asyncio.sleep(interval)

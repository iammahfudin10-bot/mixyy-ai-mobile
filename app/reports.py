"""Agen Report: rangkuman kinerja perusahaan per hari / minggu / bulan (akun virtual)."""
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import office_db as odb


def _tz():
    return ZoneInfo(os.getenv("TIMEZONE", "Asia/Jakarta"))


def period_bounds(period, now=None):
    tz = _tz()
    now = (now or datetime.now(tz)).astimezone(tz)
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        start, label = day0, "Hari ini"
        end = start + timedelta(days=1)
    elif period == "week":
        start = day0 - timedelta(days=day0.weekday())      # Senin
        end = start + timedelta(days=7)
        label = "Minggu ini"
    elif period == "month":
        start = day0.replace(day=1)
        end = (start.replace(year=start.year + 1, month=1) if start.month == 12
               else start.replace(month=start.month + 1))
        label = "Bulan ini"
    else:
        raise ValueError("Periode harus day, week, atau month.")
    return start, end, label


def _money(v):
    return f"{'+' if v >= 0 else '-'}${abs(v):.2f}"


def build_report(cid, period):
    start, end, label = period_bounds(period)
    rows = odb.closed_signals_between(cid, start, end)
    init_bal = float(odb.get_company(cid)["initial_balance"])
    bal_start = init_bal + odb.pnl_before(cid, start)

    wins = [r for r in rows if r["realized_pnl"] > 0.005]
    losses = [r for r in rows if r["realized_pnl"] < -0.005]
    be = [r for r in rows if abs(r["realized_pnl"]) <= 0.005]
    net = sum(r["realized_pnl"] for r in rows)
    gross_win = sum(r["realized_pnl"] for r in wins)
    gross_loss = -sum(r["realized_pnl"] for r in losses)
    decided = len(wins) + len(losses)

    r_vals = [(r["realized_pnl"] / r["risk_money"]) for r in rows if r["risk_money"] > 0]
    curve, bal, peak, max_dd = [{"t": start.isoformat(), "balance": round(bal_start, 2)}], bal_start, bal_start, 0.0
    for r in rows:
        bal += r["realized_pnl"]
        peak = max(peak, bal)
        max_dd = max(max_dd, peak - bal)
        curve.append({"t": r["closed_at"].isoformat(), "balance": round(bal, 2)})

    def group(key):
        agg = {}
        for r in rows:
            k = r[key] or "-"
            a = agg.setdefault(k, {"name": k, "trades": 0, "wins": 0, "net": 0.0})
            a["trades"] += 1
            a["wins"] += 1 if r["realized_pnl"] > 0.005 else 0
            a["net"] += r["realized_pnl"]
        return sorted(({**v, "net": round(v["net"], 2),
                        "win_rate": round(v["wins"] / v["trades"] * 100) if v["trades"] else 0}
                       for v in agg.values()), key=lambda x: -x["trades"])

    cnt = odb.count_between(cid, start, end)
    best = max(rows, key=lambda r: r["realized_pnl"]) if rows else None
    worst = min(rows, key=lambda r: r["realized_pnl"]) if rows else None

    def brief(r):
        return None if r is None else {"id": r["id"], "side": r["side"], "pnl": round(r["realized_pnl"], 2),
                                       "reason": r["close_reason"]}

    stats = {
        "trades": len(rows), "wins": len(wins), "losses": len(losses), "breakeven": len(be),
        "win_rate": round(len(wins) / decided * 100, 1) if decided else 0,
        "net": round(net, 2), "gross_win": round(gross_win, 2), "gross_loss": round(gross_loss, 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "net_r": round(sum(r_vals), 2) if r_vals else 0,
        "avg_win": round(gross_win / len(wins), 2) if wins else 0,
        "avg_loss": round(-gross_loss / len(losses), 2) if losses else 0,
        "balance_start": round(bal_start, 2), "balance_end": round(bal_start + net, 2),
        "return_pct": round(net / bal_start * 100, 2) if bal_start > 0 else 0,
        "max_drawdown": round(max_dd, 2),
        "signals_total": int(cnt["total"]), "signals_unfilled": int(cnt["unfilled"]), "signals_ran_away": int(cnt["ran_away"]),
        "best": brief(best), "worst": brief(worst),
    }

    # narasi deterministik (tidak mengarang angka)
    if not rows:
        extra = (f" Ada {stats['signals_total']} sinyal, belum ada yang selesai." if stats["signals_total"] else "")
        narrative = f"{label} belum ada trade yang selesai.{extra}"
    else:
        parts = [f"{label}: {len(rows)} trade selesai, {len(wins)} profit, {len(losses)} rugi, {len(be)} impas "
                 f"(win rate {stats['win_rate']}%).",
                 f"Hasil bersih {_money(net)} ({stats['return_pct']:+.2f}% dari saldo awal periode), "
                 f"saldo sekarang ${stats['balance_end']:.2f}."]
        if best and best["realized_pnl"] > 0:
            parts.append(f"Terbaik: {best['side']} #{best['id']} {_money(best['realized_pnl'])}.")
        if worst and worst["realized_pnl"] < 0:
            parts.append(f"Terburuk: {worst['side']} #{worst['id']} {_money(worst['realized_pnl'])}.")
        if stats["signals_unfilled"]:
            parts.append(f"{stats['signals_unfilled']} sinyal batal/kedaluwarsa sebelum entry kena.")
        if len(rows) < 10:
            parts.append("Sampel masih sedikit, jangan simpulkan terlalu jauh.")
        narrative = " ".join(parts)

    return {"period": period, "label": label, "start": start.isoformat(), "end": end.isoformat(),
            "stats": stats, "curve": curve, "by_setup": group("setup"), "by_side": group("side"),
            "narrative": narrative,
            "fill_calibration": [{"bucket": r["bucket"], "total": int(r["total"]), "filled": int(r["filled"]),
                                  "rate": round(int(r["filled"]) / int(r["total"]) * 100) if r["total"] else 0}
                                 for r in odb.fill_calibration(cid, start, end)],
            "trades": [{"id": r["id"], "side": r["side"], "setup": r["setup"], "pnl": round(r["realized_pnl"], 2),
                        "reason": r["close_reason"], "closed_at": r["closed_at"].isoformat()} for r in rows[-30:]]}

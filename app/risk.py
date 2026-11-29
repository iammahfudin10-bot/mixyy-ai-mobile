import os, math


def validate_and_size(result, balance, today_pnl):
    out = dict(result)
    out["symbol"] = "XAUUSD"
    out["lot"] = 0
    out["actual_risk_money"] = 0
    out["actual_risk_pct"] = 0
    if out.get("decision") not in ("BUY", "SELL"):
        out["decision"] = "SKIP"
        return out
    try:
        # Risk dipilih user di UI. Batas bawah/atas di bawah ini hanya pagar pengaman.
        min_pct = float(os.getenv("MIN_RISK_PCT", "0.1"))
        max_pct = float(os.getenv("MAX_RISK_PCT", "20"))
        default_pct = float(os.getenv("DEFAULT_RISK_PCT", "10"))
        daily_pct = float(os.getenv("MAX_DAILY_LOSS_PCT", "20"))
        contract = float(os.getenv("XAU_CONTRACT_SIZE", "100"))
        min_lot = float(os.getenv("XAU_MIN_LOT", "0.01"))
        step = float(os.getenv("XAU_LOT_STEP", "0.01"))
        min_rr = float(os.getenv("MIN_RR", "2"))
        max_rr = float(os.getenv("MAX_RR", "0"))  # 0 = tanpa batas atas
        bal = float(balance)

        # Daily loss guard based on journaled realized P/L only.
        day_open = max(bal - float(today_pnl), 0)
        daily_limit = day_open * daily_pct / 100
        out["daily_loss_limit_money"] = round(daily_limit, 2)
        out["today_realized_pnl"] = round(float(today_pnl), 2)
        if daily_limit > 0 and float(today_pnl) <= -daily_limit:
            raise ValueError("Batas rugi harian tercapai berdasarkan P/L yang dicatat.")

        # risk_pct dari user (sudah diteruskan lewat ai.py). Nilai bebas, bukan hanya 10/15/20.
        try:
            pct = float(out.get("risk_pct", default_pct))
        except (TypeError, ValueError):
            pct = default_pct
        if not math.isfinite(pct) or pct <= 0:
            pct = default_pct
        pct = min(max(pct, min_pct), max_pct)

        entry = float(out["entry"]); sl = float(out["sl"]); tp = float(out["tp"])
        side = out["decision"]
        valid = (sl < entry < tp) if side == "BUY" else (tp < entry < sl)
        if not valid:
            raise ValueError("Posisi Entry/SL/TP tidak valid.")

        distance = abs(entry - sl)
        if distance <= 0:
            raise ValueError("Parameter sizing tidak valid.")
        rr = abs(tp - entry) / distance
        if rr < min_rr - 1e-9:
            raise ValueError(f"RR minimal 1:{min_rr:g}.")
        if max_rr > 0 and rr > max_rr + 1e-4:
            raise ValueError(f"RR maksimal 1:{max_rr:g}.")

        if bal <= 0 or contract <= 0 or step <= 0:
            raise ValueError("Parameter sizing tidak valid.")

        budget = bal * pct / 100
        raw = budget / (distance * contract)
        lot = round(math.floor((raw + 1e-12) / step) * step, 8)
        if lot < min_lot:
            raise ValueError("Lot minimum broker melebihi anggaran risiko. SKIP.")
        actual = distance * contract * lot
        actual_pct = actual / bal * 100
        if actual_pct > pct + 1e-6 or actual_pct > max_pct + 1e-6:
            raise ValueError("Risiko aktual setelah pembulatan lot melewati batas. SKIP.")

        out.update({
            "risk_pct": pct,
            "risk_budget": round(budget, 2),
            "lot": lot,
            "actual_risk_money": round(actual, 2),
            "actual_risk_pct": round(actual_pct, 2),
            "rr": round(rr, 2),
            "sl_distance": round(distance, 2),
            "lot_assumption": f"contract={contract}; min_lot={min_lot}; step={step}"
        })
    except Exception as e:
        out.update({
            "decision": "SKIP",
            "lot": 0,
            "risk_budget": 0,
            "actual_risk_money": 0,
            "actual_risk_pct": 0,
            "risk_guard_reason": str(e)
        })
    return out

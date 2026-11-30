import os
import math


def validate_and_size(result, balance, today_pnl):
    """
    Tidak pernah menolak signal karena equity/risk.
    Hanya menghitung saran lot + peringatan.
    """
    out = dict(result)
    out["symbol"] = "XAUUSD"
    out["lot"] = 0
    out["actual_risk_money"] = 0
    out["actual_risk_pct"] = 0
    warnings = list(out.get("warnings") or [])

    if out.get("decision") not in ("BUY", "SELL"):
        out["decision"] = "SKIP"
        out["warnings"] = warnings
        return out

    try:
        contract = float(os.getenv("XAU_CONTRACT_SIZE", "100"))
        min_lot = float(os.getenv("XAU_MIN_LOT", "0.01"))
        step = float(os.getenv("XAU_LOT_STEP", "0.01"))
        pct = float(os.getenv("DEFAULT_RISK_PCT", "2"))
        max_lot = float(os.getenv("XAU_MAX_LOT", "0"))  # 0 = tanpa batas
        bal = float(balance)

        entry = float(out["entry"])
        sl = float(out["sl"])
        distance = abs(entry - sl)
        if distance <= 0:
            raise ValueError("Jarak SL nol.")

        out["sl_distance"] = round(distance, 2)
        out["risk_pct"] = pct

        if out.get("rr") is None:
            tp = float(out["tp"])
            out["rr"] = round(abs(tp - entry) / distance, 2)

        if bal > 0 and contract > 0 and step > 0:
            budget = bal * pct / 100
            raw = budget / (distance * contract)
            lot = math.floor((raw + 1e-12) / step) * step
            if lot < min_lot:
                lot = min_lot
                warnings.append(
                    f"Lot minimum {min_lot:g} membuat risiko lebih besar dari {pct:g}% balance. "
                    "Signal tetap ditampilkan, putuskan sendiri."
                )
            if max_lot > 0:
                lot = min(lot, max_lot)
            lot = round(lot, 8)
            actual = distance * contract * lot
            out["lot"] = lot
            out["risk_budget"] = round(budget, 2)
            out["actual_risk_money"] = round(actual, 2)
            out["actual_risk_pct"] = round(actual / bal * 100, 2)
            out["lot_assumption"] = f"contract={contract:g}; min_lot={min_lot:g}; step={step:g}"
        else:
            warnings.append("Balance nol/negatif, saran lot tidak dihitung.")

        try:
            if float(today_pnl) < 0:
                warnings.append(f"P/L hari ini {float(today_pnl):.2f} USD (info saja).")
        except (TypeError, ValueError):
            pass

    except Exception as e:
        warnings.append(f"Sizing tidak dihitung: {e}")

    out["warnings"] = warnings
    return out

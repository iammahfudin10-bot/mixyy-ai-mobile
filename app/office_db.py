"""Lapisan database untuk fitur Kantor AI (user, perusahaan, agen, sinyal, laporan).
Tabel lama (journal, cashflow, analyses) tidak disentuh, jadi mode /classic tetap jalan."""
import json
import os
from datetime import datetime, timedelta, timezone

from .db import connect

ROLES = ("technical", "fundamental", "execution", "report", "review")

DEFAULT_AGENTS = {
    "technical": ("Tara", "#4cc2a3"),
    "fundamental": ("Faris", "#6aa9ff"),
    "execution": ("Eko", "#d8b45c"),
    "report": ("Rina", "#c38bff"),
    "review": ("Lina", "#ff8f6b"),
}

COMPANY_FIELDS = {
    "name", "risk_pct", "style", "auto_run_min", "pending_expiry_min", "min_confidence",
    "news_blackout_min", "be_after_tp1", "trail_after_tp2", "learn_enabled", "learn_cap", "entry_style", "max_dist_atr", "pd_mode", "min_fill_pct",
}
SIGNAL_FIELDS = {
    "status", "stage", "remaining", "realized_pnl", "sl", "opened_at", "closed_at", "close_reason",
    "last_checked_ts", "popup_dismissed", "expires_at", "entry", "mfe",
}


def init_office_db():
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id BIGSERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            pw_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS companies (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            initial_balance DOUBLE PRECISION NOT NULL DEFAULT 10,
            risk_pct DOUBLE PRECISION NOT NULL DEFAULT 10,
            style TEXT NOT NULL DEFAULT 'scalping',
            auto_run_min INT NOT NULL DEFAULT 0,
            pending_expiry_min INT NOT NULL DEFAULT 90,
            min_confidence INT NOT NULL DEFAULT 60,
            news_blackout_min INT NOT NULL DEFAULT 30,
            be_after_tp1 BOOLEAN NOT NULL DEFAULT TRUE,
            trail_after_tp2 BOOLEAN NOT NULL DEFAULT TRUE,
            tp_split JSONB NOT NULL DEFAULT '[0.4,0.3,0.3]',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_run_at TIMESTAMPTZ,
            last_run_summary TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS agents (
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'idle',
            bubble TEXT,
            bubble_at TIMESTAMPTZ,
            detail JSONB,
            PRIMARY KEY (company_id, role)
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS signals (
            id BIGSERIAL PRIMARY KEY,
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            side TEXT NOT NULL,
            status TEXT NOT NULL,
            order_mode TEXT,
            setup TEXT,
            confidence INT,
            entry DOUBLE PRECISION NOT NULL,
            entry_low DOUBLE PRECISION,
            entry_high DOUBLE PRECISION,
            sl DOUBLE PRECISION NOT NULL,
            sl_initial DOUBLE PRECISION NOT NULL,
            tp1 DOUBLE PRECISION NOT NULL,
            tp2 DOUBLE PRECISION NOT NULL,
            tp3 DOUBLE PRECISION NOT NULL,
            lot DOUBLE PRECISION NOT NULL DEFAULT 0,
            risk_money DOUBLE PRECISION NOT NULL DEFAULT 0,
            split JSONB NOT NULL DEFAULT '[0.4,0.3,0.3]',
            stage INT NOT NULL DEFAULT 0,
            remaining DOUBLE PRECISION NOT NULL DEFAULT 1,
            realized_pnl DOUBLE PRECISION NOT NULL DEFAULT 0,
            expires_at TIMESTAMPTZ,
            opened_at TIMESTAMPTZ,
            closed_at TIMESTAMPTZ,
            close_reason TEXT,
            last_checked_ts BIGINT NOT NULL,
            popup_dismissed BOOLEAN NOT NULL DEFAULT FALSE,
            plan JSONB
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS signals_company_idx ON signals(company_id, id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS signals_active_idx ON signals(status) WHERE status IN ('PENDING','OPEN')")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS signal_events (
            id BIGSERIAL PRIMARY KEY,
            signal_id BIGINT NOT NULL REFERENCES signals(id) ON DELETE CASCADE,
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            ts TIMESTAMPTZ NOT NULL DEFAULT now(),
            kind TEXT NOT NULL,
            price DOUBLE PRECISION,
            pnl DOUBLE PRECISION NOT NULL DEFAULT 0,
            note TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id BIGSERIAL PRIMARY KEY,
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            ts TIMESTAMPTZ NOT NULL DEFAULT now(),
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT,
            signal_id BIGINT,
            seen BOOLEAN NOT NULL DEFAULT FALSE
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS activity (
            id BIGSERIAL PRIMARY KEY,
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            ts TIMESTAMPTZ NOT NULL DEFAULT now(),
            role TEXT,
            text TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS activity_company_idx ON activity(company_id, id DESC)")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS kv_cache (
            key TEXT PRIMARY KEY,
            value JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        # ---- migrasi: fitur belajar dari SL ----
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS learn_enabled BOOLEAN NOT NULL DEFAULT TRUE")
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS learn_cap INT NOT NULL DEFAULT 8")
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS entry_style TEXT NOT NULL DEFAULT 'balanced'")
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS max_dist_atr DOUBLE PRECISION NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS pd_mode TEXT NOT NULL DEFAULT 'soft'")
        conn.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS min_fill_pct INT NOT NULL DEFAULT 55")
        conn.execute("ALTER TABLE signals ADD COLUMN IF NOT EXISTS inv_price DOUBLE PRECISION")
        conn.execute("ALTER TABLE signals ADD COLUMN IF NOT EXISTS features JSONB")
        conn.execute("ALTER TABLE signals ADD COLUMN IF NOT EXISTS mfe DOUBLE PRECISION")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS lessons (
            id BIGSERIAL PRIMARY KEY,
            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            signal_id BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            sl_ts BIGINT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            tags JSONB NOT NULL DEFAULT '[]',
            diagnosis TEXT,
            detail JSONB,
            active BOOLEAN NOT NULL DEFAULT TRUE
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS lessons_company_idx ON lessons(company_id, id DESC)")
        conn.commit()


# ---------------------------------------------------------------- user & sesi
def create_user(username, pw_hash):
    with connect() as conn:
        row = conn.execute(
            "INSERT INTO users(username,pw_hash) VALUES (%s,%s) ON CONFLICT (username) DO NOTHING RETURNING id",
            (username, pw_hash)).fetchone()
        conn.commit()
        return row["id"] if row else None


def get_user_by_name(username):
    with connect() as conn:
        return conn.execute("SELECT * FROM users WHERE username=%s", (username,)).fetchone()


def create_session(token_hash, user_id, days=30):
    exp = datetime.now(timezone.utc) + timedelta(days=days)
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (%s,%s,%s)",
                     (token_hash, user_id, exp))
        conn.commit()


def get_session_user(token_hash):
    with connect() as conn:
        return conn.execute("""
            SELECT u.id, u.username FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at > now()""", (token_hash,)).fetchone()


def delete_session(token_hash):
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=%s", (token_hash,))
        conn.commit()


# ---------------------------------------------------------------- perusahaan & agen
def create_company(user_id, name, initial_balance, style="scalping", risk_pct=10.0):
    expiry = 90 if style == "scalping" else 360
    with connect() as conn:
        row = conn.execute("""
            INSERT INTO companies(user_id,name,initial_balance,style,risk_pct,pending_expiry_min)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                           (user_id, name, initial_balance, style, risk_pct, expiry)).fetchone()
        cid = row["id"]
        for role, (nm, color) in DEFAULT_AGENTS.items():
            conn.execute("INSERT INTO agents(company_id,role,name,color) VALUES (%s,%s,%s,%s)",
                         (cid, role, nm, color))
        conn.commit()
        return cid


def get_company_by_user(user_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM companies WHERE user_id=%s", (user_id,)).fetchone()


def get_company(cid):
    with connect() as conn:
        return conn.execute("SELECT * FROM companies WHERE id=%s", (cid,)).fetchone()


def update_company(cid, fields):
    sets, vals = [], []
    for k, v in fields.items():
        if k == "tp_split":
            sets.append("tp_split=%s::jsonb")
            vals.append(json.dumps(v))
        elif k in COMPANY_FIELDS:
            sets.append(f"{k}=%s")
            vals.append(v)
    if not sets:
        return
    vals.append(cid)
    with connect() as conn:
        conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=%s", vals)
        conn.commit()


def touch_run(cid, summary):
    with connect() as conn:
        conn.execute("UPDATE companies SET last_run_at=now(), last_run_summary=%s WHERE id=%s", (summary, cid))
        conn.commit()


def get_agents(cid):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM agents WHERE company_id=%s ORDER BY role", (cid,)).fetchall()
        have = {r["role"] for r in rows}
        if have != set(ROLES):                      # perusahaan lama: tambahkan karyawan baru (mis. Review)
            for role, (nm, color) in DEFAULT_AGENTS.items():
                if role not in have:
                    conn.execute("INSERT INTO agents(company_id,role,name,color) VALUES (%s,%s,%s,%s) "
                                 "ON CONFLICT DO NOTHING", (cid, role, nm, color))
            conn.commit()
            rows = conn.execute("SELECT * FROM agents WHERE company_id=%s ORDER BY role", (cid,)).fetchall()
        return rows


def rename_agent(cid, role, name=None, color=None):
    with connect() as conn:
        if name:
            conn.execute("UPDATE agents SET name=%s WHERE company_id=%s AND role=%s", (name, cid, role))
        if color:
            conn.execute("UPDATE agents SET color=%s WHERE company_id=%s AND role=%s", (color, cid, role))
        conn.commit()


def set_agent(cid, role, status=None, bubble=None, detail=None, clear_bubble=False):
    sets, vals = [], []
    if status is not None:
        sets.append("status=%s"); vals.append(status)
    if bubble is not None:
        sets.append("bubble=%s"); vals.append(bubble)
        sets.append("bubble_at=now()")
    elif clear_bubble:
        sets.append("bubble=NULL"); sets.append("bubble_at=NULL")
    if detail is not None:
        sets.append("detail=%s::jsonb"); vals.append(json.dumps(detail, default=str))
    if not sets:
        return
    vals += [cid, role]
    with connect() as conn:
        conn.execute(f"UPDATE agents SET {', '.join(sets)} WHERE company_id=%s AND role=%s", vals)
        conn.commit()


def add_activity(cid, role, text):
    with connect() as conn:
        conn.execute("INSERT INTO activity(company_id,role,text) VALUES (%s,%s,%s)", (cid, role, text))
        conn.execute("""DELETE FROM activity WHERE company_id=%s AND id < (
                        SELECT COALESCE(MIN(id),0) FROM (
                            SELECT id FROM activity WHERE company_id=%s ORDER BY id DESC LIMIT 200) t)""",
                     (cid, cid))
        conn.commit()


def get_activity(cid, limit=40):
    with connect() as conn:
        return conn.execute(
            "SELECT id,ts,role,text FROM activity WHERE company_id=%s ORDER BY id DESC LIMIT %s",
            (cid, limit)).fetchall()


# ---------------------------------------------------------------- sinyal
def insert_signal(d):
    with connect() as conn:
        row = conn.execute("""
            INSERT INTO signals(company_id,side,status,order_mode,setup,confidence,entry,entry_low,entry_high,
                sl,sl_initial,tp1,tp2,tp3,lot,risk_money,split,expires_at,opened_at,last_checked_ts,plan,features,inv_price)
            VALUES (%(company_id)s,%(side)s,%(status)s,%(order_mode)s,%(setup)s,%(confidence)s,%(entry)s,
                %(entry_low)s,%(entry_high)s,%(sl)s,%(sl)s,%(tp1)s,%(tp2)s,%(tp3)s,%(lot)s,%(risk_money)s,
                %(split)s::jsonb,%(expires_at)s,%(opened_at)s,%(last_checked_ts)s,%(plan)s::jsonb,%(features)s::jsonb,%(inv_price)s)
            RETURNING id""",
                           {**d, "split": json.dumps(d["split"]), "plan": json.dumps(d.get("plan"), default=str),
                            "features": json.dumps(d.get("features")), "inv_price": d.get("inv_price")}
                           ).fetchone()
        conn.commit()
        return row["id"]


def get_signal(sid, cid=None):
    with connect() as conn:
        if cid is None:
            return conn.execute("SELECT * FROM signals WHERE id=%s", (sid,)).fetchone()
        return conn.execute("SELECT * FROM signals WHERE id=%s AND company_id=%s", (sid, cid)).fetchone()


def get_active_signals(cid):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM signals WHERE company_id=%s AND status IN ('PENDING','OPEN') ORDER BY id", (cid,)
        ).fetchall()


def company_ids_with_active():
    with connect() as conn:
        return [r["company_id"] for r in conn.execute(
            "SELECT DISTINCT company_id FROM signals WHERE status IN ('PENDING','OPEN')").fetchall()]


def company_ids_auto():
    with connect() as conn:
        return conn.execute(
            "SELECT id,auto_run_min,last_run_at FROM companies WHERE auto_run_min > 0").fetchall()


def update_signal(sid, fields):
    sets, vals = [], []
    for k, v in fields.items():
        if k in SIGNAL_FIELDS:
            sets.append(f"{k}=%s")
            vals.append(v)
    if not sets:
        return
    vals.append(sid)
    with connect() as conn:
        conn.execute(f"UPDATE signals SET {', '.join(sets)} WHERE id=%s", vals)
        conn.commit()


def list_signals(cid, limit=40):
    with connect() as conn:
        return conn.execute("SELECT * FROM signals WHERE company_id=%s ORDER BY id DESC LIMIT %s",
                            (cid, limit)).fetchall()


def add_event(sid, cid, kind, price=None, pnl=0.0, note=""):
    with connect() as conn:
        conn.execute("INSERT INTO signal_events(signal_id,company_id,kind,price,pnl,note) VALUES (%s,%s,%s,%s,%s,%s)",
                     (sid, cid, kind, price, pnl, note))
        conn.commit()


def get_events(sid):
    with connect() as conn:
        return conn.execute("SELECT * FROM signal_events WHERE signal_id=%s ORDER BY id", (sid,)).fetchall()


def add_notification(cid, kind, title, body="", signal_id=None):
    with connect() as conn:
        conn.execute("INSERT INTO notifications(company_id,kind,title,body,signal_id) VALUES (%s,%s,%s,%s,%s)",
                     (cid, kind, title, body, signal_id))
        conn.commit()


def get_unseen(cid, limit=20):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM notifications WHERE company_id=%s AND NOT seen ORDER BY id LIMIT %s", (cid, limit)
        ).fetchall()


def mark_seen(cid, ids):
    if not ids:
        return
    with connect() as conn:
        conn.execute("UPDATE notifications SET seen=TRUE WHERE company_id=%s AND id = ANY(%s)", (cid, list(ids)))
        conn.commit()


def balance(cid):
    with connect() as conn:
        row = conn.execute("""
            SELECT c.initial_balance + COALESCE((SELECT SUM(realized_pnl) FROM signals WHERE company_id=c.id),0) AS bal,
                   c.initial_balance AS init
            FROM companies c WHERE c.id=%s""", (cid,)).fetchone()
    return float(row["bal"]), float(row["init"])


def reset_company(cid, initial_balance):
    with connect() as conn:
        conn.execute("DELETE FROM signals WHERE company_id=%s", (cid,))
        conn.execute("DELETE FROM notifications WHERE company_id=%s", (cid,))
        conn.execute("DELETE FROM lessons WHERE company_id=%s", (cid,))
        conn.execute("DELETE FROM activity WHERE company_id=%s", (cid,))
        conn.execute("UPDATE companies SET initial_balance=%s, last_run_at=NULL, last_run_summary=NULL WHERE id=%s",
                     (initial_balance, cid))
        conn.execute("UPDATE agents SET status='idle', bubble=NULL, bubble_at=NULL, detail=NULL WHERE company_id=%s",
                     (cid,))
        conn.commit()


def closed_signals_between(cid, start, end):
    with connect() as conn:
        return conn.execute("""
            SELECT * FROM signals
            WHERE company_id=%s AND closed_at >= %s AND closed_at < %s AND opened_at IS NOT NULL
            ORDER BY closed_at""", (cid, start, end)).fetchall()


def pnl_before(cid, ts):
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(realized_pnl),0) s FROM signals WHERE company_id=%s AND closed_at < %s",
            (cid, ts)).fetchone()
    return float(row["s"])


def count_between(cid, start, end):
    with connect() as conn:
        return conn.execute("""
            SELECT COUNT(*) total,
                   COUNT(*) FILTER (WHERE status IN ('EXPIRED','CANCELLED','REPLACED') AND opened_at IS NULL) unfilled,
                   COUNT(*) FILTER (WHERE close_reason='RAN_AWAY') ran_away
            FROM signals WHERE company_id=%s AND created_at >= %s AND created_at < %s""",
                            (cid, start, end)).fetchone()


# ---------------------------------------------------------------- cache global
def kv_get(key, max_age_sec=None):
    with connect() as conn:
        row = conn.execute("SELECT value, updated_at, EXTRACT(EPOCH FROM (now()-updated_at)) AS age "
                           "FROM kv_cache WHERE key=%s", (key,)).fetchone()
    if not row:
        return None
    if max_age_sec is not None and float(row["age"]) > max_age_sec:
        return None
    return row["value"]


def kv_set(key, value):
    with connect() as conn:
        conn.execute("""INSERT INTO kv_cache(key,value) VALUES (%s,%s::jsonb)
                        ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""",
                     (key, json.dumps(value, default=str)))
        conn.commit()


# ---------------------------------------------------------------- ringkasan cepat untuk state UI
def pnl_since(cid, start):
    with connect() as conn:
        row = conn.execute("SELECT COALESCE(SUM(pnl),0) s FROM signal_events WHERE company_id=%s AND ts >= %s",
                           (cid, start)).fetchone()
    return float(row["s"])


def overall_stats(cid):
    with connect() as conn:
        row = conn.execute("""
            SELECT COUNT(*) FILTER (WHERE status='CLOSED' AND opened_at IS NOT NULL) trades,
                   COUNT(*) FILTER (WHERE status='CLOSED' AND realized_pnl > 0.005) wins,
                   COUNT(*) FILTER (WHERE status='CLOSED' AND realized_pnl < -0.005) losses
            FROM signals WHERE company_id=%s""", (cid,)).fetchone()
    t, w, l = int(row["trades"]), int(row["wins"]), int(row["losses"])
    return {"trades": t, "wins": w, "losses": l, "win_rate": round(w / (w + l) * 100, 1) if (w + l) else 0}


# ---------------------------------------------------------------- pelajaran (agen Review)
def insert_lesson(cid, signal_id, sl_ts, tags, diagnosis, detail):
    with connect() as conn:
        row = conn.execute("""INSERT INTO lessons(company_id,signal_id,sl_ts,tags,diagnosis,detail)
                              VALUES (%s,%s,%s,%s::jsonb,%s,%s::jsonb) RETURNING id""",
                           (cid, signal_id, sl_ts, json.dumps(tags), diagnosis, json.dumps(detail, default=str))).fetchone()
        conn.commit()
        return row["id"]


def lesson_for_signal(signal_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM lessons WHERE signal_id=%s", (signal_id,)).fetchone()


def update_lesson(lid, cid, **f):
    sets, vals = [], []
    for k in ("status", "tags", "diagnosis", "detail", "active"):
        if k in f:
            if k in ("tags", "detail"):
                sets.append(f"{k}=%s::jsonb"); vals.append(json.dumps(f[k], default=str))
            else:
                sets.append(f"{k}=%s"); vals.append(f[k])
    if not sets:
        return
    vals += [lid, cid]
    with connect() as conn:
        conn.execute(f"UPDATE lessons SET {', '.join(sets)} WHERE id=%s AND company_id=%s", vals)
        conn.commit()


def get_lessons(cid, limit=30):
    with connect() as conn:
        return conn.execute("SELECT * FROM lessons WHERE company_id=%s ORDER BY id DESC LIMIT %s", (cid, limit)).fetchall()


def pending_lessons(cid=None):
    with connect() as conn:
        if cid is None:
            return conn.execute("SELECT * FROM lessons WHERE status='pending'").fetchall()
        return conn.execute("SELECT * FROM lessons WHERE status='pending' AND company_id=%s", (cid,)).fetchall()


def companies_with_pending_lessons():
    with connect() as conn:
        return [r["company_id"] for r in conn.execute("SELECT DISTINCT company_id FROM lessons WHERE status='pending'").fetchall()]


def learning_rows(cid, days):
    """Trade selesai (ada fitur) untuk statistik belajar. Pelajaran yang dimatikan user tidak ikut dihitung."""
    with connect() as conn:
        return conn.execute("""
            SELECT s.id, s.features, s.realized_pnl, s.closed_at,
                   EXTRACT(EPOCH FROM (now() - s.closed_at))/86400.0 AS age_days
            FROM signals s
            WHERE s.company_id=%s AND s.status='CLOSED' AND s.opened_at IS NOT NULL AND s.features IS NOT NULL
              AND s.closed_at > now() - (%s || ' days')::interval
              AND NOT EXISTS (SELECT 1 FROM lessons l WHERE l.signal_id=s.id AND NOT l.active)""",
                            (cid, str(int(days)))).fetchall()


def fill_calibration(cid, start, end):
    """Peluang kena yang diperkirakan vs kenyataan (sinyal yang sudah selesai: kena entry atau tidak)."""
    with connect() as conn:
        return conn.execute("""
            SELECT features->>'pfill' AS bucket, COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE opened_at IS NOT NULL) AS filled
            FROM signals
            WHERE company_id=%s AND created_at >= %s AND created_at < %s
              AND features IS NOT NULL AND features->>'pfill' IS NOT NULL AND status NOT IN ('PENDING')
            GROUP BY 1 ORDER BY 1""", (cid, start, end)).fetchall()

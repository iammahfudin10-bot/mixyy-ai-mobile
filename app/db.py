
import os
import psycopg
from psycopg.rows import dict_row

def connect():
    url = os.getenv("DATABASE_URL", "")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if not url:
        raise RuntimeError("DATABASE_URL belum dikonfigurasi.")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=10)

def init_db():
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS analyses (
            id BIGSERIAL PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            decision TEXT NOT NULL,
            result JSONB NOT NULL,
            note TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS journal (
            id BIGSERIAL PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            side TEXT NOT NULL,
            entry DOUBLE PRECISION,
            sl DOUBLE PRECISION,
            tp DOUBLE PRECISION,
            lot DOUBLE PRECISION,
            pnl DOUBLE PRECISION NOT NULL,
            note TEXT
        )""")
        conn.execute("""
            ALTER TABLE journal
            ADD COLUMN IF NOT EXISTS request_id TEXT
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS journal_request_id_unique
            ON journal(request_id)
        """)
        conn.commit()

def save_analysis(result, note=""):
    import json
    with connect() as conn:
        row = conn.execute(
            """INSERT INTO analyses(decision,result,note)
               VALUES (%s,%s::jsonb,%s) RETURNING id,created_at""",
            (result.get("decision","SKIP"), json.dumps(result), note)
        ).fetchone()
        conn.commit()
        return row

def get_analyses(limit=30):
    with connect() as conn:
        return conn.execute(
            "SELECT id,created_at,decision,result,note FROM analyses ORDER BY id DESC LIMIT %s",
            (limit,)
        ).fetchall()

def add_trade(data):
    with connect() as conn:
        request_id = data.get("request_id")
        if request_id:
            row = conn.execute("""
                INSERT INTO journal(side,entry,sl,tp,lot,pnl,note,request_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (request_id) DO UPDATE
                SET request_id = EXCLUDED.request_id
                RETURNING id,created_at
            """, (
                data["side"], data.get("entry"), data.get("sl"),
                data.get("tp"), data.get("lot"), float(data["pnl"]),
                data.get("note",""), request_id
            )).fetchone()
        else:
            row = conn.execute("""
                INSERT INTO journal(side,entry,sl,tp,lot,pnl,note)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                RETURNING id,created_at
            """, (
                data["side"], data.get("entry"), data.get("sl"),
                data.get("tp"), data.get("lot"), float(data["pnl"]),
                data.get("note","")
            )).fetchone()
        conn.commit()
        return row

def get_trades(limit=50):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM journal ORDER BY id DESC LIMIT %s",
            (limit,)
        ).fetchall()

def delete_trade(trade_id):
    with connect() as conn:
        row = conn.execute(
            "DELETE FROM journal WHERE id=%s RETURNING id",
            (trade_id,)
        ).fetchone()
        conn.commit()
        return row is not None

def equity():
    initial=float(os.getenv("ACCOUNT_BALANCE","10"))
    tz=os.getenv("TIMEZONE","Asia/Jakarta")
    with connect() as conn:
        row=conn.execute("""
          SELECT COALESCE(SUM(pnl),0) net, COUNT(*) trades,
          COUNT(*) FILTER (WHERE pnl>0) wins,
          COUNT(*) FILTER (WHERE pnl<0) losses,
          COALESCE(SUM(pnl) FILTER (
            WHERE (created_at AT TIME ZONE %s)::date=(now() AT TIME ZONE %s)::date
          ),0) today_pnl
          FROM journal
        """,(tz,tz)).fetchone()
    net=float(row["net"])
    n=int(row["trades"])
    wins=int(row["wins"])
    return {
      "initial_balance":initial,
      "balance":round(initial+net,2),
      "net_pnl":round(net,2),
      "trades":n,
      "wins":wins,
      "losses":int(row["losses"]),
      "win_rate":round(wins/n*100,2) if n else 0,
      "today_pnl":round(float(row["today_pnl"]),2)
    }

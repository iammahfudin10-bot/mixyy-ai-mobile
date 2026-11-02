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

        # Tabel deposit dan withdraw terpisah dari jurnal trading.
        conn.execute("""
        CREATE TABLE IF NOT EXISTS cashflow (
            id BIGSERIAL PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            flow_type TEXT NOT NULL
                CHECK (flow_type IN ('DEPOSIT', 'WITHDRAW')),
            amount DOUBLE PRECISION NOT NULL CHECK (amount > 0),
            note TEXT,
            request_id TEXT
        )""")

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS cashflow_request_id_unique
            ON cashflow(request_id)
        """)

        conn.commit()


def save_analysis(result, note=""):
    import json
    with connect() as conn:
        row = conn.execute(
            """INSERT INTO analyses(decision,result,note)
               VALUES (%s,%s::jsonb,%s) RETURNING id,created_at""",
            (result.get("decision", "SKIP"), json.dumps(result), note)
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
                data.get("note", ""), request_id
            )).fetchone()
        else:
            row = conn.execute("""
                INSERT INTO journal(side,entry,sl,tp,lot,pnl,note)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                RETURNING id,created_at
            """, (
                data["side"], data.get("entry"), data.get("sl"),
                data.get("tp"), data.get("lot"), float(data["pnl"]),
                data.get("note", "")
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


def add_cashflow(data):
    flow_type = str(data["flow_type"]).upper()
    amount = float(data["amount"])

    if flow_type not in ("DEPOSIT", "WITHDRAW"):
        raise ValueError("Jenis transaksi tidak valid.")

    if amount <= 0:
        raise ValueError("Nominal harus lebih besar dari nol.")

    with connect() as conn:
        request_id = data.get("request_id")

        if request_id:
            row = conn.execute("""
                INSERT INTO cashflow(flow_type,amount,note,request_id)
                VALUES (%s,%s,%s,%s)
                ON CONFLICT (request_id) DO UPDATE
                SET request_id = EXCLUDED.request_id
                RETURNING id,created_at
            """, (
                flow_type, amount, data.get("note", ""), request_id
            )).fetchone()
        else:
            row = conn.execute("""
                INSERT INTO cashflow(flow_type,amount,note)
                VALUES (%s,%s,%s)
                RETURNING id,created_at
            """, (
                flow_type, amount, data.get("note", "")
            )).fetchone()

        conn.commit()
        return row


def get_cashflows(limit=100):
    with connect() as conn:
        return conn.execute(
            """SELECT id,created_at,flow_type,amount,note
               FROM cashflow ORDER BY id DESC LIMIT %s""",
            (limit,)
        ).fetchall()


def delete_cashflow(cashflow_id):
    with connect() as conn:
        row = conn.execute(
            "DELETE FROM cashflow WHERE id=%s RETURNING id",
            (cashflow_id,)
        ).fetchone()
        conn.commit()
        return row is not None


def equity():
    initial = float(os.getenv("ACCOUNT_BALANCE", "10"))
    tz = os.getenv("TIMEZONE", "Asia/Jakarta")

    with connect() as conn:
        trade_row = conn.execute("""
            SELECT
                COALESCE(SUM(pnl),0) net,
                COUNT(*) trades,
                COUNT(*) FILTER (WHERE pnl>0) wins,
                COUNT(*) FILTER (WHERE pnl<0) losses,
                COALESCE(SUM(pnl) FILTER (
                    WHERE (created_at AT TIME ZONE %s)::date =
                          (now() AT TIME ZONE %s)::date
                ),0) today_pnl
            FROM journal
        """, (tz, tz)).fetchone()

        cash_row = conn.execute("""
            SELECT
                COALESCE(SUM(amount) FILTER (
                    WHERE flow_type='DEPOSIT'
                ),0) deposits,
                COALESCE(SUM(amount) FILTER (
                    WHERE flow_type='WITHDRAW'
                ),0) withdrawals
            FROM cashflow
        """).fetchone()

    net = float(trade_row["net"])
    deposits = float(cash_row["deposits"])
    withdrawals = float(cash_row["withdrawals"])

    n = int(trade_row["trades"])
    wins = int(trade_row["wins"])

    cashflow_net = deposits - withdrawals
    balance = initial + cashflow_net + net

    return {
        "initial_balance": round(initial, 2),
        "balance": round(balance, 2),
        "equity": round(balance, 2),
        "net_pnl": round(net, 2),
        "deposits": round(deposits, 2),
        "withdrawals": round(withdrawals, 2),
        "cashflow_net": round(cashflow_net, 2),
        "trades": n,
        "wins": wins,
        "losses": int(trade_row["losses"]),
        "win_rate": round(wins / n * 100, 2) if n else 0,
        "today_pnl": round(float(trade_row["today_pnl"]), 2)
    }

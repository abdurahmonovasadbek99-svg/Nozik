"""
Signal Evaluator — Pump/Dump signallari (tf='pump') uchun jadval va baholash.
"""
from __future__ import annotations

import logging
import time
from typing import List, Optional

import config as C
from engine import db, sim

logger = logging.getLogger("nozik.evaluator")


def init_db():
    try:
        _init()
    except Exception as e:
        if db.BACKEND == "postgres":
            db.fallback_to_sqlite(str(e))
            _init()
        else:
            raise


def _init():
    with db.tx() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS signals (
                id {db.id_column()},
                symbol TEXT NOT NULL,
                tf TEXT NOT NULL,
                side TEXT NOT NULL,
                score DOUBLE PRECISION NOT NULL,
                entry DOUBLE PRECISION NOT NULL,
                sl DOUBLE PRECISION NOT NULL,
                tp1 DOUBLE PRECISION NOT NULL,
                tp2 DOUBLE PRECISION NOT NULL,
                tp3 DOUBLE PRECISION,
                rr1 DOUBLE PRECISION NOT NULL,
                rr2 DOUBLE PRECISION NOT NULL,
                sent_ts BIGINT NOT NULL,
                checked_ts BIGINT NOT NULL,
                candles_n INTEGER DEFAULT 0,
                tp1_hit INTEGER DEFAULT 0,
                status TEXT DEFAULT 'open',
                gross_r DOUBLE PRECISION,
                result_r DOUBLE PRECISION,
                closed_ts BIGINT,
                mfe_r DOUBLE PRECISION,
                mae_r DOUBLE PRECISION
            )
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS signal_msgs (
                id {db.id_column()},
                symbol TEXT NOT NULL,
                tf TEXT NOT NULL,
                sent_ts BIGINT NOT NULL,
                chat_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_msgs_sig ON signal_msgs (symbol, tf, sent_ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_signals_status ON signals (status, tf)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_signals_sym ON signals (symbol, tf, sent_ts)")
    for col in ("tp3", "mfe_r", "mae_r"):
        try:
            with db.tx() as conn:
                conn.execute(f"ALTER TABLE signals ADD COLUMN IF NOT EXISTS {col} DOUBLE PRECISION"
                             if db.BACKEND == "postgres" else
                             f"ALTER TABLE signals ADD COLUMN {col} DOUBLE PRECISION")
        except Exception:
            pass


def record_signal(sig, sent_ts=None) -> int:
    sent_ts = int(sent_ts) if sent_ts else int(time.time())
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO signals (symbol, tf, side, score, entry, sl, tp1, tp2, rr1, rr2, "
            "sent_ts, checked_ts, tp3) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sig.symbol, sig.tf, sig.side, sig.score, sig.entry, sig.sl, sig.tp1, sig.tp2,
             sig.rr1, sig.rr2, sent_ts, sig.ts, getattr(sig, "tp3", None)),
        )
    return sent_ts


def save_msg(symbol: str, tf: str, sent_ts: int, chat_id: int, message_id: int) -> None:
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO signal_msgs (symbol, tf, sent_ts, chat_id, message_id) VALUES (?,?,?,?,?)",
                (symbol, tf, int(sent_ts), int(chat_id), int(message_id)))
    except Exception as e:
        logger.warning(f"signal xabar id sini saqlashda xato: {e}")


def get_msgs(symbol: str, tf: str, sent_ts: int) -> list:
    try:
        with db.tx() as conn:
            rows = conn.execute(
                "SELECT chat_id, message_id FROM signal_msgs WHERE symbol=? AND tf=? AND sent_ts=? "
                "ORDER BY id", (symbol, tf, int(sent_ts))).fetchall()
        return [(int(c), int(m)) for c, m in rows]
    except Exception as e:
        logger.warning(f"signal xabar id sini o'qishda xato: {e}")
        return []


def recently_signaled(symbol: str, tf: str, cooldown_sec: int) -> bool:
    try:
        with db.tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM signals WHERE symbol=? AND tf=? AND sent_ts>=? LIMIT 1",
                (symbol, tf, int(time.time()) - cooldown_sec),
            ).fetchone()
        return row is not None
    except Exception as e:
        logger.warning(f"cooldown tekshiruvi xatosi: {e}")
        return False


def evaluate_pending(get_klines_fn, tf: str, interval: str, expire_candles: int,
                     events: Optional[list] = None, stale_candles: int = 0,
                     stale_min_mfe: float = 0.5) -> List[dict]:
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT id, symbol, side, entry, sl, tp1, tp2, rr1, rr2, checked_ts, candles_n, tp1_hit, tp3, "
            "sent_ts, mfe_r, mae_r FROM signals WHERE status='open' AND tf=?", (tf,)
        ).fetchall()

    closed = []
    for (row_id, symbol, side, entry, sl, tp1, tp2, rr1, rr2, checked, n, hit1, tp3,
         sent_ts, mfe, mae) in rows:
        try:
            c = get_klines_fn(symbol, interval, 200)
            if not c: continue
            c = c[:-1]
            three = tp3 is not None
            stage0 = int(hit1 or 0)
            hit1 = stage0 if three else bool(hit1)
            status: Optional[str] = None
            gross: Optional[float] = None
            risk = abs(entry - sl)
            long_ = side == "LONG"
            mfe = float(mfe or 0.0)
            mae = float(mae or 0.0)

            touched_entry = False 
            if mfe >= C.PUMP_BE_AT_R and not hit1:
                touched_entry = True

            for x in c:
                if x[0] <= checked: continue
                checked = x[0]
                n += 1
                
                armed = bool(C.PUMP_BE_AT_R > 0 and not hit1 and (mfe >= C.PUMP_BE_AT_R or touched_entry))
                
                if risk > 0:
                    mfe = max(mfe, ((x[2] - entry) if long_ else (entry - x[3])) / risk)
                    mae = max(mae, ((entry - x[3]) if long_ else (x[2] - entry)) / risk)
                
                if three:
                    rr3 = abs(tp3 - entry) / abs(entry - sl) if entry != sl else 3.0
                    hit1, status, gross = sim.step3(side, entry, sl, tp1, tp2, tp3, rr1, rr2, rr3,
                                                    hit1, x[2], x[3], armed)
                else:
                    hit1, status, gross = sim.step(side, entry, sl, tp1, tp2, rr1, rr2,
                                                   hit1, x[2], x[3], armed)
                                                   
                if not hit1 and ((x[3] <= entry) if long_ else (x[2] >= entry)):
                    touched_entry = True

                if status: break
                
                if n >= expire_candles:
                    status = "expired"
                    gross = (sim.expire_gross3(side, entry, sl, rr1, rr2, hit1, x[4]) if three
                             else sim.expire_gross(side, entry, sl, rr1, hit1, x[4]))
                    break
                    
                if stale_candles and n >= stale_candles and not hit1 and mfe < stale_min_mfe:
                    status = "stale"
                    gross = sim.expire_gross(side, entry, sl, rr1, False, x[4])
                    break

            if status:
                net = gross - sim.cost_r(entry, sl, C.FEE_PCT, C.SLIPPAGE_PCT)
                upd = ("UPDATE signals SET checked_ts=?, candles_n=?, tp1_hit=?, status=?, "
                       "gross_r=?, result_r=?, closed_ts=?, mfe_r=?, mae_r=? WHERE id=? AND status='open'")
                args = (checked, n, int(hit1), status, gross, net, int(time.time()), mfe, mae, row_id)
                closed.append({"symbol": symbol, "tf": tf, "side": side, "status": status,
                               "gross_r": gross, "result_r": net, "sent_ts": sent_ts,
                               "mfe_r": mfe, "mae_r": mae})
            else:
                upd = ("UPDATE signals SET checked_ts=?, candles_n=?, tp1_hit=?, mfe_r=?, mae_r=? "
                       "WHERE id=? AND status='open'")
                args = (checked, n, int(hit1), mfe, mae, row_id)
                if events is not None and int(hit1) > stage0:
                    events.append({"symbol": symbol, "tf": tf, "side": side, "stage": int(hit1),
                                   "three": three, "tp1": tp1, "tp2": tp2, "tp3": tp3, "entry": entry,
                                   "sent_ts": sent_ts})
            with db.tx() as conn:
                conn.execute(upd, args)
        except Exception as e:
            logger.warning(f"{symbol} [{tf}] baholashda xato: {e}")
            continue
    return closed
def get_stats_since(seconds_ago: int, tf: Optional[str] = None,
                    exclude_tf: Optional[str] = None) -> dict:
    cutoff = int(time.time()) - seconds_ago
    if tf:
        tf_sql, tf_args = "AND tf=?", (tf,)
    elif exclude_tf:
        tf_sql, tf_args = "AND tf<>?", (exclude_tf,)
    else:
        tf_sql, tf_args = "", ()
    with db.tx() as conn:
        total_sent = conn.execute(
            f"SELECT COUNT(*) FROM signals WHERE sent_ts >= ? {tf_sql}", (cutoff, *tf_args)
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT symbol, result_r FROM signals WHERE status!='open' "
            f"AND result_r IS NOT NULL AND closed_ts >= ? {tf_sql}", (cutoff, *tf_args)
        ).fetchall()
    out = _summary(rows)
    out["total_sent"] = total_sent
    return out

def _summary(rows) -> dict:
    n = len(rows)
    vals = [r for _, r in rows]
    wins = sum(1 for r in vals if r > 0)
    gains = sum(r for r in vals if r > 0)
    losses = -sum(r for r in vals if r < 0)
    return {
        "total_closed": n,
        "wins": wins,
        "winrate_pct": round(wins / n * 100, 1) if n else 0,
        "total_r": round(sum(vals), 2),
        "avg_r": round(sum(vals) / n, 2) if n else 0,
        "profit_factor": round(gains / losses, 2) if losses > 0 else None,
        "best": max(rows, key=lambda x: x[1]) if rows else None,
        "worst": min(rows, key=lambda x: x[1]) if rows else None,
    }

# Qolgan funksiyalar (get_stats, breakdown_text, h.k.) o'zgarmaydi, eski fayldan qoladi.

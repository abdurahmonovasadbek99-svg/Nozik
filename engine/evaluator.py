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
    status = "wait" if getattr(sig, "limit", False) else "open"
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO signals (symbol, tf, side, score, entry, sl, tp1, tp2, rr1, rr2, "
            "sent_ts, checked_ts, tp3, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sig.symbol, sig.tf, sig.side, sig.score, sig.entry, sig.sl, sig.tp1, sig.tp2,
             sig.rr1, sig.rr2, sent_ts, sig.ts, getattr(sig, "tp3", None), status),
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
            # v11: dump tezroq hal bo'ladi — SHORT uchun alohida muddat va "затух" qoidasi
            _short = side == "SHORT"
            exp_base = int(getattr(C, "DUMP_EXPIRE_CANDLES", expire_candles)) if _short else expire_candles
            stale_c = int(getattr(C, "DUMP_STALE_CANDLES", stale_candles)) if _short else stale_candles
            stale_m = float(getattr(C, "DUMP_STALE_MIN_MFE_R", stale_min_mfe)) if _short else stale_min_mfe

            for x in c:
                if x[0] <= checked: continue
                checked = x[0]
                n += 1
                
                armed = bool(C.PUMP_BE_AT_R > 0 and not hit1 and mfe >= C.PUMP_BE_AT_R)
                prev_mfe = mfe
                
                if risk > 0:
                    mfe = max(mfe, ((x[2] - entry) if long_ else (entry - x[3])) / risk)
                    mae = max(mae, ((entry - x[3]) if long_ else (x[2] - entry)) / risk)
                
                if three:
                    rr3 = abs(tp3 - entry) / abs(entry - sl) if entry != sl else 3.0
                    hit1, status, gross = sim.step3(side, entry, sl, tp1, tp2, tp3, rr1, rr2, rr3,
                                                    hit1, x[2], x[3], armed,
                                                    bool(C.PUMP_RUNNER), prev_mfe, float(C.PUMP_RUN_TRAIL_R),
                                                    float(C.PUMP_TRAIL_EARLY_R))
                else:
                    hit1, status, gross = sim.step(side, entry, sl, tp1, tp2, rr1, rr2,
                                                   hit1, x[2], x[3], armed,
                                                   float(C.PUMP_TRAIL_EARLY_R), prev_mfe)
                                                   
                if status: break
                
                exp_n = (C.PUMP_RUN_EXPIRE_CANDLES if (three and C.PUMP_RUNNER and int(hit1) >= 3)
                         else exp_base)
                if n >= exp_n:
                    status = "expired"
                    gross = (sim.expire_gross3(side, entry, sl, rr1, rr2, hit1, x[4]) if three
                             else sim.expire_gross(side, entry, sl, rr1, hit1, x[4]))
                    break
                    
                if stale_c and n >= stale_c and not hit1 and mfe < stale_m:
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


def _close_row(row_id: int, status: str, gross: Optional[float], net: Optional[float],
               n: int = 0, checked: int = 0, mfe: float = 0.0, mae: float = 0.0) -> None:
    with db.tx() as conn:
        conn.execute(
            "UPDATE signals SET checked_ts=?, candles_n=?, status=?, gross_r=?, result_r=?, "
            "closed_ts=?, mfe_r=?, mae_r=? WHERE id=?",
            (checked, n, status, gross, net, int(time.time()), mfe, mae, row_id))


def evaluate_waiting(get_klines_fn, tf: str, max_wait_min: int) -> dict:
    """v10: LIMIT (pullback) kirishli signallar ('wait'). 1m shamlar bilan tekshiriladi.
    - narx limitga tushsa -> 'open' (keyin oddiy evaluate_pending kuzatadi);
      shu shamning o'zida SL ham urilsa -> darhol 'sl' (konservativ);
    - limitga tushmasdan TP1 darajasiga ketib qolsa yoki vaqt tugasa -> 'missed' (statistikaga kirmaydi).
    Qaytaradi: {"filled": [...], "missed": [...], "closed": [...]}"""
    out = {"filled": [], "missed": [], "closed": []}
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT id, symbol, side, entry, sl, tp1, sent_ts FROM signals "
            "WHERE status='wait' AND tf=?", (tf,)).fetchall()
    now_ms = int(time.time() * 1000)
    for row_id, symbol, side, entry, sl, tp1, sent_ts in rows:
        try:
            long_ = side == "LONG"
            start_ms = (int(sent_ts) * 1000 // 60000 + 1) * 60000
            deadline_ms = int(sent_ts) * 1000 + max_wait_min * 60000
            c = get_klines_fn(symbol, "1", 120)
            if not c: continue
            c = c[:-1]
            info = {"symbol": symbol, "tf": tf, "side": side, "sent_ts": sent_ts, "entry": entry}
            done = False
            for x in c:
                if x[0] < start_ms: continue
                if x[0] >= deadline_ms: break
                filled = (x[3] <= entry) if long_ else (x[2] >= entry)
                ran = (x[2] >= tp1) if long_ else (x[3] <= tp1)
                if filled:
                    stopped = (x[3] <= sl) if long_ else (x[2] >= sl)
                    s5 = int(x[0] // 300000 * 300000)
                    if stopped:
                        net = -1.0 - sim.cost_r(entry, sl, C.FEE_PCT, C.SLIPPAGE_PCT)
                        _close_row(row_id, "sl", -1.0, net, 1, s5, 0.0, 1.0)
                        out["closed"].append({**info, "status": "sl", "gross_r": -1.0,
                                              "result_r": net, "mfe_r": 0.0, "mae_r": 1.0})
                    else:
                        with db.tx() as conn:
                            conn.execute("UPDATE signals SET status='open', checked_ts=?, candles_n=0 "
                                         "WHERE id=? AND status='wait'", (s5, row_id))
                        out["filled"].append(info)
                    done = True
                    break
                if ran:
                    _close_row(row_id, "missed", None, None, 0, int(x[0]))
                    out["missed"].append({**info, "why": "ran"})
                    done = True
                    break
            if not done and now_ms >= deadline_ms:
                _close_row(row_id, "missed", None, None, 0, int(now_ms))
                out["missed"].append({**info, "why": "time"})
        except Exception as e:
            logger.warning(f"{symbol} [{tf}] limit kutishda xato: {e}")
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


def get_stats(tf: str) -> dict:
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT symbol, result_r FROM signals WHERE tf=? AND status!='open' "
            "AND result_r IS NOT NULL", (tf,)).fetchall()
        pending = conn.execute(
            "SELECT COUNT(*) FROM signals WHERE tf=? AND status IN ('open','wait')", (tf,)).fetchone()[0]
        by_status = dict(conn.execute(
            "SELECT status, COUNT(*) FROM signals WHERE tf=? AND status!='open' GROUP BY status",
            (tf,)).fetchall())
        gross = conn.execute(
            "SELECT COALESCE(SUM(gross_r),0) FROM signals WHERE tf=? AND status!='open' "
            "AND gross_r IS NOT NULL", (tf,)).fetchone()[0]
    out = _summary(rows)
    out.update(pending=pending, by_status=by_status, gross_total_r=round(float(gross), 2))
    return out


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


def _grp(rows) -> str:
    n = len(rows)
    vals = [r[4] for r in rows]
    wins = sum(1 for v in vals if v > 0)
    return f"{n} сд · {wins / n * 100:.0f}% · {sum(vals):+.1f}R (ср. {sum(vals) / n:+.2f}R)"


def breakdown_text(tf: str) -> str:
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT sent_ts, score, side, status, result_r, mfe_r, mae_r FROM signals "
            "WHERE tf=? AND status!='open' AND result_r IS NOT NULL", (tf,)).fetchall()
    n = len(rows)
    if n < 5:
        return f"Пока мало закрытых сделок ({n}) — подробный разбор появится после 5+."

    out = [f"🔬 Разбор {n} закрытых сделок (после издержек)", ""]

    def block(title, keyf, order):
        groups = {}
        for r in rows:
            groups.setdefault(keyf(r), []).append(r)
        lines = [title]
        for k in order:
            if k in groups:
                lines.append(f"• {k}: {_grp(groups[k])}")
        out.extend(lines + [""])

    tz = C.STATS_TZ_OFFSET

    def hour_block(r):
        h = (int(r[0]) // 3600 + tz) % 24
        a = h // 6 * 6
        return f"{a:02d}–{a + 6:02d}ч"
    block(f"🕒 По времени (UTC{tz:+d})", hour_block, ["00–06ч", "06–12ч", "12–18ч", "18–24ч"])

    def score_block(r):
        s = r[1]
        return ("80+" if s >= 80 else ("70–79" if s >= 70 else ("60–69" if s >= 60 else
                ("50–59" if s >= 50 else "<50"))))
    block("⭐ По баллу", score_block, ["<50", "50–59", "60–69", "70–79", "80+"])
    block("↕️ По стороне", lambda r: r[2], ["LONG", "SHORT"])

    with_mfe = [r for r in rows if r[5] is not None]
    if with_mfe:
        def avg(xs):
            return sum(xs) / len(xs) if xs else 0.0
        lines = [f"📏 MFE/MAE ({len(with_mfe)} сд.)"]
        exp = [r for r in with_mfe if r[3] in ("expired", "stale")]
        if exp:
            weak = sum(1 for r in exp if r[5] < 0.5)
            lines.append(f"• Истёк/затух: {len(exp)} · ср. MFE {avg([r[5] for r in exp]):.2f}R · "
                         f"не дошли до +0.5R: {weak}/{len(exp)} · ср. итог {avg([r[4] for r in exp]):+.2f}R")
        win = [r for r in with_mfe if r[3] in ("tp2", "tp3", "run", "trail", "lock", "be")]
        if win:
            lines.append(f"• Прибыльные: {len(win)} · ср. MFE {avg([r[5] for r in win]):.2f}R "
                         f"vs взято {avg([r[4] for r in win]):+.2f}R")
        sl = [r for r in with_mfe if r[3] == "sl"]
        if sl:
            up = sum(1 for r in sl if r[5] >= 0.5)
            lines.append(f"• SL: {len(sl)} · из них сначала шли в плюс ≥0.5R: {up}/{len(sl)} · "
                         f"ср. MFE {avg([r[5] for r in sl]):.2f}R")
        out.extend(lines + [""])
    else:
        out.append("📏 MFE/MAE: данные начнут копиться с новых сделок.\n")

    if n < 30:
        out.append("⚠️ Выборка мала — это ориентир, не вывод.")
    return "\n".join(out)


def shadow_text(real_tf: str = "pump", shadow_tf: str = "pdsh") -> str:
    """/pd_shadow: REAL (yuborilgan) va SOYA (chegaradan past, yuborilmagan) signallar natijasi — ball oshgani sari
    natija yaxshilanyaptimi? Bu savolga katta namunada javob beradi."""
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT tf, score, side, result_r FROM signals WHERE tf IN (?,?) AND status!='open' "
            "AND status!='wait' AND result_r IS NOT NULL", (real_tf, shadow_tf)).fetchall()
    if len(rows) < 6:
        return (f"🌓 Пока мало закрытых сделок ({len(rows)}). «Теневые» сигналы (чуть ниже порога скора) копятся молча — "
                "через 1–2 дня здесь будет картина.")

    def line(name, rs):
        n = len(rs)
        if not n:
            return f"• {name}: —"
        v = [r[3] for r in rs]
        wins = sum(1 for x in v if x > 0)
        return f"• {name}: {n} сд · {wins / n * 100:.0f}% · {sum(v):+.1f}R (ср. {sum(v) / n:+.2f}R)"

    out = ["🌓 Реальные vs «теневые» сигналы (после издержек)", ""]
    out.append(line("реальные", [r for r in rows if r[0] == real_tf]))
    out.append(line("теневые (ниже порога)", [r for r in rows if r[0] == shadow_tf]))
    out += ["", "⭐ Все вместе по скору:"]
    for lo, hi, nm in ((0, 50, "<50"), (50, 60, "50–59"), (60, 70, "60–69"), (70, 80, "70–79"), (80, 101, "80+")):
        out.append(line(nm, [r for r in rows if lo <= r[1] < hi]))
    out += ["", "↕️ По стороне (все):"]
    for sd in ("LONG", "SHORT"):
        out.append(line(sd, [r for r in rows if r[2] == sd]))
    out += ["", "Если высокие баллы лучше низких — шкала работает. Если теневые лучше реальных — порог скора слишком высокий "
                "(снижайте PUMP_MIN_SCORE / DUMP_MIN_SCORE)."]
    if len(rows) < 40:
        out.append("⚠️ Выборка мала — ориентир, не вывод.")
    return "\n".join(out)

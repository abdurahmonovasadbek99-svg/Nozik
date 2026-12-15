"""
signals/algo_dump.py  (v11.0) — DUMP (SHORT) algoritmi. Pumpdan ALOHIDA mantiq va parametrlar.

Dump o'ziga xosligi: "zinapoyadan chiqish — liftda tushish". Pastga harakat tezroq, bounce'lar sayoz va qisqa,
asosiy xavf — short-sqviz. Shuning uchun:
  • trigger va hajm chegaralari pumpdan yengilroq (DUMP_*), kuzatish muddati qisqaroq;
  • SUTKALIK kontekst muhim: sutkada oldin o'sgan coin sinishi ("fade") — eng ishonchli dump;
    allaqachon -18% dan ko'p tushgan coinni shortlash — kech (bounce xavfi);
  • FUNDING: haddan tashqari manfiy (shortlar gavjum) = sqviz xavfi -> rad; musbat = LONGlar gavjum -> yoqadi;
  • 6 soatlik diapazon TUBI sinishi, 1s trend pastga — bonus;
  • sutkalik minimumga yaqin (qo'llab-quvvatlash) — jarima.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import config as C


def pre(F: dict) -> Optional[str]:
    dc = F.get("day_chg")
    if dc is not None and dc <= C.DUMP_DAY_HARD:
        return f"уже {dc:.0f}% за сутки (поздно для dump)"
    fd = F.get("funding")
    if fd is not None and fd <= C.DUMP_FUNDING_HARD:
        return f"funding {fd:+.2f}% — шорты перегружены (риск сквиза)"
    return None


def score(F: dict) -> Tuple[float, List[str]]:
    pts, R = 30.0, []
    VX = F["vx_need"]

    pts += min(7.0, 3 + (F["mr"] - 1) * 3)
    pts += min(7.0, 3 + (F["vol_x"] / VX - 1) * 3)
    R.append(f"Движение {F['ch5']:+.1f}% / 5м, {F['ch15']:+.1f}% / 15м · объём ×{F['vol_x']:.1f}")
    if F.get("fast"):
        R.append(f"⚡ Быстрый импульс {F['ch3']:+.1f}% за 3м")

    if F.get("breakout"):
        pts += 8
        R.append("Пробой минимума диапазона")
    cp = F.get("compress")
    if cp is not None:
        if cp < 0.8:
            pts += 5
            R.append(f"Слом из сжатия (ATR до импульса ×{cp:.2f})")
        elif cp > 1.6:
            pts -= 3
    dc = F.get("day_chg")
    if dc is not None:
        if dc >= C.DUMP_DAY_FADE:
            pts += 6
            R.append(f"Fade: за сутки {dc:+.0f}%, теперь слом")
        elif dc <= C.DUMP_DAY_SOFT:
            pts -= 7
            R.append(f"Уже {dc:+.0f}% за сутки — поздно")
            if dc <= -30:
                pts -= 5

    tc = F.get("tc")
    if tc:
        if not tc["against"]:
            if tc["trend"] != "flat":
                pts += 6
                R.append("По 1ч тренду")
            if tc["broken"]:
                pts += 3
                R.append("Пробой линии тренда")
        else:
            fade = dc is not None and dc >= C.DUMP_DAY_FADE
            pts -= 3 if fade else (6 if tc["broken"] else 10)
            R.append("Против 1ч тренда" + (" (но fade после пампа)" if fade else ""))

    if F["style"] == "flag":
        d, vr = F["depth"], F.get("pause_vr")
        if 0.08 <= d <= 0.35:
            pts += 5
            R.append(f"Флаг: отскок {d * 100:.0f}% импульса")
        elif d < C.DUMP_FLAG_MIN_DEPTH:
            pts += 1
        if vr is not None:
            if vr <= 0.6:
                pts += 5
                R.append("Объём на отскоке затухает")
            elif vr > 1.0:
                pts -= 5
                R.append("Объём на отскоке растёт (покупатели)")

    oi = F.get("oi")
    if oi is not None:
        if oi >= 4.0:
            pts += 8
            R.append(f"OI {oi:+.1f}% — новые шорты")
        elif oi >= 1.0:
            pts += 6
            R.append(f"OI {oi:+.1f}% — новые позиции")
        elif oi <= -6.0:
            pts -= 4
            R.append(f"OI {oi:+.1f}% — каскад ликвидаций уже прошёл")
    tk = F.get("taker")
    if tk is not None:
        if tk >= C.PUMP_TAKER_GOOD:
            pts += 5
            R.append("Тейкеры продают")
        elif tk <= C.PUMP_TAKER_REJECT:
            pts -= 10
            R.append("Тейкеры покупают (против)")
        elif tk <= C.PUMP_TAKER_BAD:
            pts -= 6
            R.append("Тейкеры слабо")
    ob = F.get("ob")
    if ob is not None:
        if ob >= C.PUMP_OB_GOOD:
            pts += 3
            R.append("Стакан за движение")
        elif ob <= C.PUMP_OB_BAD:
            pts -= 4
            R.append("Стакан против")
    fd = F.get("funding")
    if fd is not None:
        if fd <= -0.06:
            pts -= 9
            R.append(f"Funding {fd:+.2f}% — риск шорт-сквиза")
        elif fd >= 0.04:
            pts += 5
            R.append(f"Funding {fd:+.2f}% — лонги перегружены")
    cr = F.get("crowd")
    if cr is not None:
        if cr >= 0.65:
            pts -= 6
            R.append("Толпа уже в шортах")
        elif cr <= 0.40:
            pts += 4
            R.append("Мало шортов — лонги в ловушке")
    if F.get("liq_ok"):
        lw, la = F["liq_with"], F["liq_against"]
        if lw >= C.PUMP_LIQ_MIN_USD:
            pts += 4
            R.append("Ликвидации лонгов за движением")
        elif la >= C.PUMP_LIQ_MIN_USD and la > lw:
            pts -= 4
            R.append("Ликвидации шортов (сквиз)")
    if F.get("xex_adj"):
        pts += F["xex_adj"]
    if F.get("xex_txt"):
        R.append(F["xex_txt"])
    pr = F["pressure"]
    if pr >= 0.35:
        pts += 3
        R.append(f"Давление {pr:+.2f}")
    elif pr < C.DUMP_MIN_PRESSURE:
        pts -= 6
        R.append("Давление слабое")

    # ---- ИСТОЩЕНИЕ / BOUNCE-РИСК ----
    eff, ivx = F.get("eff"), F["imp_vol_x"]
    if eff is not None and ivx >= 10 and eff < 0.15:
        pts -= 8
        R.append(f"⚠️ Объём ×{ivx:.0f} при падении всего {F['imp_pct']:.1f}% — покупатели поглощают")
    if F.get("wick", 0) >= 0.6:
        pts -= 7
        R.append("Отскок от лоя (длинная нижняя тень)")
    if F["ext"] > 0.6 * F["max_ext"]:
        pts -= 12
        R.append(f"Уже упала {F['ext']:.0f}% за 30м")
    elif F["ext"] > 0.4 * F["max_ext"]:
        pts -= 5
    if F["move_atr"] > 8:
        pts -= 8
        R.append(f"Перегрет ({F['move_atr']:.0f}×ATR)")
    st = F.get("stretch")
    if st is not None and st > 4.5:
        pts -= 6
        R.append(f"Далеко под 1ч EMA ({st:.1f} ATR)")
    lo24, px = F.get("lo24"), F["price"]
    if lo24 and lo24 > 0 and (px / lo24 - 1) * 100 < 1.5 and F["ext"] > 5:
        pts -= 6
        R.append("У минимума суток (поддержка рядом)")
    if F.get("newcoin"):
        pts -= C.PUMP_NEWCOIN_PENALTY
        R.append("Новый коин")
    return pts, R

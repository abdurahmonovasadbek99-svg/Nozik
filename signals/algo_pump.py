"""
signals/algo_pump.py  (v11.0) — PUMP (LONG) algoritmi.

Pump o'ziga xosligi: FOMO xaridorlari + short-sqviz. Eng yaxshi davomi bor pumplar:
  • siqilgandan (tinch bazadan) chiqadi, 6 soatlik diapazon cho'qqisini sinadi;
  • OI o'sadi (yangi LONGlar), funding haddan tashqari musbat EMAS, olomon hali LONGda emas;
  • pauzada hajm so'nadi (sog'lom flag), sinishda qaytadan kuchayadi;
  • sutkalik o'sish hali kichik (erta bosqich).
Kech/charchagan pumplar (ball PASAYADI): katta hajm + kichik siljish (yutilish), cho'qqida yuqori soya,
sutkada allaqachon +25% dan ortiq, 1s EMA dan haddan tashqari uzoq, funding qizigan, OI tushmoqda (faqat short-covering).

BALL = "SIFAT", "qizish" emas: kuchli harakat/hajm ball qo'shishi qat'iy cheklangan, charchash alomatlari esa jarimalanadi.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import config as C


def pre(F: dict) -> Optional[str]:
    """Qat'iy rad etishlar (kontekst shartlari). None = o'tdi."""
    dc = F.get("day_chg")
    if dc is not None and dc >= C.PUMP_DAY_HARD:
        return f"уже +{dc:.0f}% за сутки (поздно для pump)"
    fd = F.get("funding")
    if fd is not None and fd >= C.PUMP_FUNDING_HARD:
        return f"funding {fd:+.2f}% — толпа уже в лонгах"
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
        R.append("Пробой максимума диапазона")
    cp = F.get("compress")
    if cp is not None:
        if cp < 0.8:
            pts += 6
            R.append(f"Выход из сжатия (ATR до импульса ×{cp:.2f})")
        elif cp > 1.6:
            pts -= 4
            R.append("Уже волатильно до импульса")
    dc = F.get("day_chg")
    if dc is not None:
        if dc < 8:
            pts += 4
            R.append(f"Ранняя стадия (сутки {dc:+.0f}%)")
        elif dc > C.PUMP_DAY_SOFT:
            pts -= 7
            R.append(f"Уже {dc:+.0f}% за сутки — поздно")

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
            pts -= 6 if tc["broken"] else 12
            R.append("Против 1ч тренда")

    if F["style"] == "flag":
        d, vr = F["depth"], F.get("pause_vr")
        if 0.10 <= d <= 0.40:
            pts += 6
            R.append(f"Флаг: пауза {d * 100:.0f}% импульса")
        elif d < C.PUMP_FLAG_MIN_DEPTH:
            pts += 1
        if vr is not None:
            if vr <= 0.6:
                pts += 6
                R.append("Объём на паузе затухает")
            elif vr > 1.0:
                pts -= 6
                R.append("Объём на откате растёт (распределение)")

    oi = F.get("oi")
    if oi is not None:
        if oi >= 4.0:
            pts += 10
            R.append(f"OI {oi:+.1f}% — новые лонги")
        elif oi >= 1.0:
            pts += 8
            R.append(f"OI {oi:+.1f}% — новые позиции")
        elif oi <= -1.5:
            pts -= 8
            R.append(f"OI {oi:+.1f}% — только закрытие шортов (слабо)")
    tk = F.get("taker")
    if tk is not None:
        if tk >= C.PUMP_TAKER_GOOD:
            pts += 5
            R.append("Тейкеры за рост")
        elif tk <= C.PUMP_TAKER_REJECT:
            pts -= 10
            R.append("Тейкеры против")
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
        if fd >= 0.08:
            pts -= 7
            R.append(f"Funding {fd:+.2f}% перегрет")
        elif fd <= -0.03:
            pts += 4
            R.append(f"Funding {fd:+.2f}% — топливо для сквиза")
    cr = F.get("crowd")
    if cr is not None:
        if cr >= C.PUMP_LS_CROWDED:
            pts -= 5
            R.append("Толпа уже в лонгах")
        elif cr <= C.PUMP_LS_FUEL:
            pts += 3
            R.append("Мало лонгов — есть куда расти")
    if F.get("liq_ok"):
        lw, la = F["liq_with"], F["liq_against"]
        if lw >= C.PUMP_LIQ_MIN_USD:
            pts += 4
            R.append("Ликвидации шортов за движением")
        elif la >= C.PUMP_LIQ_MIN_USD and la > lw:
            pts -= 4
            R.append("Ликвидации против")
    if F.get("xex_adj"):
        pts += F["xex_adj"]
    if F.get("xex_txt"):
        R.append(F["xex_txt"])
    pr = F["pressure"]
    if pr >= 0.35:
        pts += 3
        R.append(f"Давление {pr:+.2f}")
    elif pr < C.PUMP_MIN_PRESSURE:
        pts -= 6
        R.append("Давление слабое")

    # ---- ЗАВЕРШЁННОСТЬ / ИСТОЩЕНИЕ ----
    eff, ivx = F.get("eff"), F["imp_vol_x"]
    if eff is not None:
        if ivx >= 10 and eff < 0.15:
            pts -= 10
            R.append(f"⚠️ Объём ×{ivx:.0f} при движении всего {F['imp_pct']:.1f}% — поглощение")
        elif ivx >= 6 and eff < 0.22:
            pts -= 4
    if F.get("wick", 0) >= 0.6:
        pts -= 6
        R.append("Отвержение на пике (длинная тень)")
    if F["ext"] > 0.6 * F["max_ext"]:
        pts -= 12
        R.append(f"Уже ушла {F['ext']:.0f}% за 30м")
    elif F["ext"] > 0.4 * F["max_ext"]:
        pts -= 5
    if F["move_atr"] > 8:
        pts -= 8
        R.append(f"Перегрет ({F['move_atr']:.0f}×ATR)")
    st = F.get("stretch")
    if st is not None:
        if st > 6.5:
            pts -= 10
            R.append(f"Далеко от 1ч EMA ({st:.1f} ATR)")
        elif st > 4.5:
            pts -= 6
    if F.get("newcoin"):
        pts -= C.PUMP_NEWCOIN_PENALTY
        R.append("Новый коин")
    return pts, R

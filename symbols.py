"""Bybit <-> Binance nomlarini moslashtirish: SHIB1000USDT = 1000SHIBUSDT."""
import os
import re

# Nomi butunlay boshqa coinlar: SYMBOL_MAP="BYBITUSDT:BINANCEUSDT,..."
MANUAL = dict(x.strip().upper().split(":") for x in os.getenv("SYMBOL_MAP", "").split(",") if ":" in x)
_MULT = r"(10{3,}|1M)"


def split(sym):
    """(asos, ko'paytma). 1000PEPEUSDT -> ('PEPE', 1000)."""
    base = sym[:-4] if sym.endswith("USDT") else sym
    m = re.match(rf"^{_MULT}(?=[A-Z])(.+)$", base) or None
    if m:
        num, name = m.group(1), m.group(2)
    else:
        m = re.match(r"^(.+?[A-Z])(10{3,})$", base)
        if not m:
            return base, 1
        name, num = m.group(1), m.group(2)
    return name, 1_000_000 if num == "1M" else int(num)


def to_binance(bybit_sym, listed):
    """Qaytaradi (binance_symbol, narx_koeffitsienti) yoki None."""
    base, mult = split(bybit_sym)
    target = MANUAL.get(bybit_sym)
    if not target:
        if bybit_sym in listed:
            target = bybit_sym
        else:
            target = next((s for s in listed if split(s)[0] == base), None)
    if not target or target not in listed:
        return None
    return target, split(target)[1] / mult

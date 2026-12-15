"""
Nozik Bot v11.0 (Pump/Dump alohida algoritmlar) - Configuration
Barcha maxfiy kalitlar Render.com Environment Variables orqali beriladi.
BTC filtri o'chirilgan, vaqt cheklovi yo'q.
"""
import os

def _parse_admin_ids(raw: str) -> list:
    ids = []
    for x in raw.split(","):
        x = x.strip()
        if not x: continue
        try: ids.append(int(x))
        except ValueError: pass
    return ids

_ENV_OK = {"TELEGRAM_BOT_TOKEN", "ADMIN_CHAT_IDS", "DATABASE_URL", "DB_PATH", "PORT",
           "RENDER_EXTERNAL_URL", "WEBAPP_URL", "USE_WEBAPP"}

def _raw(name: str, default: str) -> str:
    return os.environ.get(name, default) if name in _ENV_OK else default

def _f(name: str, default: str) -> float:
    try: return float(_raw(name, default))
    except ValueError: return float(default)

def _i(name: str, default: str) -> int:
    try: return int(_raw(name, default))
    except ValueError: return int(default)

def _b(name: str, default: str) -> bool:
    return _raw(name, default) == "1"

# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ADMIN_CHAT_IDS = _parse_admin_ids(os.environ.get("ADMIN_CHAT_IDS", ""))

# =====================================================================
# 🎯 SNIPER & INDEPENDENT STRATEGY (v9.1)
# =====================================================================

# 1. VAQT VA BTC FILTRLARI O'CHIRILGAN
USE_BTC_FILTER = False
PUMP_USE_BTC_BETA = False
PUMP_BTC_FLASH_PCT = 0.0
PUMP_RESID_MIN_RATIO = 0.0
PUMP_BTC_PENALTY = 0

# 2. SIFAT VA KIRISH
INCLUDE_MAJORS = _b("INCLUDE_MAJORS", "0")   # v10: faqat shitcoinlar (BTC/ETH/SOL... chiqarilgan)
EXCLUDE_SYMBOLS = ["NVDLUSDT"]  
USE_PUMP_DETECTOR = _b("USE_PUMP_DETECTOR", "1")

PUMP_SCAN_INTERVAL_SECONDS = 30  
PUMP_MIN_TURNOVER_USDT = 2000000  
PUMP_MAX_TURNOVER_USDT = 100000000000
PUMP_SIZE_SCALE = _b("PUMP_SIZE_SCALE", "1") # <--- SHU QATOR QO'SHILDI
PUMP_MAX_CANDIDATES = 25  

# KECH KIRISHNI TAQIQLASH (Chase Filter)
PUMP_MOVE_5M_PCT = 2.0  
PUMP_MOVE_15M_PCT = 3.0  
PUMP_MAX_EXT_PCT = 10.0  
PUMP_MAX_RISK_PCT = 5.0  

# 3. BALL TIZIMI (Qat'iy)
PUMP_MIN_SCORE = 58   # v11: yangi ball shkalasi (sifat, "qizish" emas) — eski 75 bilan solishtirib bo'lmaydi
PUMP_STRICT = _b("PUMP_STRICT", "1")     
PUMP_SOFT = True  

# 4. TEZ CHIQISH (Stale Exit) - 15 daqiqada foyda bermasa yopamiz
PUMP_STALE_CANDLES = 4  
PUMP_STALE_MIN_MFE_R = 0.25  

# 5. TP / SL / XARAJATLAR
PUMP_EXPIRE_CANDLES = 12                 
PUMP_BE_AT_R = 0.8                       
PUMP_SL_ATR = 0.8  

# Kuchli impuls uchun TP3
PUMP_TP3_ENABLED = _b("PUMP_TP3_ENABLED", "1")
PUMP_TP3_RR = 3.0                        
PUMP_TP3_MIN_SCORE = 72  
PUMP_TP3_VOL_X = 4.0                     
# v10.1: TP3 dan keyin qoldiq (30%) YOPILMAYDI — "begunok": SL TP2 ga o'tadi va narxdan PUMP_RUN_TRAIL_R (R) orqada suriladi.
PUMP_RUNNER = True
# v10.2: TP1 dan keyin SL "erta trail": stop = max(pol, shamdan oldingi cho'qqi(R) - PUMP_TRAIL_EARLY_R). pol: TP1 dan keyin = kirish (0R), TP2 dan keyin = TP1. 0 = o'chirilgan (eski qat'iy qoida).
PUMP_TRAIL_EARLY_R = 0.8
PUMP_RUN_TRAIL_R = 1.0
PUMP_RUN_EXPIRE_CANDLES = 72             # begunok uchun muddat (5m sham): 72 = 6 soat

# Cooldown va Limitlar
PUMP_COOLDOWN_SECONDS = 1200  
PUMP_MAX_ALERTS_PER_SCAN = 3  
PUMP_MAX_ALERTS_PER_HOUR = 12  
PUMP_SL_COOLDOWN_SECONDS = 3600  

# Qarama-qarshi signal va himoya
PUMP_OPP_LOCK_SECONDS = 3600  
PUMP_OPP_MIN_SCORE = 80  
PUMP_COUNTER15_FRAC = 0.6                
PUMP_VERT_PENALTY = 10                   

# Texnik filtrlari
PUMP_TREND_FILTER = True
PUMP_TREND_HARD = False  
PUMP_ALLOW_REVERSAL = False              
PUMP_REQUIRE_TREND_DATA = False  
PUMP_MIN_PULLBACK = 0.0  
PUMP_BREAKOUT_HOURS = 6                  # 5m diapazon chegarasi (soat) - breakout tekshiruvi uchun                 
PUMP_MAX_COST_R = 0.13  

PUMP_MIN_WINDOW_TURNOVER_USDT = 100000   
PUMP_BASE_MINUTES = 240
PUMP_BASE_TRIM = 0.30
PUMP_ATR_WINDOW = 120
PUMP_MIN_ATR_MULT = 1.2  
PUMP_MIN_PRESSURE = 0.20                 

# Context (Taker, L/S, Liq) - Mustaqil harakatni tasdiqlash
PUMP_USE_CTX = True
PUMP_USE_LIQ = True
USE_LIQ_STREAM = True
PUMP_TAKER_GOOD = 0.60
PUMP_TAKER_BAD = 0.45
PUMP_TAKER_REJECT = 0.40
PUMP_USE_ORDERBOOK = True

# Trail
PUMP_TRAIL = True
PUMP_TRAIL_MIN_R = 0.5

# =====================================================================
# v10.0: TradFi, LIMIT (pullback) kirish, SL tuzilmasi
# =====================================================================
# TradFi (aksiya/ETF/indeks/metall) perpetual'lari signaldan chiqariladi. Qo'shimcha nomlar: TRADFI_EXTRA = ["TSLAUSDT"]
EXCLUDE_TRADFI = True
TRADFI_EXTRA = []

# Kirish: "market" = pump/dump aniqlangan zahoti hozirgi narxda (standart); "pullback" = impuls cho'qqisidan PUMP_PB_FRAC*impuls orqaga qaytishda LIMIT; "market" = eski (hozirgi narx).
# Narx PUMP_PB_WAIT_MIN daqiqada limitga tushmasa yoki limitga tushmay TP1 ga ketib qolsa signal 'missed' (statistikaga kirmaydi).
PUMP_ENTRY_MODE = "pullback"   # v11: faqat ENTRY_STYLE="limit" bo'lganda ishlatiladi
PUMP_PB_FRAC = 0.30
PUMP_PB_WAIT_MIN = 15
# SL: cho'qqidan PUMP_SL_IMP_FRAC*impuls pastda (dump uchun yuqorida) + PUMP_SL_ATR*ATR. Minimal risk (xarajat R ga yeb qo'ymasin).
PUMP_SL_IMP_FRAC = 0.80          # pullback rejimi uchun
PUMP_SL_IMP_FRAC_MKT = 0.55      # market rejimi uchun (kirish cho'qqiga yaqin — SL yaqinroq)
# Birinchi o'tishda (qo'shimcha ma'lumotsiz) ball chegarasi shuncha past; to'liq chegara boyitilgan o'tishda
# /pd_backtest: tarixda OI/stakan/taker yo'qligi uchun ball chegarasi shuncha past
PUMP_MIN_RISK_PCT = 2.0


# =====================================================================
# v11.0: PUMP va DUMP — ALOHIDA ALGORITMLAR (signals/algo_pump.py, signals/algo_dump.py)
# =====================================================================
# Kirish uslubi:
#   "flag"   = (STANDART) impuls -> PAUZA/orqaga qaytish -> pauza chegarasi sinishi bilan BOZOR narxida kirish.
#              Limit "pichoqni ushlash" emas: kirish faqat pauza ushlab qolgandan KEYIN. SL = pauza ekstremumi orqasida.
#   "limit"  = v10 (impuls cho'qqisidan PUMP_PB_FRAC orqaga qaytishga LIMIT)
#   "market" = v9 (aniqlangan zahoti bozor narxida)
ENTRY_STYLE = "flag"

# --- FLAG kirish parametrlari (pump / dump alohida) ---
PUMP_FLAG_MIN_PAUSE = 2          # impuls cho'qqisidan keyin kamida shuncha YOPILGAN 1m sham (pauza)
DUMP_FLAG_MIN_PAUSE = 1          # dump tezroq: 1 sham yetadi
PUMP_FLAG_MAX_PAUSE = 10         # pauza shundan uzoq cho'zilsa impuls eskirgan hisoblanadi
DUMP_FLAG_MAX_PAUSE = 8
PUMP_FLAG_MIN_DEPTH = 0.04       # pauza chuqurligi (impuls ulushi) — pastki chegara (ball uchun, rad emas)
DUMP_FLAG_MIN_DEPTH = 0.03
PUMP_FLAG_MAX_DEPTH = 0.50       # chuqurroq orqaga qaytish = impuls buzilgan -> rad
DUMP_FLAG_MAX_DEPTH = 0.45       # dump bounce'lari sayoz: chuqur bounce = xavfli
PUMP_FLAG_TRIG_N = 2             # pauzaning oxirgi N ta shamining cho'qqisi (dump: tubi) sinishi = trigger
DUMP_FLAG_TRIG_N = 1
PUMP_FLAG_MAX_CHASE = 0.25       # trigger darajasidan impulsning shuncha ulushidan ortiq uzoqlashgan bo'lsa — kech
DUMP_FLAG_MAX_CHASE = 0.30

# --- DUMP trigger va filtrlari (pumpdan ALOHIDA; dump kamroq uchragani uchun biroz yengilroq) ---
DUMP_MOVE_3M_PCT = 1.4
DUMP_MOVE_5M_PCT = 1.7
DUMP_MOVE_15M_PCT = 2.7
DUMP_VOL_X = 2.2
DUMP_FAST_VOL_X = 3.0
DUMP_MAX_EXT_PCT = 11.0
DUMP_MIN_ATR_MULT = 1.0
DUMP_MIN_PRESSURE = 0.15
DUMP_SL_ATR = 0.7
DUMP_MIN_RISK_PCT = 2.0
DUMP_MAX_RISK_PCT = 5.0
DUMP_MIN_SCORE = 54              # pump 58 dan biroz past: shortlar ko'proq o'tsin (ball sifati shu bilan nazorat qilinadi)
# Dump tezroq hal bo'ladi: kuzatish muddati qisqaroq
DUMP_EXPIRE_CANDLES = 9          # 5m sham (45 daqiqa)
DUMP_STALE_CANDLES = 3
DUMP_STALE_MIN_MFE_R = 0.25

# --- Kontekst chegaralari ---
PUMP_DAY_SOFT = 25.0             # sutkada shuncha % dan ko'p o'sgan coin — pumpda kech (ball jarimasi)
PUMP_DAY_HARD = 60.0             # undan ko'p — rad
DUMP_DAY_FADE = 12.0             # sutkada +12% dan ko'p o'sib endi sinayotgan coin — "fade" (ball bonusi)
DUMP_DAY_SOFT = -18.0            # sutkada allaqachon shunchalik tushgan — dumpda kech (jarima)
DUMP_DAY_HARD = -40.0            # undan ko'p tushgan — rad (bounce xavfi)
PUMP_FUNDING_HARD = 0.20         # funding % (ortiqcha uzun pozitsiya) — pumpni rad
DUMP_FUNDING_HARD = -0.12        # funding % (ortiqcha short) — dumpni rad (squeeze)

# --- Ball: shkala va chegaralar ---
PUMP_PRE_SCORE_SLACK = 18        # kontekst (OI/stakan/taker/boshqa birjalar) hali yo'q bosqichda chegara shuncha past
PUMP_BT_SCORE_SLACK = 14

# --- Soya (shadow) rejim: chegaradan biroz past signallar YUBORILMAYDI, lekin jim kuzatiladi (tf='pdsh') ---
# /pd_shadow: ball oshgani sari natija yaxshilanyaptimi — haqiqiy ma'lumot bilan ko'rsatadi.
SHADOW_ENABLED = _b("SHADOW_ENABLED", "1")
SHADOW_BAND = 14                 # chegaradan shuncha past ballgacha
SHADOW_MAX_PER_HOUR = 8
SHADOW_MAX_OPEN = 14

# =====================================================================
# Tizim sozlamalari
# =====================================================================
FEE_PCT = _f("FEE_PCT", "0.055")
SLIPPAGE_PCT = _f("SLIPPAGE_PCT", "0.07")
EVAL_CHECK_INTERVAL_SECONDS = _i("EVAL_CHECK_INTERVAL_SECONDS", "300")
BACKTEST_TOP_N = _i("BACKTEST_TOP_N", "12")

DATABASE_URL = os.environ.get("DATABASE_URL", "")
DB_PATH = os.environ.get("DB_PATH", "nozik.db")

DAILY_REPORT_HOUR_UTC = _i("DAILY_REPORT_HOUR_UTC", "6")
WEEKLY_REPORT_WEEKDAY = _i("WEEKLY_REPORT_WEEKDAY", "0")
PORT = _i("PORT", "10000")
SELF_PING_URL = os.environ.get("RENDER_EXTERNAL_URL", "")
SELF_PING_INTERVAL_SECONDS = _i("SELF_PING_INTERVAL_SECONDS", "240")

WEBAPP_URL = (os.environ.get("WEBAPP_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/")
USE_WEBAPP = _b("USE_WEBAPP", "1") and WEBAPP_URL.startswith("https://")

PUMP_NEWCOIN_ALLOW = _b("PUMP_NEWCOIN_ALLOW", "1")
PUMP_NEWCOIN_PENALTY = _f("PUMP_NEWCOIN_PENALTY", "8")
PUMP_LINE_BUFFER = _f("PUMP_LINE_BUFFER", "0.01")
PUMP_TREND_AGAINST_PENALTY = 14.0
PUMP_TREND_BROKEN_PENALTY = 6.0

REPLY_TO_SIGNAL = _b("REPLY_TO_SIGNAL", "1")
PIN_ACTIVE_SIGNALS = _b("PIN_ACTIVE_SIGNALS", "0")
PUMP_PAUSE_AFTER_SL = _i("PUMP_PAUSE_AFTER_SL", "3")
PUMP_PAUSE_SECONDS = _i("PUMP_PAUSE_SECONDS", "3600")
STATS_TZ_OFFSET = _i("STATS_TZ_OFFSET", "5")

PUMP_TRAIL_MIN_GAP_SEC = _i("PUMP_TRAIL_MIN_GAP_SEC", "600")
PUMP_TRAIL_MAX_MSGS = _i("PUMP_TRAIL_MAX_MSGS", "4")

PUMP_PRE = _b("PUMP_PRE", "1")
PUMP_PRE_OI_PCT = _f("PUMP_PRE_OI_PCT", "3.0")
PUMP_PRE_PRICE_PCT = _f("PUMP_PRE_PRICE_PCT", "1.0")
PUMP_PRE_MIN_OI_USD = _f("PUMP_PRE_MIN_OI_USD", "300000")
PUMP_PRE_STANDALONE = _b("PUMP_PRE_STANDALONE", "0")
PUMP_PRE_NOTE_TTL_SEC = _i("PUMP_PRE_NOTE_TTL_SEC", "5400")
PUMP_PRE_COOLDOWN_SEC = _i("PUMP_PRE_COOLDOWN_SEC", "7200")
PUMP_PRE_MAX_PER_HOUR = _i("PUMP_PRE_MAX_PER_HOUR", "2")

XEX_ENABLED = _b("XEX_ENABLED", "1")
XEX_EXCHANGES = "binance,okx,bitget,gate"
XEX_REFRESH_SECONDS = _i("XEX_REFRESH_SECONDS", "60")
XEX_BONUS = _i("XEX_BONUS", "6")
XEX_PENALTY = _i("XEX_PENALTY", "8")
XEX_REJECT_ONLY_BYBIT = False

PUMP_WORKERS = _i("PUMP_WORKERS", "4")
PUMP_BACKTEST_BARS = _i("PUMP_BACKTEST_BARS", "2880")
PUMP_SEND_CHART = _b("PUMP_SEND_CHART", "0")

# Qolgan o'zgarmas texnik parametrlar
PUMP_CORR_HIGH = 0.6
PUMP_CORR_LOW = 0.3
PUMP_MAX_SPREAD_PCT = 0.50
PUMP_MAX_WICK_FRAC = 0.60
PUMP_FUNDING_EXTREME = 0.10
PUMP_OB_GOOD = 0.58
PUMP_OB_BAD = 0.35
PUMP_MOVE_3M_PCT = 1.8  
PUMP_FAST_VOL_X = 3.5  
PUMP_VOL_X = 2.5
PUMP_LS_CROWDED = 0.70
PUMP_LS_FUEL = 0.40
PUMP_LIQ_MIN_USD = 25000
PUMP_LIQ_WINDOW_SEC = 300

# --- Chatni avtomatik tozalash ---
MSG_CLEANUP = _b("MSG_CLEANUP", "1")          # 1 = yoqilgan
MSG_TTL_HOURS = _i("MSG_TTL_HOURS", "24")     # signal yopilgandan keyin necha soatdan so'ng o'chiriladi

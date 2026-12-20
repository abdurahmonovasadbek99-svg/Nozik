import os


def _f(n, d): return float(os.getenv(n, d))
def _i(n, d): return int(os.getenv(n, d))
def _l(n, d): return [float(x) for x in os.getenv(n, d).split(",")]


# ---- Telegram ----
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "")
# Bir nechta admin: CHAT_ID=111,222  (birinchisi - asosiy admin)
CHAT_IDS = [x.strip() for x in CHAT_ID.split(",") if x.strip()]
# Ixtiyoriy: foydalanuvchi /start KOD yozib o'zi obuna bo'ladi
ACCESS_CODE = os.getenv("ACCESS_CODE", "").strip()

# ---- Server / saqlash ----
PORT = _i("PORT", 10000)
DATA_DIR = os.getenv("DATA_DIR", "./data")
TZ_OFFSET = _i("TZ_OFFSET", 5)            # O'zbekiston UTC+5
REPORT_TIME = os.getenv("REPORT_TIME", "23:55")
CLEAN_CHAT = os.getenv("CLEAN_CHAT", "1") == "1"

# ---- Binance Futures ----
BINANCE_REST = os.getenv("BINANCE_REST", "https://fapi.binance.com")
WS_URLS = [
    os.getenv("WS_URL", "wss://fstream.binance.com/market/ws/!miniTicker@arr"),
    "wss://fstream.binance.com/ws/!miniTicker@arr",
]

# ---- Filtrlar (foizlar % da) ----
MIN_VOL_24H = _f("MIN_VOL_24H", 3_000_000)   # sutkalik hajm, USDT
SCAN_INTERVAL = _f("SCAN_INTERVAL", 3)       # soniya
PRE_MOVE = _f("PRE_MOVE", 1.2)               # 3 daqiqada nomzod bo'lish chegarasi
PRE_MOVE_1M = _f("PRE_MOVE_1M", 0.7)         # 1 daqiqada nomzod bo'lish chegarasi (erta ushlash)
MAX_CANDIDATES = _i("MAX_CANDIDATES", 12)
VOL_RATIO = _f("VOL_RATIO", 2.5)             # hajm o'rtachadan necha baravar
MIN_SCORE = _f("MIN_SCORE", 62)
COOLDOWN_MIN = _i("COOLDOWN_MIN", 20)        # bir coin uchun qayta signal
MAX_ACTIVE = 1                               # bir vaqtda faqat 1 ta signal
EXT_MAX = _f("EXT_MAX", 5.0)                 # EMA20 dan maksimal uzoqlik (%): undan ko'p - kech

# ---- PUMP (LONG) mantig'i ----
PUMP_MOVE = _f("PUMP_MOVE", 2.0)             # 5 ta shamda minimal ko'tarilish
IMP_MOVE = _f("IMP_MOVE", 1.3)               # yoki 2 ta 1m shamda (erta impuls)
PUMP_MAX = _f("PUMP_MAX", 6.0)               # undan ko'p bo'lsa - kech
SL_MIN_L = _f("SL_MIN_L", 1.1)
SL_MAX_L = _f("SL_MAX_L", 2.0)

# ---- DUMP (SHORT) mantig'i ----
DUMP_MOVE = _f("DUMP_MOVE", 2.0)
DUMP_MAX = _f("DUMP_MAX", 6.0)
SL_MIN_S = _f("SL_MIN_S", 1.3)               # short'da stop kengroq (soyalar uchun)
SL_MAX_S = _f("SL_MAX_S", 2.2)

# ---- Chiqish profillari (exits.py): LIVE_PROFILE - signalda ko'rsatiladigan, qolganlari nazariy ----
LIVE_PROFILE = os.getenv("LIVE_PROFILE", "B").strip().upper()

# ---- Savdo hisobi ----
LEVERAGE = _i("LEVERAGE", 10)
FEE_PCT = _f("FEE_PCT", 0.08)                # kirish+chiqish taker komissiyasi
MAX_TRADE_MIN = _i("MAX_TRADE_MIN", 25)      # vaqt tugasa yopiladi

# ---- Birjalarni solishtirish ----
COMPARE_EXCHANGES = os.getenv("COMPARE_EXCHANGES", "bybit,okx,gate").split(",")
EXCH_POLL = _f("EXCH_POLL", 6)

# ---- Open Interest (OI) ----
OI_UP = _f("OI_UP", 1.0)            # 15 daqiqada OI shundan ko'p o'sса - tasdiq
OI_DOWN = _f("OI_DOWN", 2.0)        # OI shundan ko'p tushsa - jarima
OI_BONUS = _f("OI_BONUS", 6)
OI_PENALTY = _f("OI_PENALTY", 6)

EX_NAMES = {"bybit": "Bybit", "okx": "OKX", "gate": "Gate"}

# ---- Binance ulushi (boshqa birjalarda hajm ko'p bo'lsa) ----
BN_SHARE_MIN = _f("BN_SHARE_MIN", 25)        # Binance ulushi shundan past bo'lsa ogohlantirish
BN_SHARE_PENALTY = _f("BN_SHARE_PENALTY", 8) # va ball shuncha kamayadi (100 = deyarli o'tkazib yuboradi)

# OI zaxira manbalari: Binance OI bermasa, shu birjalardan olinadi (tartib bilan)
OI_FALLBACK = [x.strip() for x in os.getenv("OI_FALLBACK", "bybit,gate").split(",") if x.strip()]

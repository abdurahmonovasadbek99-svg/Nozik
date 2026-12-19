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
MIN_VOL_24H = _f("MIN_VOL_24H", 5_000_000)   # sutkalik hajm, USDT
SCAN_INTERVAL = _f("SCAN_INTERVAL", 4)       # soniya
PRE_MOVE = _f("PRE_MOVE", 1.8)               # 3 daqiqada nomzod bo'lish chegarasi
MAX_CANDIDATES = _i("MAX_CANDIDATES", 8)
VOL_RATIO = _f("VOL_RATIO", 3.0)             # hajm o'rtachadan necha baravar
MIN_SCORE = _f("MIN_SCORE", 70)
COOLDOWN_MIN = _i("COOLDOWN_MIN", 30)        # bir coin uchun qayta signal
MAX_ACTIVE = 1                               # bir vaqtda faqat 1 ta signal

# ---- PUMP (LONG) mantig'i ----
PUMP_MOVE = _f("PUMP_MOVE", 3.0)             # 5 ta shamda minimal ko'tarilish
PUMP_MAX = _f("PUMP_MAX", 12.0)              # undan ko'p bo'lsa - kech
SL_MIN_L = _f("SL_MIN_L", 1.2)
SL_MAX_L = _f("SL_MAX_L", 2.2)
TPS_PUMP = _l("TPS_PUMP", "2,4,7")

# ---- DUMP (SHORT) mantig'i ----
DUMP_MOVE = _f("DUMP_MOVE", 3.0)
DUMP_MAX = _f("DUMP_MAX", 12.0)
SL_MIN_S = _f("SL_MIN_S", 1.5)               # short'da stop kengroq (soyalar uchun)
SL_MAX_S = _f("SL_MAX_S", 2.6)
TPS_DUMP = _l("TPS_DUMP", "2,4,7")

# ---- Savdo hisobi ----
LEVERAGE = _i("LEVERAGE", 10)
FEE_PCT = _f("FEE_PCT", 0.08)                # kirish+chiqish taker komissiyasi
TP_SPLIT = _l("TP_SPLIT", "0.4,0.3,0.3")     # TP1/TP2/TP3 da yopiladigan ulush
MAX_TRADE_MIN = _i("MAX_TRADE_MIN", 45)      # vaqt tugasa yopiladi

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

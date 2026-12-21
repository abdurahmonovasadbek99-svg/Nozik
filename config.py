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
LIVE_PROFILE = os.getenv("LIVE_PROFILE", "E").strip().upper()

# ---- Savdo hisobi ----
LEVERAGE = _i("LEVERAGE", 10)
FEE_PCT = _f("FEE_PCT", 0.08)                # kirish+chiqish taker komissiyasi
MAX_TRADE_MIN = _i("MAX_TRADE_MIN", 25)      # vaqt tugasa yopiladi

# ---- Birjalarni solishtirish ----
COMPARE_EXCHANGES = [x.strip() for x in os.getenv("COMPARE_EXCHANGES", "okx,gate").split(",") if x.strip() != "bybit"]
BYBIT_REST = os.getenv("BYBIT_REST", "https://api.bybit.com")
TICK_POLL = _f("TICK_POLL", 2)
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

# ---- Avto-savdo (Binance Futures, trader.py) ----
# Standart: O'CHIQ. Yoqish uchun TRADING_ENABLED=1 va API kalitlar kerak.
TRADING_ENABLED = os.getenv("TRADING_ENABLED", "0") == "1"
BINANCE_TESTNET = os.getenv("BINANCE_TESTNET", "1") == "1"   # standart: testnet (soxta pul)
LIVE_CONFIRM = os.getenv("LIVE_CONFIRM", "").strip()          # real pul uchun aynan "YES" yozilishi shart
API_KEY = os.getenv("BINANCE_API_KEY", "").strip()
API_SECRET = os.getenv("BINANCE_API_SECRET", "").strip()          # HMAC kalit (IP ro'yxati kerak)
PRIVATE_KEY = os.getenv("BINANCE_PRIVATE_KEY", "").strip()        # Ed25519 maxfiy kalit (o'zingiz yaratgan, IP kerak emas)
TRADE_REST = os.getenv("TRADE_REST") or ("https://testnet.binancefuture.com" if BINANCE_TESTNET
                                          else "https://fapi.binance.com")

RISK_PCT = _f("RISK_PCT", 2.0)                  # bitta savdoda stopda yo'qotiladigan summa, depozitning %
MAX_MARGIN_PCT = _f("MAX_MARGIN_PCT", 90)       # depozitning shuncha %idan ko'pi marjaga ishlatilmaydi
LIQ_SAFETY = _f("LIQ_SAFETY", 3.0)              # likvidatsiya narxi stopdan kamida shuncha baravar uzoq
MIN_LEVERAGE = _i("MIN_LEVERAGE", 2)
MAX_LEVERAGE = _i("MAX_LEVERAGE", 15)
DAILY_LOSS_PCT = _f("DAILY_LOSS_PCT", 5.0)      # kunlik zarar limiti (depozitning %), yetsa kun bo'yi to'xtaydi
MAX_LOSS_STREAK = _i("MAX_LOSS_STREAK", 3)      # ketma-ket zarar - qo'lda /resume gacha to'xtaydi
MIN_EQUITY = _f("MIN_EQUITY", 5.0)              # balans shundan past bo'lsa savdo yo'q
LIVE_MIN_VOL = _f("LIVE_MIN_VOL", 5_000_000)    # real savdo uchun sutkalik hajm minimumi
MAX_SPREAD_PCT = _f("MAX_SPREAD_PCT", 0.15)     # bid/ask farqi shundan katta bo'lsa kirilmaydi
ENTRY_SLIP_PCT = _f("ENTRY_SLIP_PCT", 0.15)     # kirishda maksimal sirpanish (IOC limit)
MAX_DRIFT_PCT = _f("MAX_DRIFT_PCT", 0.4)        # narx signaldan shuncha %ga yomon tomonga ketgan bo'lsa - kech
LIVE_MODES = [x.strip() for x in os.getenv("LIVE_MODES", "1m,5m").split(",") if x.strip()]  # real savdo faqat shu rejimlarda (1m,5m)
TP2_PCT = _f("TP2_PCT", 3.0)                  # D profilida ikkinchi maqsad (%)
# ---- E profili (narvon): qisman yopish yo'q, stop pog'onali ko'tariladi, oxirgi TP da 100% yopiladi ----
LADDER_TPS = _l("LADDER_TPS", "1.5,3,4.5,6,8")[:5]     # maksimum 5 ta maqsad (%)
LADDER_BE_AT = _f("LADDER_BE_AT", 0.8)                  # shu foyda ko'rilganda stop kirish nuqtasiga ko'chadi
LADDER_BE_LOCK = _f("LADDER_BE_LOCK", 0.1)              # kirishdan biroz yuqorida (komissiyani qoplash)

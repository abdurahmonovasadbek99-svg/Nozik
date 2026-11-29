"""
Nozik Bot v4 (AMD) - Configuration
Barcha maxfiy kalitlar Render.com Environment Variables orqali beriladi.
Hech qachon kalitlarni kodga yozmang!
"""
import os


def _parse_admin_ids(raw: str) -> list:
    ids = []
    for x in raw.split(","):
        x = x.strip()
        if not x:
            continue
        try:
            ids.append(int(x))
        except ValueError:
            pass
    return ids


def _f(name: str, default: str) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _i(name: str, default: str) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return int(default)


# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ADMIN_CHAT_IDS = _parse_admin_ids(os.environ.get("ADMIN_CHAT_IDS", ""))

# --- AMD strategiyasi ---
ALERT_THRESHOLD = _i("ALERT_THRESHOLD", "62")
ALERT_COOLDOWN_SECONDS = _i("ALERT_COOLDOWN_SECONDS", "7200")
MAX_RISK_PCT = _f("MAX_RISK_PCT", "5")
SCAN_INTERVAL_SECONDS = _i("SCAN_INTERVAL_SECONDS", "300")

# MSS/FVG: 1 bo'lsa kamida bittasi bo'lmagan signal umuman yuborilmaydi.
# 0 bo'lsa — faqat ballga ta'sir qiladi (+6 / +6 / yo'q bo'lsa -6).
REQUIRE_STRUCTURE = os.environ.get("REQUIRE_STRUCTURE", "0") == "1"

# --- Universe (v7.2): HAMMA USDT futures, 24s oboroti >= 2M (BTC/ETH/yirik coinlar ham) ---
MIN_24H_TURNOVER_USDT = _f("MIN_24H_TURNOVER_USDT", "2000000")      # v7.2: 500K -> 2M
MAX_24H_TURNOVER_USDT = _f("MAX_24H_TURNOVER_USDT", "100000000000") # v7.2: 300M -> deyarli cheksiz (BTC/ETH kiradi)
# 1: BTC/ETH/SOL... kabi yirik coinlar ham skanerlanadi. 0: eski rejim (faqat kichik tokenlar).
INCLUDE_MAJORS = os.environ.get("INCLUDE_MAJORS", "1") == "1"
MAX_CANDIDATES_PER_SCAN = _i("MAX_CANDIDATES_PER_SCAN", "400")
EXCLUDE_SYMBOLS = [
    s.strip() for s in os.environ.get("EXCLUDE_SYMBOLS", "").split(",") if s.strip()
]

# --- BTC filtri ---
USE_BTC_FILTER = os.environ.get("USE_BTC_FILTER", "1") == "1"

# --- Pump/Dump detektori (AMD'dan ALOHIDA modul: signals/pump_detector.py) ---
USE_PUMP_DETECTOR = os.environ.get("USE_PUMP_DETECTOR", "1") == "1"
PUMP_SCAN_INTERVAL_SECONDS = _i("PUMP_SCAN_INTERVAL_SECONDS", "90")
PUMP_MIN_TURNOVER_USDT = _f("PUMP_MIN_TURNOVER_USDT", "2000000")      # v7.2: 1M -> 2M
PUMP_MAX_TURNOVER_USDT = _f("PUMP_MAX_TURNOVER_USDT", "100000000000") # v7.2: cheksiz
# v7.2: yirik coinlar sekinroq harakatlanadi — 5m/15m pump chegarasi oborotga qarab kamaytiriladi
# (>=100M: x0.8, >=300M: x0.6, >=1B: x0.45, >=3B: x0.35). 0 = hamma coinga bir xil chegara.
PUMP_SIZE_SCALE = os.environ.get("PUMP_SIZE_SCALE", "1") == "1"
PUMP_MOVE_5M_PCT = _f("PUMP_MOVE_5M_PCT", "3")        # 5 daqiqada shuncha % harakat
PUMP_MOVE_15M_PCT = _f("PUMP_MOVE_15M_PCT", "5")      # yoki 15 daqiqada shuncha %
PUMP_VOL_X = _f("PUMP_VOL_X", "3")                    # hajm oddiydan necha marta oshgan bo'lishi kerak
PUMP_MAX_EXT_PCT = _f("PUMP_MAX_EXT_PCT", "15")       # 30 daqiqada shundan ko'p ketgan bo'lsa - kech
PUMP_MAX_RISK_PCT = _f("PUMP_MAX_RISK_PCT", "5")      # taxminiy SL masofasi shundan katta bo'lsa - o'tkazib yuboriladi
PUMP_MIN_SCORE = _i("PUMP_MIN_SCORE", "70")
PUMP_COOLDOWN_SECONDS = _i("PUMP_COOLDOWN_SECONDS", "1800")   # bir coin, bir yo'nalish
PUMP_MIN_WINDOW_TURNOVER_USDT = _f("PUMP_MIN_WINDOW_TURNOVER_USDT", "30000")  # oxirgi 5 daq. oborot (noto'g'ri tezlik filtri)
PUMP_MAX_ALERTS_PER_SCAN = _i("PUMP_MAX_ALERTS_PER_SCAN", "2")
PUMP_MAX_ALERTS_PER_HOUR = _i("PUMP_MAX_ALERTS_PER_HOUR", "8")   # bozor qulaganda spamdan himoya
PUMP_MAX_CANDIDATES = _i("PUMP_MAX_CANDIDATES", "15")          # bir skanda 1m shamlari tekshiriladigan max coin
PUMP_EXPIRE_CANDLES = _i("PUMP_EXPIRE_CANDLES", "24")          # 5m shamlar: 24 = 2 soat
PUMP_STRICT = os.environ.get("PUMP_STRICT", "1") == "1"       # qat'iy rejim: faqat aniq harakat (tavsiya)
PUMP_BREAKOUT_HOURS = _i("PUMP_BREAKOUT_HOURS", "6")          # shuncha soatlik diapazon chegarasi buzilishi kerak
# --- v6.2: sifat filtrlari (SL urilish ulushini kamaytirish) ---
PUMP_TREND_FILTER = os.environ.get("PUMP_TREND_FILTER", "1") == "1"   # 1h EMA + trend chizig'iga qarshi signal yo'q
PUMP_MIN_PULLBACK = _f("PUMP_MIN_PULLBACK", "0.25")   # impulsda kamida shuncha ulush orqaga qaytish bo'lishi kerak (0 = o'chiq). Vertikal "blow-off" cho'qqiga kirmaslik
PUMP_SL_ATR = _f("PUMP_SL_ATR", "1.0")                # SL ni 1m ATR ning shuncha ulushiga kengaytirish (stop-hunt shovqini)
PUMP_MAX_COST_R = _f("PUMP_MAX_COST_R", "0.12")       # komissiya+slippage shu R dan oshsa signal yo'q (risk juda kichik)
PUMP_BTC_PENALTY = _i("PUMP_BTC_PENALTY", "15")       # BTC rejimiga qarshi signal ballidan ayriladigan
PUMP_SL_COOLDOWN_SECONDS = _i("PUMP_SL_COOLDOWN_SECONDS", "7200")  # SL urgan coin+yo'nalishga qayta kirmaslik
# --- TP3: faqat KUCHLI impulsda (3 ta TP: 40/30/30, TP1 da SL->BE, TP2 da SL->TP1) ---
PUMP_TP3_ENABLED = os.environ.get("PUMP_TP3_ENABLED", "1") == "1"
PUMP_TP3_RR = _f("PUMP_TP3_RR", "3")                  # TP3 = kirishdan shuncha R
PUMP_TP3_MIN_SCORE = _i("PUMP_TP3_MIN_SCORE", "80")   # kuchli impuls: ball
PUMP_TP3_VOL_X = _f("PUMP_TP3_VOL_X", "5")            # kuchli impuls: hajm oddiydan kamida shuncha marta
PUMP_SEND_CHART = os.environ.get("PUMP_SEND_CHART", "1") == "1"  # xabarga grafik biriktirish
PUMP_BACKTEST_BARS = _i("PUMP_BACKTEST_BARS", "2880")         # 1m shamlar: 2880 = 2 kun (Render bepul tarifi uchun)

# --- v6.4: pump/dump sifati (BTC beta/residual, spread, ATR, bosim, funding, orderbook) ---
PUMP_USE_BTC_BETA = os.environ.get("PUMP_USE_BTC_BETA", "1") == "1"      # har coin uchun BTC korrelyatsiya/beta
PUMP_CORR_HIGH = _f("PUMP_CORR_HIGH", "0.6")          # shundan yuqori: BTC filtri to'liq
PUMP_CORR_LOW = _f("PUMP_CORR_LOW", "0.3")            # shundan past: coin BTC'ga bog'liq emas — BTC filtri o'chadi
PUMP_RESID_MIN_RATIO = _f("PUMP_RESID_MIN_RATIO", "0.6")   # BTC ta'siri ayirilgach harakat chegaraning shuncha ulushidan kam bo'lsa — rad (0 = o'chiq)
PUMP_BTC_FLASH_PCT = _f("PUMP_BTC_FLASH_PCT", "0.7")  # BTC 5m da shuncha % qarshi yursa va corr yuqori bo'lsa — blok (0 = o'chiq)
PUMP_MAX_SPREAD_PCT = _f("PUMP_MAX_SPREAD_PCT", "0.30")    # bid/ask spread shundan keng bo'lsa — rad (0 = o'chiq)
PUMP_MIN_ATR_MULT = _f("PUMP_MIN_ATR_MULT", "3")      # harakat bazaviy 1m ATR dan kamida shuncha marta katta (0 = o'chiq)
PUMP_MIN_PRESSURE = _f("PUMP_MIN_PRESSURE", "0.10")   # sotib olish/sotish bosimi (-1..+1), strict rejimda minimal (taker/CVD o'rniga sham bo'yicha baho)
PUMP_MAX_WICK_FRAC = _f("PUMP_MAX_WICK_FRAC", "0.60") # oxirgi 2 shamda qarshi soya shamning shuncha ulushidan katta bo'lsa — rad (0 = o'chiq)
PUMP_FUNDING_EXTREME = _f("PUMP_FUNDING_EXTREME", "0.10")  # funding (%) shundan oshsa (harakat tomonida) — ball ayiriladi
PUMP_USE_ORDERBOOK = os.environ.get("PUMP_USE_ORDERBOOK", "1") == "1"    # yakuniy signal oldidan orderbook tengligi (1 ta qo'shimcha so'rov)
PUMP_OB_GOOD = _f("PUMP_OB_GOOD", "0.58")             # harakat tomonidagi bid/ask ulushi >= shu: +5 ball
PUMP_OB_BAD = _f("PUMP_OB_BAD", "0.35")               # <= shu: -5 ball

# --- Haqiqiy xarajatlar (BIR TOMON uchun, %). Backtest va statistika R'dan ayriladi ---
# Bybit USDT-perp taker ~0.055%. Slippage kichik tokenlarda 0.05-0.15% bo'lishi mumkin.
FEE_PCT = _f("FEE_PCT", "0.055")
SLIPPAGE_PCT = _f("SLIPPAGE_PCT", "0.07")

# --- "Poezdga yetib olish" filtri ---
# Signal kelgan paytdagi narx kirishdan TP tomonga shuncha R dan ko'p ketgan bo'lsa,
# signal o'tkazib yuboriladi (kirish narxi eskirgan; RR buzilgan).
MAX_CHASE_R = _f("MAX_CHASE_R", "0.8")

# --- Signal natijasini kuzatish ---
EXPIRE_CANDLES = _i("EXPIRE_CANDLES", "48")          # 15m uchun: 48 = 12 soat
EVAL_CHECK_INTERVAL_SECONDS = _i("EVAL_CHECK_INTERVAL_SECONDS", "300")

# --- Backtest ---
BACKTEST_BARS = _i("BACKTEST_BARS", "3000")          # 15m uchun ~31 kun
BACKTEST_TOP_N = _i("BACKTEST_TOP_N", "12")          # /backtest_top nechta token

# --- Ma'lumotlar bazasi ---
# DATABASE_URL berilsa — PostgreSQL (doimiy, tavsiya etiladi). Aks holda SQLite fayli
# (Render bepul tarifda har redeploy'da o'chadi).
DATABASE_URL = os.environ.get("DATABASE_URL", "")
DB_PATH = os.environ.get("DB_PATH", "nozik.db")

# --- Davriy hisobotlar (UTC bo'yicha soat, 0-23) ---
DAILY_REPORT_HOUR_UTC = _i("DAILY_REPORT_HOUR_UTC", "6")
WEEKLY_REPORT_WEEKDAY = _i("WEEKLY_REPORT_WEEKDAY", "0")  # 0=Dushanba

# --- Health check server porti (Render uchun) ---
PORT = _i("PORT", "10000")

# --- O'z-o'ziga ping ---
SELF_PING_URL = os.environ.get("RENDER_EXTERNAL_URL", "")
SELF_PING_INTERVAL_SECONDS = _i("SELF_PING_INTERVAL_SECONDS", "240")

# --- Telegram Mini App (jonli grafik tugmasi signal rasmi ostida) ---
# Manzil HTTPS bo'lishi shart. Render'da RENDER_EXTERNAL_URL avtomatik; boshqa joyda WEBAPP_URL bering.
WEBAPP_URL = (os.environ.get("WEBAPP_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/")
USE_WEBAPP = os.environ.get("USE_WEBAPP", "1") == "1" and WEBAPP_URL.startswith("https://")


# --- v6.6: trend filtri teshiklarini yopish ---
PUMP_REQUIRE_TREND_DATA = os.environ.get("PUMP_REQUIRE_TREND_DATA", "1") == "1"   # 1h ma'lumot yetarli bo'lmasa (yangi coin) — signal yo'q
# --- v7.3 ---
PUMP_NEWCOIN_ALLOW = os.environ.get("PUMP_NEWCOIN_ALLOW", "1") == "1"      # yangi coin (1h <55 sham): rad etmaydi, ballni kamaytiradi
PUMP_NEWCOIN_PENALTY = _f("PUMP_NEWCOIN_PENALTY", "8")                     # yangi coin uchun ball jarimasi
PUMP_BASE_MINUTES = _i("PUMP_BASE_MINUTES", "240")                         # hajm bazasi oynasi (1m shamlar); oldin 40
PUMP_BASE_TRIM = _f("PUMP_BASE_TRIM", "0.30")                              # baza hisobida eng baland shuncha ulush tashlanadi (oldin 0.10)
PUMP_ATR_WINDOW = _i("PUMP_ATR_WINDOW", "120")                             # ATR bazasi oynasi (1m shamlar); oldin 14
PUMP_ALLOW_REVERSAL = os.environ.get("PUMP_ALLOW_REVERSAL", "0") == "1"           # 0 = 1h EMA trendiga qarshi signal HAR DOIM bloklanadi (chiziq buzilsa ham)
PUMP_LINE_BUFFER = _f("PUMP_LINE_BUFFER", "0.01")                                 # trend chizig'i buzilishi bufer (0.01 = 1%)

# --- v6.5: signalga bog'lab yuborish, MFE/MAE, erta chiqish, SL-pauza ---
REPLY_TO_SIGNAL = os.environ.get("REPLY_TO_SIGNAL", "1") == "1"        # TP/SL/o'zgarish xabarlari asl signalga reply bo'lib boradi
PIN_ACTIVE_SIGNALS = os.environ.get("PIN_ACTIVE_SIGNALS", "1") == "1"  # ochiq signalni "zakrepit" qilish, yopilganda olib tashlash
PUMP_STALE_CANDLES = _i("PUMP_STALE_CANDLES", "0")                    # 5m shamlar; 0 = o'chiq. Masalan 12 = 1 soat
PUMP_STALE_MIN_MFE_R = _f("PUMP_STALE_MIN_MFE_R", "0.5")              # shu muddatda narx kamida shuncha R ga bormagan bo'lsa - erta chiqish
PUMP_PAUSE_AFTER_SL = _i("PUMP_PAUSE_AFTER_SL", "3")                  # ketma-ket shuncha SL bo'lsa pump signallari pauza (0 = o'chiq)
PUMP_PAUSE_SECONDS = _i("PUMP_PAUSE_SECONDS", "3600")
STATS_TZ_OFFSET = _i("STATS_TZ_OFFSET", "5")                          # soat bo'yicha tahlil uchun (5 = Toshkent)


# --- v6.8: pump kuchi kuzatuvi (SL/TP surish maslahatlari) ---
PUMP_TRAIL = os.environ.get("PUMP_TRAIL", "1") == "1"                  # ochiq signalda kuch o'lchash va SL/TP maslahati
PUMP_TRAIL_MIN_GAP_SEC = _i("PUMP_TRAIL_MIN_GAP_SEC", "600")           # bir signal bo'yicha maslahatlar orasidagi minimal pauza
PUMP_TRAIL_MAX_MSGS = _i("PUMP_TRAIL_MAX_MSGS", "6")                   # bir signal uchun maksimal maslahat soni
PUMP_TRAIL_MIN_R = _f("PUMP_TRAIL_MIN_R", "0.4")                       # kamida shuncha R foyda bo'lgandagina maslahat

# --- v6.9: bozor konteksti (taker hajmi, L/S ratio, likvidatsiyalar, OI/funding) ---
PUMP_USE_CTX = os.environ.get("PUMP_USE_CTX", "1") == "1"            # yakuniy signal oldidan taker hajmi + L/S ratio (2 ta so'rov)
PUMP_USE_LIQ = os.environ.get("PUMP_USE_LIQ", "1") == "1"            # likvidatsiya oqimi ballga ta'sir qilsin
USE_LIQ_STREAM = os.environ.get("USE_LIQ_STREAM", "1") == "1"        # Binance likvidatsiya WebSocket (bitta ulanish; qayta ishga tushganda qo'llanadi)
PUMP_TAKER_GOOD = _f("PUMP_TAKER_GOOD", "0.58")                      # harakat tomonidagi taker ulushi >= bu: +5
PUMP_TAKER_BAD = _f("PUMP_TAKER_BAD", "0.45")                        # <= bu: -6
PUMP_TAKER_REJECT = _f("PUMP_TAKER_REJECT", "0.38")                  # strict rejimda <= bu: signal rad
PUMP_LS_CROWDED = _f("PUMP_LS_CROWDED", "0.70")                      # akkauntlarning shuncha ulushi harakat tomonida: olomon, -4
PUMP_LS_FUEL = _f("PUMP_LS_FUEL", "0.40")                            # <= bu: ko'pchilik qarshi tomonda (squeeze yoqilg'isi), +3
PUMP_LIQ_MIN_USD = _f("PUMP_LIQ_MIN_USD", "25000")                   # likvidatsiya ta'sir qilishi uchun minimal yig'indi (USD)
PUMP_LIQ_WINDOW_SEC = _i("PUMP_LIQ_WINDOW_SEC", "300")
# "OI o'syapti, narx tinch" — impuls oldidan ogohlantirish (signal EMAS, SL/TP yo'q)
PUMP_PRE = os.environ.get("PUMP_PRE", "1") == "1"
PUMP_PRE_OI_PCT = _f("PUMP_PRE_OI_PCT", "3.0")                       # ~15 daqiqada OI kamida shuncha % o'sdi
PUMP_PRE_PRICE_PCT = _f("PUMP_PRE_PRICE_PCT", "1.0")                 # ...narx esa 15 daqiqada shundan kam harakat qildi (+-%)
PUMP_PRE_MIN_OI_USD = _f("PUMP_PRE_MIN_OI_USD", "300000")            # juda kichik OI shovqin beradi
PUMP_PRE_STANDALONE = os.environ.get("PUMP_PRE_STANDALONE", "0") == "1"   # 0: \"накопление\" alohida yuborilmaydi — shu coin signaliga qator bo'lib qo'shiladi
PUMP_PRE_NOTE_TTL_SEC = _i("PUMP_PRE_NOTE_TTL_SEC", "5400")               # signalga qo'shish uchun accumulation shuncha vaqt yaroqli
PUMP_PRE_COOLDOWN_SEC = _i("PUMP_PRE_COOLDOWN_SEC", "7200")
PUMP_PRE_MAX_PER_HOUR = _i("PUMP_PRE_MAX_PER_HOUR", "4")
# AMD signallariga OI / funding / L/S / taker konteksti (ballga +-, ko'pi bilan AMD_CTX_MAX_ADJ)
AMD_USE_CTX = os.environ.get("AMD_USE_CTX", "1") == "1"
# --- v7.3: AMD kengaytirilgan tarix + trend chizig'i ---
AMD_HISTORY_BARS = _i("AMD_HISTORY_BARS", "500")                  # har coin uchun olinadigan shamlar (oldin 200)
AMD_MULTI_SCALE = os.environ.get("AMD_MULTI_SCALE", "1") == "1"  # diapazonni 1x/2x/3x oynalarda qidirish (keng konsolidatsiya)
AMD_SWEEP_LOOKBACK = _i("AMD_SWEEP_LOOKBACK", "5")                # sweep tasdiqdan necha sham oldin bo'lishi mumkin (oldin 3)
AMD_SWEEP_MAX_WIDTH_FRAC = _f("AMD_SWEEP_MAX_WIDTH_FRAC", "0.7")  # sweep chuqurligi diapazon kengligining shu ulushidan oshmasin (oldin 0.5)
AMD_TREND_LINE = os.environ.get("AMD_TREND_LINE", "1") == "1"    # HTF trend chizig'i (lower highs / higher lows) ball va kartada
AMD_TREND_BLOCK = os.environ.get("AMD_TREND_BLOCK", "0") == "1"  # 1 = trendga qarshi va chiziq buzilmagan signalni rad etish
AMD_TREND_BONUS = _f("AMD_TREND_BONUS", "8")                     # trend chizig'i buzilsa +ball; trendga qarshi bo'lsa -shu ball
AMD_CTX_MAX_ADJ = _i("AMD_CTX_MAX_ADJ", "10")
AMD_FUNDING_CROWDED = _f("AMD_FUNDING_CROWDED", "0.10")              # % — signal tomonida funding shundan yuqori: olomon, -5
AMD_FUNDING_FUEL = _f("AMD_FUNDING_FUEL", "0.05")                    # % — qarshi tomonda shuncha: squeeze yoqilg'isi, +3

# --- v7.2: boshqa birjalar bilan solishtirish (engine/xex.py) ---
XEX_ENABLED = os.environ.get("XEX_ENABLED", "1") == "1"
XEX_EXCHANGES = os.environ.get("XEX_EXCHANGES", "binance,okx,bitget,gate")   # vergul bilan
XEX_REFRESH_SECONDS = _i("XEX_REFRESH_SECONDS", "60")     # ommaviy ticker yangilash (har birja 1 so'rov)
XEX_BONUS = _i("XEX_BONUS", "6")                          # pump: harakat boshqa birjalarda ham tasdiqlansa +ball
XEX_PENALTY = _i("XEX_PENALTY", "8")                      # pump: faqat Bybit'da yoki boshqalar qarshi bo'lsa -ball
XEX_REJECT_ONLY_BYBIT = os.environ.get("XEX_REJECT_ONLY_BYBIT", "0") == "1"  # 1: faqat-Bybit harakat umuman rad etiladi
AMD_XEX_VOLUME = os.environ.get("AMD_XEX_VOLUME", "1") == "1"  # AMD: hajm tasdig'i Binance+OKX+Bitget+Gate bo'yicha

# --- v7.0: tezlik (parallel so'rovlar) ---
SCAN_WORKERS = _i("SCAN_WORKERS", "4")        # AMD skanerida bir vaqtda nechta so'rov (Bybit limiti: 600/5s — 6 ta xavfsiz)
PUMP_WORKERS = _i("PUMP_WORKERS", "3")        # pump nomzodlarini parallel tekshirish

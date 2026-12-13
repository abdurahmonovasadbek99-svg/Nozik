# Nozik Bot v10.0 (Pump/Dump · Pullback Edition)

> v10.0: TradFi chiqarildi, LIMIT (pullback) kirish, konservativ simulyatsiya, yangi ball, yengillashgan filtrlar. Batafsil: `CHANGES.md` (v10.0). Quyidagi bo'limlar eski versiyalarga tegishli, joriy qiymatlar `config.py` da.

Bybit USDT-perpetual bozoridagi keskin **pump / dump** harakatlarini aniqlab, Telegram orqali signal
(Kirish / SL / TP1 / TP2) yuboruvchi bot. v8.0 da AMD strategiyasi (15m/1h/4h/1d skanerlari) to'liq olib tashlangan.

## v8.5: sozlamalar faqat kod orqali

`/set`, `/params`, `/pd_mode` va `engine/runtime_settings.py` olib tashlandi. Hamma sozlama `config.py` da; o'zgartirish:
GitHub'da `config.py` ni tahrirlang -> Render avtomatik redeploy qiladi. Render'da faqat `TELEGRAM_BOT_TOKEN`,
`ADMIN_CHAT_IDS`, `DATABASE_URL` kerak (eski `PUMP_*` env o'zgaruvchilari endi e'tiborga olinmaydi).

Asosiy qiymatlar: 24s oborot >= 2M USDT, minimal ball 80, BTC filtri yo'q, 1h trendga qarshi signal rad etiladi
(`PUMP_TREND_HARD`), narx +0.5R ga yetsa SL breakeven'ga (`PUMP_BE_AT_R`, 0 = o'chiq).

## Pump/Dump detektori

**v8.1:** yumshoq filtrlar (`PUMP_SOFT=1`) — qat'iy shartlar signalni bloklamaydi, ballni kamaytiradi; 3 daqiqalik tez impuls; V-shakl impuls; ko'proq limit. Batafsil: `CHANGES.md`. 

`signals/pump_detector.py` — qisqa vaqtda keskin narx harakati + hajm sakrashini ushlaydi.
Ikkala yo'nalish: 🚀 PUMP (LONG) va 🩸 DUMP (SHORT).

1. Har 90 soniyada BITTA so'rov (Bybit tickers) — narx/OI snapshotlari xotirada saqlanadi.
   5 daqiqada ≥3% yoki 15 daqiqada ≥5% harakat qilgan coinlar nomzod bo'ladi.
2. Nomzodlar uchun 1m shamlar: hajm ≥ x3 (oddiydan), impuls toza, qaytish ≤40%, 30 daqiqada ≤15% ketgan,
   taxminiy risk ≤5%. Ball (0-100) ≥ 60 bo'lsa — darhol xabar.
3. Ball: harakat kuchi, hajm, OI o'sishi (+), qaytish yo'qligi, BTC trendiga qarshi (−), kech qolganlik (−).

Xabardagi SL = impuls yarmi, TP1 = 1R, TP2 = 2R (taxminiy). Natijalar `tf="pump"` bilan yoziladi va
5m shamlar bilan kuzatiladi.

| Buyruq | Vazifasi |
|---|---|
| `/pd_scan` | Pump/dump skanini hozir ishga tushirish |
| `/pd_check SYMBOL` | Bitta coin: nega signal bor/yo'qligi (har shart ko'rsatiladi) |
| `/pd_stats`, `/pd_detail` | Detektor statistikasi (R hisobida, xarajatlardan keyin) |
| `/pd_why SYMBOL` | Oxirgi ~2 kunda detektor nega signal bermagani |
| `/report` | 24 soat / 7 kunlik hisobot |
| `/xex [SYMBOL]` | Boshqa birjalar (Binance, OKX, Bitget, Gate) holati |
| `/features` | Qaysi ko'rsatkich haqiqatan ishlayotgani (yopilgan signallar bo'yicha) |
| `/settings` | Joriy sozlamalar |
| `/pd_backtest [SYMBOL]` | Detektorni tarixiy 1m ma'lumotda sinash (~5 kun). **Aniqlikni shu bilan o'lchang** |

Sozlamalar (v8.5: FAQAT `config.py` ichida; Render env / Telegram orqali o'zgarmaydi): `USE_PUMP_DETECTOR` (1), `PUMP_SCAN_INTERVAL_SECONDS` (60),
`PUMP_MIN_TURNOVER_USDT` (1000000), `PUMP_MAX_TURNOVER_USDT` (300000000), `PUMP_MOVE_5M_PCT` (3),
`PUMP_MOVE_15M_PCT` (5), `PUMP_VOL_X` (3), `PUMP_MAX_EXT_PCT` (15), `PUMP_MAX_RISK_PCT` (5),
`PUMP_MIN_SCORE` (60), `PUMP_COOLDOWN_SECONDS` (1800), `PUMP_MAX_ALERTS_PER_SCAN` (4),
`PUMP_MAX_ALERTS_PER_HOUR` (15), `PUMP_MAX_CANDIDATES` (25), `PUMP_EXPIRE_CANDLES` (24 = 2 soat),
`PUMP_MIN_WINDOW_TURNOVER_USDT` (30000).

**Qat'iy rejim (`PUMP_STRICT=1`, standart):** signal faqat shunda chiqadi, agar (a) oxirgi 4 shamdan ≥3 tasi va oxirgi
yopilgan sham harakat tomonida bo'lsa, (b) OI ≥2% tushmayotgan bo'lsa (bu yangi talab emas, pozitsiyalar yopilishi),
(c) narx oxirgi `PUMP_BREAKOUT_HOURS` (6) soatlik 5m diapazon chegarasini buzgan bo'lsa (diapazon ichidagi
mahalliy sakrash emas), (d) ball ≥ `PUMP_MIN_SCORE` (70). `/pd_check` har shartni ko'rsatadi.

**Grafik (`PUMP_SEND_CHART=1`):** 720x600 px yengil PNG (~40 KB, ~0.3 s), faqat filtrdan o'tgan alertlarga,
ketma-ket. O'chirish: `PUMP_SEND_CHART=0`.

Eslatma: bot qayta ishga tushganda narx tarixi ~5 daqiqa (15m chegara uchun ~15 daqiqa) yig'iladi.
Bu detektor impuls ogohlantirishi: kech kirish xavfi bor.
Avval 1–2 hafta `/pd_stats` ni kuzating, keyin chegaralarni sozlang.

## v6.5: signalga bog'langan yangiliklar va tahlil

- TP1/TP2/SL/muddat xabarlari asl signal xabariga **reply** bo'lib keladi (`REPLY_TO_SIGNAL=1`). Ixtiyoriy zakrepit: `PIN_ACTIVE_SIGNALS=1`.
- `/pd_detail` — vaqt/ball/yo'nalish bo'yicha va MFE/MAE tahlili.
- `PUMP_STALE_CANDLES` (0=o'chiq) + `PUMP_STALE_MIN_MFE_R` (0.5) — so'ngan impulsdan erta chiqish.
- `PUMP_PAUSE_AFTER_SL` (3) + `PUMP_PAUSE_SECONDS` (3600) — ketma-ket SL dan keyin pauza.
- `STATS_TZ_OFFSET` (5) — tahlildagi soat mintaqasi.

## Render sozlamalari

- Start Command: `python bot.py`, `PYTHON_VERSION` = `3.11.9`
- Majburiy: `TELEGRAM_BOT_TOKEN`, `ADMIN_CHAT_IDS`
- **Tavsiya: `DATABASE_URL`** — doimiy PostgreSQL (Neon / Supabase bepul tarifi). Busiz statistika
  va cooldown har redeploy'da o'chadi.
- Region: Bybit AQSh hududidan 403 beradi — Singapore yoki Frankfurt tanlang (403 logda ko'rinadi).
- Ixtiyoriy: `USE_BTC_FILTER`, `INCLUDE_MAJORS`, `EXCLUDE_SYMBOLS`, `FEE_PCT` (0.055), `SLIPPAGE_PCT` (0.07),
  `BACKTEST_TOP_N` (12), `PUMP_WORKERS` (3), `XEX_ENABLED`.
- Eski AMD env o'zgaruvchilari (`ALERT_THRESHOLD`, `SWING_TIMEFRAMES`, `SCAN_INTERVAL_SECONDS` ...) endi ishlatilmaydi — Render'dan o'chirishingiz mumkin.

## Struktura

- `bot.py` — Telegram interfeys, hisobotlar, menyu
- `config.py` — sozlamalar (Render env orqali)
- `signals/pump_detector.py` — pump/dump detektori: skaner, ball, Telegram buyruqlari, baholash joblari
- `engine/bybit.py` — Bybit HTTP va klayn yordamchilari (umumiy)
- `engine/xex.py` — boshqa birjalar bilan solishtirish (Binance, OKX, Bitget, Gate)
- `engine/market_ctx.py` — taker / long-short / likvidatsiya konteksti
- `engine/sim.py` — SL/TP/xarajat qoidalari (evaluator va backtest uchun BIR XIL)
- `engine/evaluator.py` — signal natijasi, statistika, cooldown (DB)
- `engine/db.py` — PostgreSQL / SQLite qatlami
- `engine/tg.py` — xabar yuborish, signalni kuzatish
- `engine/pump_chart.py` — yengil grafik kartasi
- `engine/volatility.py` — BTC bozor rejimi filtri
- `webapp/` — Telegram Mini App (jonli grafik)
- `keepalive.py` — Render bepul tarifda uxlamasligi uchun

## Diqqat

- Hech bir strategiya foyda kafolatlamaydi. Avval `/pd_backtest` va kichik risk bilan sinang.

# v11.0 (2026-12-15) — PUMP va DUMP alohida algoritmlar, "flag" kirish, yangi ball

## Nima uchun (v10 skrinshotlari + kod tahlili)
1. **Ball "sifat" emas, "qizish" o'lchagichi edi.** Hajm, 5m/15m harakat, OI, breakout, taker, stakan, 3 birja tasdig'i —
   hammasi harakat KECH bo'lganda birga o'sadi. PIEVERSE: ×21 hajm, lekin narx atigi +2.3% (hajm katta, siljish kichik =
   sotuvchilar yutib turibdi) -> ball 99 -> kirgach MFE 0.0R, 10 daqiqada SL. Hech bir versiyada (v8.5, v9.1, v10) ball
   natijani ajratmagan (90+ guruh 80-89 dan yaxshi emas).
2. **LIMIT-pullback kirish "teskari tanlov" (adverse selection) yaratadi.** Limit faqat narx tushganda to'ladi. Kuchli impuls
   (yuqori ball) odatda orqaga qaytmaydi -> "missed" (statistikaga kirmaydi). To'ladiganlari — impuls so'nganlari. Past ballli,
   sust pumplar esa limitga tushib qaytadi. Natija: ball oshgani sari FILL bo'lganlar yomonlashadi. Dumplar ham sayoz
   bounce qiladi -> ko'proq "missed" -> shortlar kam.
3. Xarajat: risk 1.8% da har savdoga -0.14R ketadi (v8.5: gross +7.7R, xarajat 6.7R). Min risk 2.0%, max cost 0.13R.
4. Pump va dump bir xil chegara/ball/kirish bilan baholanardi. Dump bounce'lari boshqacha, asosiy xavf — short-sqviz.

## Yangi
- **ENTRY_STYLE="flag" (standart):** impuls -> PAUZA/bounce (pump: >=2 sham, dump: >=1 sham) -> pauza chegarasi sinishi bilan
  BOZOR narxida kirish. Pichoqni ushlamaymiz: kirish faqat pauza ushlab qolgandan keyin. SL = pauza ekstremumi orqasida.
  Impuls hali davom etsa, pauza juda uzoq/chuqur bo'lsa yoki sinish "qochib ketgan" bo'lsa — kirilmaydi.
  Eski uslublar saqlangan: "limit" (v10), "market" (v9) — `/pd_backtest limit`, `/pd_cmp` bilan solishtiring.
- **signals/algo_pump.py** va **signals/algo_dump.py** — har biri o'z `pre()` (qat'iy shartlar) va `score()` (ball) ga ega:
  - PUMP: siqilishdan chiqish, 6s breakout, OI o'sishi, funding qizimagan, olomon hali LONGda emas, sutkada erta bosqich,
    pauzada hajm so'nishi. Rad: sutkada +60%, funding >= +0.20%.
  - DUMP: sutkada oldin o'sib endi sinayotgan coin ("fade") bonus; sutkada -18% dan ko'p tushgan — jarima, -40% — rad;
    funding <= -0.12% (shortlar gavjum, sqviz) — rad; funding musbat = LONGlar gavjum — bonus; sutkalik minimumga yaqin — jarima.
  - Dump uchun trigger yengilroq (1.7%/5m, 2.7%/15m, 1.4%/3m, hajm x2.2), kuzatish muddati 45 daqiqa, "затух" 3 sham.
- **Ball qayta yozildi (30 dan boshlanadi):** harakat/hajm bonusi kichik va cheklangan; CHARCHASH jarimalari: hajm x10+ da
  siljish kichik (yutilish) -10, cho'qqida uzun soya, ext/ATR/1s EMA dan uzoqlik, sutkalik o'sish. Yangi chegara:
  PUMP_MIN_SCORE=58, DUMP_MIN_SCORE=54 (eski 75 bilan solishtirib bo'lmaydi). Daraja: A+ 80, A 70, B 60, C 50.
- **Trigger impuls o'lchamiga qarab** (pauzadan keyin 5m/15m siljish kichrayib qolgani uchun): prefilter ham, evaluate ham
  oxirgi 3/5/15 daqiqadagi MAKSIMAL siljishni o'lchaydi.
- **Soya (shadow) rejim:** chegaradan 14 ball past signallar YUBORILMAYDI, jim kuzatiladi (tf='pdsh', soatiga <=8).
  `/pd_shadow` — real va soya natijasi, ball oraliqlari va LONG/SHORT bo'yicha. Ball haqiqatan ishlayaptimi — shu yerda ko'rinadi.
- `/pd_cmp` — flag/limit/market uslublari bir xil tarixda; `/pd_backtest [flag|limit|market] [SYMBOL]`; backtest endi LONG/SHORT
  alohida ko'rsatadi, har tomon o'z muddati/stale qoidasi bilan.
- Yangi ko'rsatkichlar `/features` ga yoziladi: day_chg, eff (harakat%/hajm×), depth, stretch, compress, pause_vr, chase.
- Tickerdan sutkalik o'zgarish (price24hPcnt) va 24s min/max olinadi.

## O'zgargan sozlamalar
PUMP_MIN_SCORE 75->58 (yangi shkala), PUMP_MIN_RISK_PCT 1.8->2.0, PUMP_MAX_RISK_PCT 6->5, PUMP_MAX_COST_R 0.14->0.13,
PUMP_TP3_MIN_SCORE 80->72, PUMP_PRE_SCORE_SLACK 30->18. Ishlatilmaydigan bo'lib qoldi: PUMP_SOFT, PUMP_STRICT, PUMP_MIN_PULLBACK.

## Sinov va ogohlantirish
Sintetik shamlar bilan: flag/limit/market, pump/dump, rad etish holatlari, charchash jarimasi, soya yozuvi, DB oqimi
(record/evaluate_pending/shadow_text), backtest, formatlar (`tests/`). Jonli Bybit/Telegramda SINALMAGAN.
Winrate/foyda kafolat emas. Toza statistika uchun `/pd_clear all yes`, 3-5 kundan keyin `/pd_shadow`, `/pd_detail`, `/features`.
Skrinshotda 68 ballli signal o'tgan, zipdagi chegara esa 75 edi — Render'dagi kod/config zipdan farq qilgan bo'lishi mumkin;
v11 ni to'liq deploy qilib `/settings` da "v11.0" ko'rinishini tekshiring.

# v10.0 (2026-12-13)

**Standart kirish: `market`** — pump/dump aniqlangan zahoti hozirgi narxda (limit kutilmaydi), skan 30 s. LIMIT-pullback rejimi saqlangan: `PUMP_ENTRY_MODE = "pullback"`.
Market rejimida SL = cho'qqidan `PUMP_SL_IMP_FRAC_MKT` (55%) impuls + ATR.

**Sabab (v9.1, 18 yopilgan savdo):** winrate 27.8%, PF 0.61; barcha savdolar "90+" ball guruhida (ball ajratmaydi);
10 ta "затух/истёк" (o'rtacha MFE 0.22R) — kirish impuls cho'qqisida, ya'ni kech. Tarix: filtr qo'shilgan sari natija yomonlashgan.

**Tuzatilgan xatolar**
- `engine/sim.py`: bir shamda stop ham, TP ham bo'lsa avval STOP hisoblanadi (oldin TP1 birinchi edi — natija optimistik chiqardi).
- `engine/evaluator.py`: breakeven "narx kirish darajasiga tegsa" yoqilib qolardi (`touched_entry`) — endi faqat MFE >= `PUMP_BE_AT_R` bo'lganda.
- `PUMP_MAX_COST_R=0.08` + `PUMP_MAX_RISK_PCT=4` yashirin ravishda risk 3.1–4.0% oynasidan tashqari hamma signalni rad etardi (shu "signal kam" sababi).

**Yangi**
- **Faqat shitcoinlar:** `INCLUDE_MAJORS=0` (BTC, ETH, SOL, XRP, DOGE... va oltin tokenlari chiqarilgan).
- **TradFi chiqarildi** (NVDL, TSLA, XAU... — `engine/bybit.py` ro'yxati; `config.EXCLUDE_TRADFI`, `TRADFI_EXTRA`, `EXCLUDE_SYMBOLS=["NVDLUSDT"]`).
- **LIMIT (pullback) kirish:** `PUMP_ENTRY_MODE="pullback"`. Kirish = cho'qqidan `PUMP_PB_FRAC` (30%) impuls orqaga qaytganda. Signal `wait` holatida,
  `PUMP_PB_WAIT_MIN` (15) daqiqada limitga tushmasa yoki limitga tushmay TP1 ga ketib qolsa — `missed` (statistikaga kirmaydi). Fill/bekor xabari signalga reply bo'lib keladi.
- **SL tuzilmasi:** cho'qqidan `PUMP_SL_IMP_FRAC` (80%) impuls + `PUMP_SL_ATR`×ATR; minimal risk `PUMP_MIN_RISK_PCT` (1.8%) — xarajat R ni yemaydi.
- **Yangi ball:** 20 dan boshlanadi, to'yinmaydi; kuchli harakat/hajm ball qo'shishi cheklangan, "kech/qizib ketgan" jarimalanadi. `PUMP_MIN_SCORE=62` (BOSHLANG'ICH, kalibrlanmagan — `/features` bilan o'lchang).
  Birinchi o'tishda (5m/1h/stakan hali yo'q) chegara `PUMP_PRE_SCORE_SLACK` (30) ga past.

**Filtrlar yengillashtirildi (ko'proq signal):** oborot >=2M, 5m 2.0%, 3m 1.8%, 15m 3.0%, hajm tez impuls x3.5, ext<=10%, risk<=6%, cost<=0.14R, ATR x1.2,
1h trend endi qat'iy rad emas (jarima), "davomi yo'q"/vertikal-pump jarimasi pullback rejimda yo'q, "faqat Bybit" rad emas (jarima),
`PUMP_REQUIRE_TREND_DATA=False`. Limitlar: skanda 3, soatiga 12, cooldown 20 daq, SL cooldown 1 soat, skan 45 s, nomzod 25.

**Sinov:** sintetik shamlar bilan (detektor, limit fill/missed/SL, evaluator, backtest, TradFi). Jonli Bybit/Telegramda SINALMAGAN.
Winrate kafolat emas: 50+ savdodan keyin `/pd_stats`, `/pd_detail`, `/features` ga qarang; `/pd_backtest` bilan `PUMP_PB_FRAC` ni tanlang.
Eski statistika boshqa mantiqda — toza boshlash uchun `/pd_clear all yes`.

# v8.5 (2026-12-04)

**Sabab (110 yopilgan savdo, /pd_stats + /pd_detail):** win rate 50%, PF 1.02, +0.98R (xarajatgacha +7.72R, xarajat 6.74R).
Ball <80: 37 savdo, -2.7R; 90+ ball 80-89 dan yaxshi emas.
33 ta SL dan faqat 8 tasi avval +0.5R ga borgan (kirish kech). Telegramdagi /set o'zgarishlari amalda ishlamadi.

**Olib tashlandi**
- `engine/runtime_settings.py`, `/params`, `/set`, `/reset_param`, `/pd_mode` va presetlar. Strategiya sozlamalari faqat `config.py` dan olinadi
  (Render env va bazadagi eski qiymatlar endi ta'sir qilmaydi; env faqat token/ADMIN_CHAT_IDS/DATABASE_URL/PORT/WEBAPP uchun).
- BTC filtri (`USE_BTC_FILTER`, `PUMP_USE_BTC_BETA`) kodda False qilib qo'yildi.

**O'zgardi**
- `PUMP_MIN_TURNOVER_USDT` 1M -> 2M. `PUMP_MIN_SCORE` 55 -> 80.
- `PUMP_TREND_HARD` 0 -> 1: 1h EMA20/50 trendiga qarshi pump/dump signali rad etiladi (avval faqat ball -25). Istisno (`PUMP_ALLOW_REVERSAL` = 1): trend chizig'i buzilgan bo'lsa (reversal) signal o'tadi, ball -12.
- Yangi `PUMP_BE_AT_R` (0.5): TP1 dan oldin narx +0.5R ga yetsa SL kirishga suriladi; urilsa natija 0R (status `be0`, /pd_stats da "BE(0R)").
  Signal kartasida shu narx ko'rsatiladi. Evaluator, backtest va sim.py bir xil qoidada.

**Sinov:** sintetik shamlar bilan (sim, evaluator, soat filtri, config env'ni e'tiborsiz qoldirishi). Jonli Bybit/Telegramda sinalmagan.
BE qiymati kichik namunaga (110 savdo) asoslangan — 1-2 hafta /pd_stats bilan tekshiring; yoqmasa config.py da `PUMP_BE_AT_R = 0` qiling.
Trend filtri yoqmasa: `PUMP_TREND_HARD = _b("PUMP_TREND_HARD", "0")`.

# v8.4

**Tuzatildi**
- `move_atr`: 1m ATR endi harakat davomiyligining sqrt'iga ko'paytiriladi (3m->sqrt3, 5m->sqrt5, 15m->sqrt15).
  Avval 5m harakat umuman normallashtirilmagan, 15m faqat sqrt3 bilan — filtr deyarli hammani o'tkazardi.
  Shkala ~2.2x kichraydi, shuning uchun `PUMP_MIN_ATR_MULT` standarti 2.5 -> 1.2 (presetlarda 2.5/3.0 -> 1.2/1.4).
  DIQQAT: Telegram'dan (/set) saqlangan eski `PUMP_MIN_ATR_MULT` qiymati bazada qolgan bo'lsa, `/reset_param PUMP_MIN_ATR_MULT` qiling.
- Thread-safety: `_HIST`/`_TK` uchun `_DATA_LOCK` (RLock); `_at` deque nusxasi ustida ishlaydi.
- `/pd_check`: `turn` (24h oborot) endi `_full_eval` ga ham uzatiladi — natija jonli skan bilan bir xil.
- bot.py: ishlatilmagan import va o'lik `HealthHandler` olib tashlandi; versiya matnlari yangilandi.
- /params: `PUMP_MIN_ATR_MULT` qadami 0.5 -> 0.1.

# v8.3 (2026-12-03)
- 1h trend filtri kuchaytirildi. Sabab: statistika 33 savdo, winrate 42.4%, PF 0.72, trendga qarshi (masalan 1000RATS SHORT, trend ↑) signallar A+ bo'lib o'tib ketardi.
- Yumshoq rejimda trendga qarshi jarima 9 -> `PUMP_TREND_AGAINST_PENALTY` (25); chiziq buzilgan bo'lsa 5 -> `PUMP_TREND_BROKEN_PENALTY` (12).
- Yangi `PUMP_TREND_HARD` (standart 0): 1 bo'lsa trendga qarshi signal yumshoq rejimda ham RAD (reversal ruxsat + chiziq buzilgan bo'lsa o'tadi).
- BTC filtri o'chirildi: `USE_BTC_FILTER` 1 -> 0 (BTC rejimi bloki/jarimasi), `PUMP_USE_BTC_BETA` 1 -> 0 (corr/beta/residual, BTC flash, "harakat BTC bilan tushuntiriladi" rad etishi). Qayta yoqish: `/set USE_BTC_FILTER 1`, `/set PUMP_USE_BTC_BETA 1`.
- Hammasi `/set` orqali sozlanadi.

# v8.2 (2026-12-03)
- Qarama-qarshi signal bloki: coinga signal yuborilgach `PUMP_OPP_LOCK_SECONDS` (3600) davomida teskari yo'nalishdagi signal faqat ball >= `PUMP_OPP_MIN_SCORE` (80) bo'lsa o'tadi (EVAA SHORT -> 14 daq. keyin LONG muammosi).
- Otskok filtri: 5m harakat 15m ga qarshi va 15m harakat >= `PUMP_COUNTER15_FRAC` (0.6) chegara bo'lsa — rad.
- Yumshoq rejimda "вертикальный всплеск без отката" jarimasi 3 -> `PUMP_VERT_PENALTY` (10): pikka kirishni kamaytiradi.
- Hammasi `/set` orqali sozlanadi.

# v8.1: pump/dump o'tkazib yuborilmasin — yumshoq filtrlar, tez impuls, V-shakl, keng limitlar

**Muammo (v8.0 kodini tahlil qilish):** `evaluate()` ichida ketma-ket ~20 ta QAT'IY rad etish bor edi. Ularning har biri
yetarli bo'lgan: vertikal pump (orqaga qaytishsiz) -> rad, 1h trendga qarshi dump -> rad, 6 soatlik diapazon buzilmagan -> rad,
BTC bilan "tushuntiriladi" -> rad, oxirgi sham qarshi -> rad, bosim kuchsiz -> rad, OI -2% -> rad, ball < 70 -> rad.
Ustiga skan 90 s, 5m chegarasi 3%, hajm x3, ATR x3, soatiga 8 ta limit, cooldown 30 daq. Sintetik sinovda (6 xil pump/dump shakli)
ESKI kod 8 ta holatdan 8 tasini rad etdi, ularning ko'pini aynan "вертикальный всплеск без отката" filtri.

**Tuzatildi**
- **Yumshoq rejim** (`PUMP_SOFT=1`, standart): qat'iy filtrlar endi signalni BLOKLAMAYDI, ballni kamaytiradi (jarima `reasons` ichida
  "−5: ..." ko'rinadi): orqaga qaytish yo'q (−3), qarshi soya (−5), davomi yo'q (−4), bosim kuchsiz (−5), OI tushyapti (−6),
  diapazon buzilmagan (−5), 1h trendga qarshi (−9; chiziq buzilgan bo'lsa −5), trend chizig'i buzilmagan (−3),
  taker qarshi (−8), BTC flash (−10), BTC residual (−8), ATR kam (−6). Haqiqiy xavfli holatlar hamon RAD: hajm yo'q, harakat chegaradan past,
  kech (>20% / 30 daq.), spred keng, risk katta, xarajat katta, impuls 50% dan ko'p qaytgan, harakat to'liq BTC bilan tushuntiriladi.
- **Tez impuls** (`PUMP_MOVE_3M_PCT`=2, `PUMP_FAST_VOL_X`=4): 3 daqiqada ≥2% + hajm ≥x4 — 5m/15m chegaraga yetmasdan ushlaydi. Prefilter ham 3 daq. oynani ko'radi.
- **V-shakl impuls**: toza impuls topilmasa 15 -> 8 -> 5 daq. oynalar sinaladi (avval "нет чистого импульса" bilan tashlab yuborilardi).
- Chegaralar: 5m 3->2.5%, 15m 5->4%, hajm x3->x2.5, ATR 3->2.5, max risk 5->7%, max ext 15->20%, min ball 70->55, min oborot 2M->1M (pumplar ko'pincha kichik coinlarda).
- Tezlik/limit: skan 90->45 s, nomzod 15->25, parallel 3->4, skanda 2->4 signal, soatiga 8->20, cooldown 30->15 daq., SL cooldown 2->1 soat, pauza 3 SL/1 soat -> 4 SL/30 daq.
- **/pd_mode sensitive|balanced|strict** — barcha chegaralarni bir buyruq bilan o'rnatadi (`strict` = eski v8.0). Eslatma: `/set` bilan
  avval o'zgartirilgan qiymatlar bazada saqlanadi va YANGI standartdan ustun turadi — deploydan keyin bir marta `/pd_mode sensitive` yuboring.
- `/params` da yangi: Мягкий режим, Быстрый импульс 3м %, Быстрый импульс: объём ×.
- `webapp/server.py`: Render'da eski versiya `signals.amd_volume` ni import qilib "server xatosi" bergan (v8.0 da u o'chirilgan edi).

**Sinov:** sintetik shamlar (jonli Bybit/Telegramda sinalmagan). 6 xil pump/dump shakli + 1h trendga qarshi dump: eski 0/8, yangi 8/8 signal;
shovqin bozorida 300 ta tasodifiy sinovda soxta signal 0 ta; kech/kam hajmli/tinch/60% qaytgan holatlar to'g'ri rad etiladi.
Haqiqiy aniqlikni `/pd_backtest` va 1-2 hafta `/pd_stats` bilan o'lchang: signallar ko'payadi, shuning uchun ball (A+/A/B/C) ga qarang.

# v8.0: AMD to'liq olib tashlandi — faqat Pump/Dump

**Olib tashlandi**
- `signals/amd_volume.py`, `signals/amd_swing.py`, `engine/chart.py` (AMD grafigi) o'chirildi.
- AMD joblari: 15m skan (`background_scan`), `swing_scan`, `swing_eval`, 15m `evaluate`.
- Buyruqlar: `/scan`, `/swing`, `/check`, `/backtest`, `/backtest_top`, `/pump_stats`, `/swing_*`, `/amd_why`.
- AMD sozlamalari: `/params` dagi "AMD" guruhlari, `config.py` dagi `ALERT_THRESHOLD`, `AMD_*`, `MIN/MAX_24H_TURNOVER_USDT`,
  `MAX_RISK_PCT`, `SCAN_WORKERS`, `SCAN_INTERVAL_SECONDS` va boshqalar. `xex.py` dan AMD hajm tasdig'i (`klines`, `volume_raw`, `score_votes`),
  `market_ctx.py` dan `enrich_signal` / `score_amd`, `tg.py` dan AMD kartasi va backtest matni.

**O'zgardi**
- Yangi `engine/bybit.py`: Bybit `_get`, `bybit_klines`, `bybit_klines_history`, `excluded`, `universe` (avval `amd_volume` ichida edi).
  `pump_detector`, `market_ctx`, `volatility`, `webapp` endi shundan foydalanadi.
- `bot.py`: menyudagi "Сканирование" -> `/pd_scan`, "Статистика" -> `/pd_stats`; `/report` va `/settings` faqat pump/dump bo'yicha.
- `/features` endi faqat pump/dump uchun.
- `grade_of` (A+/A/B/C/D) `pump_detector.py` ichiga ko'chirildi.

**Yuklama:** 15m skaner (har skanda yuzlab coin x 500 sham), 1h/4h swing skanerlari, boshqa birjalardan AMD klaynlari va
matplotlib AMD grafiklari yo'q. Qoldi: har 90 s da bitta tickers so'rovi + eng ko'pi `PUMP_MAX_CANDIDATES` ta nomzod uchun 1m tahlil.

**Test:** sintetik Bybit javoblari bilan (jonli Bybit/Telegramda sinalmagan, telegram kutubxonasi bu muhitda yo'q edi — stub bilan import tekshirildi).

# v7.3: pump/dump'dagi jiddiy xato tuzatildi + AMD kengaytirildi (ko'proq tarix, ko'p masshtab, trend chizig'i)

**Pump/dump**
- XATO (v6.6+ dan beri): 1-bosqich `evaluate()` 1h ma'lumotsiz chaqiriladi, lekin `PUMP_REQUIRE_TREND_DATA=1` bo'lsa "нет данных 1ч" deb rad etardi -> 2-bosqichga (to'liq tekshiruv) HECH QAYSI nomzod o'tmasdi. `c1h=None` endi "hali olinmagan" degani (tekshiruv 2-bosqichda), `c1h=[]`/qisqa ro'yxat — yangi coin.
- `/pd_why` va `/pd_backtest` da ham shu sabab "нет данных 1ч (новый коин)" ni sun'iy ko'paytirardi — tuzatildi.
- Yangi coin (1h <55 sham): rad etilmaydi, ball -8 (`PUMP_NEWCOIN_ALLOW`, `PUMP_NEWCOIN_PENALTY`). O'chirish: `/set PUMP_NEWCOIN_ALLOW off`.
- Hajm bazasi: 40 daq. -> 240 daq (`PUMP_BASE_MINUTES`), eng baland 30% tashlanadi (`PUMP_BASE_TRIM`). Soatlab davom etgan harakat bazani shishirmaydi. Standart x3 chegarasi endi ~x2.6 ga teng ta'sir qiladi (baza pastroq).
- ATR bazasi: harakatdan oldingi 14 sham -> 120 sham (`PUMP_ATR_WINDOW`), eng katta 30% TR tashlanadi.
- Jonli skan va /pd_check endi 150+ ta 1m sham oladi (oldin 60); backtest/why oynasi ham shunga mos.
- `/pd_why`: yangi bo'lim "В НАЧАЛЕ движения" — har epizodning dastlabki 8 daqiqasida filtrlarni sanaydi (kech kirishni emas, erta kirishni o'lchaydi).
- Qilinmadi: soatlab davom etadigan sekin trend-dump/pump uchun alohida rejim (5m/15m detektor buni ko'rmaydi — GRVTUSDT holati). Alohida nomzod tanlash va yangi signal turi kerak.

**AMD**
- Tarix: har coin uchun 200 -> 500 sham (`AMD_HISTORY_BARS`); trend uchun HTF 80 -> 150 sham.
- Ko'p masshtabli diapazon (`AMD_MULTI_SCALE`): 1x/2x/3x oyna (15m: 8/16/24 soat); kengroq oynada diapazon (x1.6/x2.2) va ruxsat etilgan risk (x1.5/x2) ham kengayadi. Eng yuqori ballli variant tanlanadi.
- Sweep tasdiqdan 3 emas, `AMD_SWEEP_LOOKBACK` (5) sham oldin bo'lishi mumkin; sweep chuqurligi chegarasi 0.5 -> 0.7 (`AMD_SWEEP_MAX_WIDTH_FRAC`).
- Trend chizig'i (`AMD_TREND_LINE`): HTF da lower-highs (LONG) / higher-lows (SHORT) chizig'i. Chiziq buzilsa +8; trendga qarshi va chiziq buzilmagan -8; faqat EMA bo'yicha qarshi -4; trend bo'yicha +4. Kartada chiziq darajasi ko'rsatiladi. `AMD_TREND_BLOCK=1` — trendga qarshi va buzilmagan signalni butunlay rad etadi. Grafikka chiziq chizilmaydi (faqat matn).
- YANGI `/amd_why SYMBOL [15m|1h|4h|1d]`: oxirgi ~500 shamda setup qaysi shartda to'xtaganini sanaydi (diapazon, hajm, sweep, tasdiq, risk, RR, MSS/FVG, skor).
- Test: sintetik ma'lumotlar (jonli Bybit/Telegramda sinalmagan, telegram kutubxonasi bu muhitda yo'q edi — amd_swing.py faqat sintaksis tekshiruvidan o'tdi).

# v7.2: hamma futures (BTC/ETH ham) + boshqa birjalar bilan solishtirish

- Universe: endi HAMMA Bybit USDT futures, 24s oboroti >= 2M (oldin 0.5M-300M va BTC/ETH/SOL... chiqarib tashlangan edi). MIN_24H_TURNOVER_USDT 2M, MAX deyarli cheksiz. INCLUDE_MAJORS=0 / `/set INCLUDE_MAJORS off` eski rejimga qaytaradi. EXCLUDE_SYMBOLS har doim ishlaydi.
- Pump: yirik coinlar uchun 5m/15m chegarasi oborotga qarab kamayadi (>=100M x0.8, >=300M x0.6, >=1B x0.45, >=3B x0.35). PUMP_SIZE_SCALE=0 — hammaga bir xil. Min riskni ham shunga moslashadi.
- YANGI engine/xex.py: Binance, OKX, Bitget, Gate. Har birja uchun 1 ta ommaviy ticker so'rovi / 60 s (fon oqimida, skanerni kutdirmaydi). Har birja alohida try/except: biri ishlamasa qolganlar ishlaydi.
- Pump: harakat boshqa birjalarda ham bormi (5m/15m narx snapshotlari). >=2 birjada tasdiqlansa +XEX_BONUS (6), faqat Bybit'da yoki boshqalar qarshi bo'lsa -XEX_PENALTY (8). XEX_REJECT_ONLY_BYBIT=1 (+PUMP_STRICT) — "faqat Bybit" harakatni umuman rad etadi. Kartada "🌐 Binance +3.1%✓ · OKX +2.9%✓" qatori.
- AMD: hajm tasdig'i endi Binance+OKX+Bitget+Gate bo'yicha (ko'pchilik tasdiqlasa +10, qarshi bo'lsa -8; bitta birja bo'lsa eski qoida). Faqat 1-bosqichdan o'tgan nomzodlar uchun klaynlar olinadi. Kontekst qatoriga "биржи 15м" (±2 ball).
- /xex — birjalar holati; /xex SOLUSDT — shu coin barcha birjalarda (narx, oborot, funding, 5m/15m). /settings da "🌐 Биржи" qatori. /params da yangi guruh "🌐 Биржи и охват".
- YANGI /pd_why SYMBOL: oxirgi ~2 kun 1m tarixida detektor nega signal bermaganini sanaydi (sabab, necha daqiqa, birinchi misol). /pd_backtest 0 savdo bersa, qaysi filtr to'sqinligini shu ko'rsatadi.
- xex: 418/429/403/451 (IP bloki/limit/region) bo'lsa shu birjaga so'rov 10->20->40->60 daqiqaga to'xtatiladi (Retry-After hurmat qilinadi) — bloklangan IP'ga qayta so'rash blokni uzaytirmasin. /xex pauza vaqtini ko'rsatadi.
- Test: sintetik (soxta javoblar). Jonli OKX/Bitget/Gate formatlari sinalmagan: /xex bilan tekshiring.

# v7.1: xatolarni tuzatish (Render bepul tarifi) + "накопление" signalga bog'landi

- Job nomlari: background_scan, evaluate, pump_scan, pump_eval, swing_scan, swing_eval. /params orqali interval o'zgarganda eski job endi topilib o'chadi (ikki marta ishlash yo'q).
- _post_init: liq oqimi xatosi botni to'xtatmaydi.
- chart.py: fig.clear() + gc.collect() (o'lchandi: 40 grafikda 123MB -> 74MB).
- Pump yo'nalishi: 5m va 15m qarama-qarshi va 15m dominant bo'lsa signal rad etiladi.
- Yuborish tartibi: avval Telegram, keyin DB (record_signal(sig, sent_ts)); tg.broadcast endi yetib borgan chatlar sonini qaytaradi. Hech kimga yetmasa DB'ga yozilmaydi, cooldown boshlanmaydi.
- "НАКОПЛЕНИЕ": endi alohida yuborilmaydi (PUMP_PRE_STANDALONE=0); shu coin bo'yicha signal chiqsa, kartaga qator qo'shiladi (90 daqiqa ichida). Yoqilsa ham "неясно" uklon yuborilmaydi.
- Standartlar: SCAN_WORKERS 4, PUMP_WORKERS 3, PUMP_SCAN_INTERVAL 90, PUMP_MAX_CANDIDATES 15, PUMP_BACKTEST_BARS 2880.
- Test: sintetik (stub telegram). Jonli Bybit/Telegramda sinalmagan.

# v7.0: tezlik (parallel so'rovlar) + aniqlikni O'LCHASH (/features)

**Tezlik**
- AMD skaneri avval ~400 coinni ketma-ket tekshirardi (har biri ~0.3 s -> ~2 daqiqa, 1h/4h/1d bilan ~6 daqiqa). Endi `SCAN_WORKERS` (6) ta
  parallel oqim. Simulyatsiyada (har so'rov 0.25 s) 120 coin: 44 s -> 7 s (x6). Bitta coin xatosi butun skanni to'xtatmaydi.
- Pump detektori: nomzodlar `PUMP_WORKERS` (4) oqimda tekshiriladi; to'liq tekshiruv (5m + 1h + BTC, so'ng orderbook + taker + L/S)
  ~7 ta ketma-ket so'rov o'rniga 2 ta parallel raund. BTC ma'lumoti qulf bilan bir marta yuklanadi. Simulyatsiyada ~1.0 s -> 0.4 s.
- /settings da oxirgi skan davomiyligi ko'rinadi ("⏱ Скорость").
- HTTP sessiya ulanish puli 24 gacha (parallel uchun). Bybit limiti 600 so'rov/5 s: 6 oqim ~15-20 so'rov/s — xavfsiz.
  Render bepul tarifida CPU kam: agar 429/timeout ko'paysa, /params da oqimlarni kamaytiring.

**Aniqlik (o'lchash vositasi)**
- `engine/features.py`: har signal bilan ko'rsatkichlari (hajm, taker, OI, funding, L/S, MSS/FVG, ...) bazaga yoziladi (`signal_feat` jadvali).
- **/features [pump|15m|1h|4h|1d]**: yopilgan signallarni ko'rsatkich bo'yicha ikkiga bo'ladi (median yoki ha/yo'q) va win-rate hamda o'rtacha R ni
  solishtiradi. Qaysi filtr haqiqatan ishlaydi, qaysi biri shovqin — ma'lumot bilan ko'rasiz va chegaralarni /params bilan sozlaysiz.
  Kamida 20 yopilgan signal kerak; 60 dan kam bo'lsa — ko'rsatma, isbot emas. Ma'lumot v7.0 dan boshlab yig'iladi.
- /params: SCAN_WORKERS, PUMP_WORKERS.
- Test: sintetik (soxta tarmoq kechikishi, xato izolyatsiyasi, parallel _full_eval, features tahlili). Jonli Bybit'da o'lchanmagan.

# v6.9: bozor konteksti — taker hajmi, L/S ratio, likvidatsiyalar, "tinch narx" ogohlantirishi, AMD uchun OI/funding

1. **Taker hajmi** (Bybit recent-trade, 1 so'rov, faqat yakuniy pump/dump signal oldidan): oxirgi 5 daqiqada harakat tomonidagi
   taker ulushi. >=58% +5 ball, <=45% -6 ball; strict rejimda <=`PUMP_TAKER_REJECT` (38%) bo'lsa signal rad etiladi.
2. **Long/Short account ratio** (Bybit account-ratio, 1 so'rov): olomon harakat tomonida >=70% -4 (olomon), <=40% +3 (squeeze yoqilg'isi).
3. **Likvidatsiyalar** (`engine/liq.py`): Binance `!forceOrder@arr` — BITTA WebSocket, hamma coin, xotirada 15 daqiqa. Harakatni qo'llagan
   likvidatsiya >=`PUMP_LIQ_MIN_USD` (25k$) +5, qarshi katta likvidatsiya -5. Ulanish uzilsa/kutubxona yo'q bo'lsa filtr o'tkaziladi.
   Faqat Binance'da ham ro'yxatda bor coinlar uchun ma'lumot bo'ladi. `requirements.txt` ga `websockets==12.0` qo'shildi.
4. **"OI o'syapti, narx tinch" ogohlantirishi** (`PUMP_PRE`): ~15 daqiqada OI >=3% o'sib, narx +-1% ichida tursa — "⏳ НАКОПЛЕНИЕ" xabari
   (yo'nalish uklon: taker + L/S + funding). Bu SIGNAL EMAS: SL/TP yo'q, statistikaga yozilmaydi. Cooldown 2 soat, soatiga <=4 ta.
5. **AMD signallariga kontekst** (15m, 1h, 4h, 1d; `AMD_USE_CTX`): funding, OI o'zgarishi, L/S, taker -> ball +-(ko'pi bilan `AMD_CTX_MAX_ADJ`=10).
   Tuzatilgan ball chegaradan past bo'lsa signal yuborilmaydi. Kartada "🧭 funding · OI · L/S · тейкеры" qatori.
   Likvidatsiya AMD'da ishlatilmaydi (sweep'dan keyingi qaytishda yo'nalishi noaniq).
6. /params: PUMP_USE_CTX, PUMP_USE_LIQ, PUMP_TAKER_REJECT, PUMP_LIQ_MIN_USD, PUMP_PRE, PUMP_PRE_OI_PCT, PUMP_PRE_PRICE_PCT, AMD_USE_CTX,
   USE_LIQ_STREAM (qayta ishga tushganda qo'llanadi). /settings da kontekst va likvidatsiya oqimi holati ko'rinadi.
- So'rovlar: har yakuniy pump signaliga +2, har AMD signaliga +4 (signallar kam), pre-ogohlantirish uchun skanga <=4. Skan siklida qo'shimcha so'rov YO'Q.
- Test: faqat sintetik (WS soxta kutubxona bilan, ball tuzatishlari, evaluate, pre_scan). Haqiqiy Bybit/Binance'da sinab ko'rilmagan.
  Ball o'zgarishlari asoslangan taxmin: /pd_stats va /pd_detail da natijani kuzating, kerak bo'lsa /params bilan o'chiring.

# v6.8: ixcham interfeys + pump kuchi kuzatuvi (SL/TP surish maslahatlari)

- **Ixcham signal kartalari** (pump va AMD): sarlavha, kuch chizig'i (▰▰▰▱▱ + daraja A+/A/B), Kirish/SL/TP, 2-3 qator tasdiq,
  muddat va "dogonyat qilma" chegarasi. Uzun tushuntirishlar va ogohlantirish matnlari olib tashlandi.
  Juda kichik narxlar ilmiy yozuvsiz (0.0000123).
- **Pump kuchi kuzatuvi** (`engine/trail.py`, `PUMP_TRAIL=1`): ochiq pump/dump signalida har ~5 daqiqada impuls kuchi (0-100)
  o'lchanadi: hajm / me'yor, oxirgi 3 shamning yo'nalishi, cho'qqidan qaytish.
  - Kuchli (>=65) va foyda >=0.8R: "🔥 Импульс усиливается" — SL ni oxirgi 3 sham orqasiga surish, TP ni uzoqlashtirish.
  - Kuchsiz (<=35) va foyda >=`PUMP_TRAIL_MIN_R`: "⚠️ Импульс слабеет" — SL ni kirish/+0.5R ga, TP ni yaqinlashtirish, qisman yopish.
  - Spamga qarshi: bir signalga `PUMP_TRAIL_MIN_GAP_SEC` (600 s) pauza, ko'pi bilan `PUMP_TRAIL_MAX_MSGS` (6) xabar.
  - Bular MASLAHAT. Statistika (/pd_stats) avvalgi qat'iy qoidalar bilan hisoblanadi — natijalar solishtirma qoladi.
- **Zakrep**: `PIN_ACTIVE_SIGNALS` standarti endi 1 (ochiq signal zakrepda, yopilganda olinadi). TP/SL/maslahatlar signalga reply.
  Guruh/kanalda botga "pin messages" huquqi kerak (xato bo'lsa signal baribir yuboriladi).
- **Menyu tozalandi**: buyruqlar ro'yxati 8 ta (scan, swing, pd_scan, check, report, pd_stats, params, settings).
  Qolgan buyruqlar (backtest, swing_*, pd_detail, pd_backtest, set, reset_param, myid) YASHIRIN, lekin ishlaydi.
  /start va /settings qisqartirildi.
- /params da 4 ta yangi parametr: PUMP_TRAIL, PUMP_TRAIL_MIN_R, PUMP_TRAIL_MAX_MSGS, PUMP_TRAIL_MIN_GAP_SEC.
- Test: faqat sintetik (kuch o'lchash, maslahat, throttling, SQLite bilan check_open, karta matnlari). Haqiqiy Telegram/Bybit'da sinab ko'rilmagan.
- Win-rate (70-80%) KAFOLAT EMAS — /pd_stats va /pd_detail da o'zingiz o'lchang; `PUMP_MIN_SCORE` ni oshirish signallarni kamaytirib sifatini oshiradi.

# v6.7: parametrlarni Telegram ICHIDAN o'zgartirish (/params, /set)

- **/params** — tugmali menyu: 6 bo'lim, 74 ta parametr (AMD, pump/dump pol, SL/TP/pauza, filtrlar, boshqalar).
  Parametrni bosing: ➖/➕ (qadam bilan), ✏️ qiymat kiritish, 🟢/🔴 yoqish-o'chirish, ♻️ standartga qaytarish.
- **/set ИМЯ ЗНАЧЕНИЕ** — tez o'zgartirish: `/set PUMP_MIN_SCORE 75`, `/set PUMP_STRICT off`, `/set MIN_24H_TURNOVER_USDT 300k` (k/m qo'llanadi).
- **/reset_param ИМЯ** yoki `/reset_param all` — standartga qaytarish.
- O'zgarish DARHOL ishlaydi (redeploy ham, Render ham kerak emas). Skan intervallari (`SCAN_INTERVAL_SECONDS`, `PUMP_SCAN_INTERVAL_SECONDS`) job'ni qayta rejalashtiradi.
- Qiymatlar bazadagi `runtime_settings` jadvaliga yoziladi va qayta ishga tushganda qaytadan qo'llanadi. Baza qiymati Render env'dan USTUN.
  **DIQQAT:** `DATABASE_URL` (PostgreSQL) bo'lmasa SQLite har redeploy'da o'chadi — sozlamalar ham.
- Tekshiruvlar: diapazon, tur (int/float/bool), juftliklar (min < max oborot, corr past < yuqori, stakan yomon < yaxshi).
- `USE_PUMP_DETECTOR` endi jonli: o'chirilsa skan to'xtaydi (ochiq signallar kuzatuvi davom etadi), yoqilsa darhol ishlaydi.
- Ichki: `bot.py` va `engine/evaluator.py` config qiymatlarini endi `C.NOM` orqali jonli o'qiydi; AMD profillari (`amd_volume.CFG`, `amd_swing.PROFILES`) sinxronlanadi.
- Faqat adminlar. Maxfiy/infratuzilma kalitlari (TOKEN, ADMIN_CHAT_IDS, DATABASE_URL, PORT, WEBAPP_URL) Telegram'dan o'zgarmaydi.
- Test: sintetik (qiymat qo'llanishi, bazadan tiklanish, tekshiruvlar, matn kiritish). Haqiqiy Telegram tugmalari serverda sinab ko'rilmagan.

# v6.6: pump trend filtri teshiklari yopildi

- 1h trendga qarshi signal endi har doim bloklanadi (`PUMP_ALLOW_REVERSAL=0`), trend chizig'i buzilsa ham.
- 1h ma'lumot yetarli bo'lmasa (yangi listing, <55 sham) signal yo'q (`PUMP_REQUIRE_TREND_DATA=1`).
- Trend chizig'i buzilish buferi 0.3% -> 1% (`PUMP_LINE_BUFFER`).
- `PUMP_MIN_PULLBACK` 0.10 -> 0.25 (cho'qqiga kirmaslik), `PUMP_SL_ATR` 0.5 -> 1.0 (kengroq SL).
- Diqqat: serverda shu nomli env o'zgaruvchilar o'rnatilgan bo'lsa, ular standartni bosib o'tadi.

# v6.5: signalga bog'langan yangiliklar + MFE/MAE + tahlil + erta chiqish + SL-pauza

1. **Yangiliklar asl signalga REPLY bo'lib boradi** (`REPLY_TO_SIGNAL=1`): TP1/TP2 olindi ("SL ni suring"), SL, muddat tugadi,
   erta chiqish — hammasi o'sha signal xabariga javob sifatida keladi. Signal xabarining Telegram id si bazada (`signal_msgs`) saqlanadi.
   Pump, AMD 15m va 1h/4h/1d — hammasi uchun. Eski (yangilashdan oldingi) ochiq signallar uchun oddiy xabar boradi.
   - Ixtiyoriy **zakrepit** (`PIN_ACTIVE_SIGNALS=1`): ochiq signal pin qilinadi, yopilganda pin olib tashlanadi.
     Guruh/kanalda botga "pin messages" huquqi kerak. Standart: o'chiq.
2. **AMD signallarida ham TP1 ko'rsatmasi**: TP1 olinganda "50% yoping, SL ni kirishga suring" xabari (avval faqat pump'da edi).
3. **MFE/MAE logi**: har bitim uchun eng ko'p foyda (MFE) va eng ko'p qarshi harakat (MAE), R birligida (`signals.mfe_r`, `mae_r`;
   ustunlar avtomatik qo'shiladi). Yopilish xabarida ham ko'rsatiladi. Faqat yangi bitimlar uchun to'planadi.
4. **`/pd_detail`**: yopilgan bitimlar bo'yicha vaqt (Toshkent, `STATS_TZ_OFFSET=5`), ball, LONG/SHORT, shuningdek
   MFE/MAE tahlili: muddati tugaganlar +0.5R ga yetganmi, g'oliblar qancha qoldirib ketdi, SL lar avval plyusga borganmi.
5. **Erta chiqish** (`PUMP_STALE_CANDLES`, standart 0 = O'CHIQ): shuncha 5m shamdan keyin TP1 yo'q va MFE < `PUMP_STALE_MIN_MFE_R` (0.5)
   bo'lsa, bitim bozor narxida "stale" sifatida yopiladi. Avval `/pd_detail` da expired MFE sini ko'ring, keyin yoqing (masalan 12).
   Diqqat: faqat JONLI statistikada; `/pd_backtest` hali bu qoidani hisobga olmaydi.
6. **SL-pauza** (`PUMP_PAUSE_AFTER_SL=3`, `PUMP_PAUSE_SECONDS=3600`): oxirgi 3 yopilgan pump bitimi hammasi SL bo'lsa, oxirgisidan keyin 1 soat
   yangi pump signallari yuborilmaydi (skan ishlayveradi, narx tarixi uzilmaydi). O'chirish: `PUMP_PAUSE_AFTER_SL=0`.
7. `/settings` va `/start` yangilandi.

Allaqachon bor edi (v6.2-v6.4): BTC beta/residual filtri, 1h trend filtri, oborot chegaralari, spread, xarajat darvozasi, 40/30/30 va BE.

Test: faqat sintetik (MFE/MAE, stale, reply/pin/unpin, xabar id si, breakdown, pauza). Haqiqiy bozorda samarasi ISBOTLANMAGAN.

# v6.4: AMD aylanma chegarasi 500K + pump/dump sifati (BTC beta, spread, ATR, bosim, funding, orderbook)

1. **AMD**: `MIN_24H_TURNOVER_USDT` standarti 3M -> **500K** USDT (config.py). amd_volume (15m) va amd_swing (1h/4h/1d) ikkalasi shuni ishlatadi.
   Diqqat: Render'da `MIN_24H_TURNOVER_USDT` env o'zgaruvchisi qo'lda berilgan bo'lsa, u kod standartidan USTUN — uni ham 500000 qiling yoki o'chiring.
   Pump/dump alohida chegarada qoldi (`PUMP_MIN_TURNOVER_USDT` = 1M).
2. **BTC beta / residual** (`PUMP_USE_BTC_BETA=1`): har coin uchun oxirgi ~100 ta 5m FOIZ o'zgarishlari bo'yicha BTC bilan korrelyatsiya va beta
   (oxirgi 30 daqiqa — pumpning o'zi — hisobdan chiqariladi). Harakatdan BTC ulushi ayiriladi: `residual = coin% - beta * BTC%`.
   Residual chegaraning `PUMP_RESID_MIN_RATIO`(60%) idan kam bo'lsa — "bozor bilan birga ketgan soxta pump", rad.
   Korrelyatsiya >= `PUMP_CORR_HIGH`(0.6): BTC filtri to'liq; 0.3-0.6: jarima yarmi; < `PUMP_CORR_LOW`(0.3): BTC filtri o'chadi.
   BTC 5m da `PUMP_BTC_FLASH_PCT`(0.7%) qarshi yursa va corr yuqori bo'lsa — signal bloklanadi.
3. **Spread** (tickers'dan, qo'shimcha so'rovsiz): `PUMP_MAX_SPREAD_PCT`(0.30%) dan keng bo'lsa rad.
4. **ATR bilan normallashtirilgan harakat**: harakat bazaviy 1m ATR dan kamida `PUMP_MIN_ATR_MULT`(3x) katta bo'lishi kerak.
5. **Sotib olish/sotish bosimi** (sham+hajm bo'yicha taxmin; haqiqiy taker/CVD 1m shamda yo'q): strict rejimda `PUMP_MIN_PRESSURE`(0.10) dan past bo'lsa rad; >= 0.35 bo'lsa +5.
6. **Qarshi soya (wick)**: oxirgi 2 shamda teskari soya shamning `PUMP_MAX_WICK_FRAC`(60%) idan katta bo'lsa rad.
7. **Funding** (tickers'dan): harakat tomonida |funding| >= `PUMP_FUNDING_EXTREME`(0.10%) bo'lsa -8 ball (olomon allaqachon shu tomonda).
8. **Orderbook** (`PUMP_USE_ORDERBOOK=1`): faqat yakuniy signal oldidan 1 ta so'rov, 25 daraja bid/ask ulushi: >= 0.58 +5, <= 0.35 -5.
9. Ball: boshlang'ich 35 -> 30 (yangi omillar qo'shildi). Signal matni, `/pd_check`, `/settings` va `/pd_backtest` yangilandi.
   Backtest endi BTC corr/beta/residual, ATR, bosim, soyalarni ham hisobga oladi (OI, funding, spread, orderbook tarixda yo'q).

Qo'shilmadi (alohida WebSocket kerak): likvidatsiyalar (`forceOrder`) va haqiqiy taker buy/sell, CVD.
Eski xatti-harakat: `PUMP_USE_BTC_BETA=0 PUMP_MAX_SPREAD_PCT=0 PUMP_MIN_ATR_MULT=0 PUMP_MIN_PRESSURE=-1 PUMP_MAX_WICK_FRAC=0 PUMP_USE_ORDERBOOK=0`
(ball bazasi 30 bo'lib qoladi — kerak bo'lsa `PUMP_MIN_SCORE` ni 65 ga tushiring).

Test: faqat sintetik (BTC bilan tushuntiriladigan pump rad, mustaqil coin o'tadi, BTC flash, spread, soya, funding, orderbook, PUMP/DUMP, backtest yo'li).
Haqiqiy Bybit ma'lumotida SAMARASI ISBOTLANMAGAN — avval `/pd_backtest`, so'ng jonli statistikani (`/pd_stats`) kuzating.

# v6.3: Telegram Mini App — jonli grafik (signal rasmi ostida tugma)

- Har signal (pump va AMD) rasmi ostida "📊 Живой график" tugmasi chiqadi (Telegram Mini App, WebApp).
- Sahifa: 1m shamlar har 3 soniyada yangilanadi; SL / Вход / TP1 / TP2 / TP3 chiziqlari, signal vaqti, joriy narx,
  jonli R va %, holat ("TP1 взят · SL → вход" va h.k. — sim.py bilan bir xil qoidalar), 1м/5м/15м/1ч tugmalari, "Все цели".
  Grafik ustida barmoqni yuqori/pastga surish — shamlar sonini o'zgartiradi.
- Bybit ma'lumoti SERVER orqali olinadi (Render) — telefonda Bybit bloklangan bo'lsa ham ishlaydi.
- Xavfsizlik: /api/* faqat Telegram initData (HMAC) to'g'ri va foydalanuvchi ADMIN_CHAT_IDS ichida bo'lsa ishlaydi.
- Yangi modul: webapp/ (server.py, page.html). bot.py dagi health-server shu serverga almashtirildi (bir port, ko'p oqimli).
- Sozlash: Render'da RENDER_EXTERNAL_URL avtomatik (HTTPS). Boshqa joyda `WEBAPP_URL=https://...`. O'chirish: `USE_WEBAPP=0`.
  Faqat sinash uchun `WEBAPP_OPEN=1` (tekshiruvsiz API) — ishlatgandan keyin o'chiring.
- Tugma ishlamasa (masalan guruh chat) — xabar tugmasiz yuboriladi, signal yo'qolmaydi.

# v6.2 (davomi): TP3 kuchli impulsda + jonli bosqich xabarlari

1. **TP3 faqat kuchli impulsda** (`PUMP_TP3_ENABLED=1`): ball >= `PUMP_TP3_MIN_SCORE`(80), hajm >= x`PUMP_TP3_VOL_X`(5),
   6 soatlik diapazon sindi, BTC va 1h trendga qarshi emas, OI tushmayapti, harakat >= 1.2x chegara.
   TP3 = kirishdan `PUMP_TP3_RR`(3) R. Pozitsiya 40/30/30: TP1 da SL -> kirish, TP2 da SL -> TP1, TP3 da qolgan 30%.
   Oddiy signallar eski qoida bo'yicha (TP1 50% + BE, TP2).
2. Yangi natija statuslari: `tp3`, `lock` (TP1+TP2 olingan, qoldiq TP1 da yopildi). `/pd_stats`, `/pd_backtest`, matn va grafik yangilandi.
3. **Jonli bosqich xabarlari**: TP1/TP2 olinganda bot "qancha yoping, SL ni qayerga suring" xabarini yuboradi (5 daqiqalik sham yopilgandan keyin).
4. DB: `signals.tp3` ustuni avtomatik qo'shiladi (eski baza buzilmaydi). `tp1_hit` ustuni endi bosqich (0..3) saqlaydi.
5. Sim: `sim.step3`, `sim.expire_gross3` (backtest va jonli statistika bir xil qoida).

Test: sintetik (migratsiya, evaluator, step3, TP3 chiqishi, grafik, backtest yo'li). Haqiqiy bozorda TP3 ga yetish ulushi noma'lum.

# v6.1 → v6.2: pump/dump — SL urilishini kamaytirish (sifat filtrlari)

Sabab (20 ta savdo: SL 8, TP1+BE 8, TP2 3, muddat 1; xarajatgacha +0.57R, keyin -0.97R):
- kirish impuls cho'qqisida (vertikal "blow-off"), keyin odatiy 40-60% qaytish SL ni uradi;
- 1h trend / trend chizig'i tekshirilmasdi (faqat 6 soatlik diapazon + BTC uchun -10 ball);
- kichik riskli signallarda komissiya+slippage ~0.08R/savdo (20 savdoda -1.54R) foydani yeb qo'ydi.

1. **1h trend filtri** (`PUMP_TREND_FILTER=1`): EMA20/EMA50 + oxirgi 2 swing bo'yicha trend chizig'i
   (LONG: pasayuvchi qarshilik, SHORT: o'suvchi qo'llab-quvvatlash). Chiziq buzilmagan yoki chiziq yo'q va EMA trendga qarshi — rad.
   Trend bo'yicha +8, chiziq buzilgan +4; EMA'ga qarshi, lekin chiziq buzilgan — -5 (burilish urinishi).
2. **Vertikal cho'qqiga kirmaslik** (`PUMP_MIN_PULLBACK=0.10`): impuls yo'lida kamida 10% orqaga qaytish bo'lmasa rad.
   Eski "narx ekstremumda +5 ball" olib tashlandi; endi 5-30% qaytish va davom etish +5.
3. **SL kengaytirildi**: max(impuls/2, oxirgi 10 sham strukturasi) + `PUMP_SL_ATR`(0.5) × 1m ATR (stop-hunt shovqini).
4. **Xarajat darvozasi** (`PUMP_MAX_COST_R=0.12`): komissiya+slippage shu R dan oshsa signal yo'q (risk >= ~2.1%).
5. **SL-cooldown** (`PUMP_SL_COOLDOWN_SECONDS=7200`): SL urgan coin+yo'nalishga 2 soat qayta kirilmaydi.
6. BTC rejimiga qarshi jarima 10 -> 15 (`PUMP_BTC_PENALTY`). Limitlar: skanda 4 -> 2, soatiga 15 -> 8.
7. `/pd_check`, `/settings`, signal matni va `/pd_backtest` (1h tarix vaqt bo'yicha to'g'ri joylashtiriladi) yangilandi.

Test: faqat sintetik (trendga qarshi/mos, vertikal/zinapoya, LONG/SHORT, backtest yo'li). Haqiqiy Bybit ma'lumotida
SAMARASI ISBOTLANMAGAN — avval `/pd_backtest`, so'ng jonli statistikani kuzating. Eski xatti-harakat: Render env'da
`PUMP_TREND_FILTER=0 PUMP_MIN_PULLBACK=0 PUMP_SL_ATR=0 PUMP_MAX_COST_R=9 PUMP_SL_COOLDOWN_SECONDS=0`.

# v6 → v6.1: aniqroq signal + yengil grafik

1. **Qat'iy rejim** (`PUMP_STRICT=1`): davom etayotgan harakat (≥3/4 sham), OI ≥2% tushsa rad, 6 soatlik diapazon
   sinishi (5m) majburiy; sinish ballga +10. Standart `PUMP_MIN_SCORE` 60 → 70.
2. **`/pd_backtest`**: jonli bilan bir xil `evaluate()` ni ~5 kunlik 1m tarixda sinaydi (xarajatlar R da).
   Chegaralarni taxmin bilan emas, natija bilan sozlang.
3. **Grafik** (`engine/pump_chart.py`): alohida yengil renderer. Figure+Agg, 720x600, dpi 100, vlines+bar;
   sandboxda ~0.3 s, ~37 KB, birinchi ~40 grafikdan keyin xotira ~+29 MB'da to'xtaydi (oqish yo'q);
   xabar yuborilgach `gc.collect()`. Xato bo'lsa matn grafiksiz ketadi.
4. Python 3.11 moslik: f-string ichida backslash yo'q (Render 3.11.9).

Test qilinmagan: haqiqiy Bybit/Telegram, Render'dagi real xotira. Sinov sintetik ma'lumotda.

# v5 → v6: Pump/Dump detektori

Muammo: AMD faqat "akkumulyatsiya → sweep → qaytish" naqshini ko'radi, shuning uchun to'g'ri
yo'nalishda uchib ketgan pump/dump coinlar signal bermasdi.

1. **Yangi `signals/pump_detector.py`** (AMD'ga tegilmagan): tickers snapshotlari orqali narx harakati
   (5m/15m), keyin 1m shamlarda hajm sakrashi, impuls tozaligi, qaytish, kech qolganlik, OI va BTC rejimi.
2. **Aylanma chegarasi 1M USDT** (AMD'da 3M): kichik coinlar pump boshlanishidan oldin ham ko'rinadi.
3. **Bazaviy hajm "trimmed" o'rtacha**: oldingi spike shamlari baza hajmini shishirib, yangi sakrashni
   yashirmaydi.
4. **Alohida statistika**: `tf="pump"`; `/report` da AMD umumiy natijasiga kirmaydi (`get_stats_since(exclude_tf=...)`).
5. **Spamdan himoya**: cooldown (coin+yo'nalish), skanda max 4 ta, soatiga max 15 ta (bozor qulaganda).
6. Yangi buyruqlar: `/pd_scan`, `/pd_check`, `/pd_stats`; `/settings` da detektor sozlamalari.

## Test qilingan (tarmoqsiz, sintetik)
Sof/tahlil funksiyasi: toza pump, dump, shovqin, past hajm, qaytish, ortiqcha cho'zilgan, noliquid, BTC jarima;
mock tickers bilan to'liq skan (warm-up, nomzod tanlash, cooldown), DB yozish, evaluator (TP2), Telegram yuborish,
`bot.py` importi. Haqiqiy Bybit/Telegram bilan ISHLAB KO'RILMAGAN — birinchi kunlarda `/pd_check` va logni kuzating.
Bybit tickers'dagi `openInterestValue` maydoni bo'lmasa OI ballsiz ishlaydi (xatosiz).

# v3 → v4: nima tuzatildi

## Strategiya / hisob-kitob xatolari
1. **Backtest xarajatlarsiz edi** → komissiya + slippage (R da) ayriladi; natija "xarajatgacha/keyin" ko'rsatiladi.
2. **Backtest jonli logikaga mos emas edi** (1h trend va Binance hajmi umuman hisobga olinmas, past ball chegarasi) →
   endi trend va Binance tarixiy ma'lumoti VAQT BO'YICHA to'g'ri joylashtiriladi (kelajakka qarash yo'q), to'liq ball chegarasi.
3. **Backtest tarixi 10 kun edi** → sahifalab 3000 sham (~31 kun, `BACKTEST_BARS`), + `/backtest_top` (ko'p token jamlangan, PF, nechta token plyusda).
4. **Muddat tugaganda natija 0R deb olinardi** → qolgan pozitsiya oxirgi yopilish narxida baholanadi (backtest va statistikada).
5. **MSS/FVG yo'q edi** → qo'shildi (ball + ixtiyoriy majburiy).
6. **Eskirgan kirish narxi** → signal yuborilishidan oldin joriy narx tekshiriladi; kirishdan `MAX_CHASE_R` dan ko'p ketgan yoki SL'dan o'tgan signal yuborilmaydi; xabarda "qaysi narxgacha kirish mumkin" ko'rsatiladi.

## Ma'lumot / barqarorlik
7. **Statistika va cooldown redeploy'da o'chardi** → PostgreSQL (`DATABASE_URL`), yo'q bo'lsa SQLite (WAL, timeout). Postgres ishlamasa bot to'xtamaydi.
8. **Cooldown BTC-filtr bilan o'tkazib yuborilgan signalga ham qo'yilardi** → endi faqat haqiqatan yuborilgan signaldan boshlanadi (DB'dan).
9. **Binance symbol nomi mos kelmasdi** (`SHIB1000USDT` ↔ `1000SHIBUSDT`) → Binance ro'yxatidan avtomatik moslanadi; topilmasa xabarda aniq yoziladi.
10. **Bir xil yopilgan sham 3 marta (5 daqiqalik skan) qayta tahlil qilinardi** → bitta sham — bitta skan (API yuki ~3x kam).
11. **Swing skaneri sham yopilishiga tekislanmagan edi** (30 daqiqagacha kechikish) → :00/:30 ga tekislandi.
12. **Qayta urinish yo'q edi** (429/5xx) → 2 marta qayta uriniladi; 403/451 (region) logda ko'rinadi.

## Kod sifati
13. **~250 qator takror kod** (swing = 15m nusxasi, ikki evaluator, ikki backtest) → yagona yadro. Endi tuzatish bitta joyda.
14. SL/TP qoidalari bitta joyda (`engine/sim.py`) — backtest va jonli statistika bir xil.
15. Rasm izohi 1024 belgidan oshsa signal yuborilmay qolardi → matn alohida xabar bo'lib ketadi.
16. Grafik yasash event loop'ni bloklardi va pyplot thread-safe emas edi → `Figure` + alohida thread.
17. SQLite bir vaqtda yozishda "database is locked" xavfi → WAL + 30s timeout.
18. Ishlatilmagan ATR funksiyalari va takroriy `klines.py` olib tashlandi.
19. Hisobotlar endi barcha taymfreymlarni qamraydi (avval faqat 15m).

## Test qilinmagan (tarmoq yo'q edi)
- Haqiqiy Bybit/Binance/Telegram/PostgreSQL bilan ishlash. Sintetik ma'lumot, mock va soxta psycopg2 bilan tekshirildi.

## v5 — Signal kartasi dizayni (Fxabot uslubida)
- engine/chart.py: butunlay yangi. Qora-ko'k karta: sarlavha + LONG/SHORT tugmasi, A·M·D belgilari
  (Accumulation qutisi, Manipulation sweep belgisi, Distribution), SL/ENTRY/TP1/TP2 zonalari,
  4 ta ko'rsatkich qutisi (narx, %, R), SIGNAL SIFATI (A+/A/B/C/D + progress), konfluens chiplari.
- engine/tg.py: signal matni HTML (<b>, <code>, <i>) va русский; parse_mode="HTML" qo'shildi;
  meta_of(); to_dicts() endi vaqt (ts) ham beradi.
- signals/amd_volume.py: Signal'ga sweep_i, range_i, mss, fvg, bn_ok, htf_ok, sweep_x ... maydonlari qo'shildi
  (strategiya mantig'i O'ZGARMAGAN, faqat karta uchun ma'lumot saqlanadi).
- bot.py, signals/amd_swing.py: signal yuborishda meta + parse_mode="HTML" uzatiladi.

# Pump/Dump Signal Bot — Binance Futures

Python **3.11.9** · faqat `aiohttp` · signal rejimi (avto-savdo yo'q).

## Nima qiladi
- **PUMP (LONG)** va **DUMP (SHORT)** — ikki alohida mantiq (`strategy.py`)
- Binance Futures WebSocket (`!miniTicker@arr`) + 1m shamlar
- **Birjalarni solishtirish**: Bybit va OKX bilan 3 daqiqalik harakat, Binance "orqada qolgan"mi
- Bir vaqtda **1 ta signal**, eng kuchli nomzod tanlanadi
- TP/SL/trailing xabarlari signalga **reply** bo'lib keladi
- **Kunlik hisobot** (23:55, UTC+5) + zaif tomonlar tahlili, keyin chat tozalanadi

## Render'ga qo'yish
1. Fayllarni GitHub repoga yuklang
2. Render → New → Blueprint (render.yaml avtomatik o'qiladi) yoki Web Service
3. Environment: `BOT_TOKEN`, `CHAT_ID`
4. Region: **Frankfurt** (AQSH regioni Binance'ni bloklaydi — 451 xato)
5. cron-job.org orqali `https://<nom>.onrender.com/health` ni har 10 daqiqada ping qiling

## Sozlamalar (Environment)
`MIN_VOL_24H` · `MIN_SCORE` · `PUMP_MOVE` · `DUMP_MOVE` · `VOL_RATIO` · `SL_MIN_L/SL_MAX_L` ·
`SL_MIN_S/SL_MAX_S` · `TPS_PUMP` · `TPS_DUMP` · `LEVERAGE` · `REPORT_TIME` · `CLEAN_CHAT`

Eslatma: Render bepul tarifida disk vaqtinchalik — qayta deploy'da statistika o'chadi.
Bu moliyaviy maslahat emas; avval kichik summada sinab ko'ring.

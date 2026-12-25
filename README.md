# Bybit signal → Binance Futures bot

## O'rnatish (telefondan)
1. BotFather'dan token, @userinfobot'dan ID oling.
2. GitHub'da private repo ochib, fayllarni yuklang (.env yuklanmaydi).
3. Render: Web Service. Region: Frankfurt yoki Singapore (AQSH bloklanadi).
   Build: pip install -r requirements.txt   Start: python bot.py
4. Environment'ga .env.example dagi qiymatlarni kiriting. DATABASE_URL: Neon havolasi
   (bo'lmasa har restartda ma'lumot o'chadi).
5. cron-job.org: Render manziliga har 5 daqiqada ping.

## LIVE'ga o'tish
- Avval MODE=PAPER bilan kamida 1-2 hafta.
- Binance'da Futures rejimi One-way, margin Isolated (qo'lda qo'ying).
- API key: faqat Futures savdo ruxsati. Withdraw ruxsati BERILMAYDI.
- Botni bir joyda ishga tushiring (Render yoki Termux, ikkalasida emas).

## Modullar
strategy.py — PUMP (LONG), dump.py — DUMP (SHORT). Menyudan alohida yoqib-o‘chiriladi.

## Stop mantiqi
+0.7% da stop kirishga (+0.15%, komissiya uchun). Keyin har +1.5% da stop 1% suriladi:
+2.2% → +1.15%, +3.7% → +2.15% ... Teyk yo'q, stop urguncha davom etadi.

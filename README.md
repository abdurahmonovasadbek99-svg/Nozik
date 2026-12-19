# Pump/Dump Signal Bot — Binance Futures

Python **3.11.9** · только `aiohttp` · режим сигналов (без автоторговли).

## Что делает
- **PUMP (LONG)** и **DUMP (SHORT)** — две отдельные логики (`strategy.py`)
- Binance Futures WebSocket + 1m свечи
- **Open Interest (OI)**: рост OI вместе с движением цены подтверждает сигнал (+баллы), падение OI — штраф
- **Сравнение бирж**: Bybit и OKX, отстаёт ли Binance
- Один сигнал одновременно, выбирается сильнейший кандидат
- TP/SL/трейлинг приходят **ответом** на сигнал
- **Дневной отчёт** в 23:55 (UTC+5) с разбором слабых мест, затем чат очищается

## Render
- Build: `pip install -r requirements.txt`
- Start: `python main.py`
- Environment: `BOT_TOKEN`, `CHAT_ID`
- Регион: Frankfurt или Singapore (из США Binance блокирует)

## Настройки (Environment)
`MIN_VOL_24H` · `MIN_SCORE` · `PUMP_MOVE` · `DUMP_MOVE` · `VOL_RATIO` · `OI_UP` · `OI_DOWN` ·
`OI_BONUS` · `OI_PENALTY` · `LEVERAGE` · `REPORT_TIME` · `CLEAN_CHAT`

Не является финансовой рекомендацией. Сначала тестируйте на малой сумме.

# fin — direct market data (US + Saudi)

`marketdata.py` reads quotes and price history straight from Yahoo Finance's public chart API.
No API key, no connector, Python standard library only (3.9+).

## Usage

```bash
python3 marketdata.py quote AAPL MSFT 2222 1120 TASI ^GSPC     # table
python3 marketdata.py quote 2222 --json                         # JSON
python3 marketdata.py history 1120 --range 6mo                  # daily OHLCV
python3 marketdata.py history AAPL --range 5d --interval 15m --format csv > aapl.csv
```

```python
from marketdata import get_quote, get_history
get_quote("2222")                     # Saudi Aramco
get_history("TASI", "1y", "1wk")      # Tadawul All Share Index, weekly
```

## Symbols

| Market | Format | Examples |
|---|---|---|
| US stocks / ETFs | ticker | `AAPL`, `NVDA`, `SPY` |
| US indices | `^` code or alias | `^GSPC`/`SP500`, `^IXIC`/`NASDAQ`, `^DJI`/`DOW` |
| Saudi (Tadawul) stocks | 4-digit code (`.SR` added automatically) | `2222` Aramco, `1120` Al Rajhi, `2010` SABIC |
| Saudi index | alias | `TASI` (= `^TASI.SR`) |

Ranges: `1d 5d 1mo 3mo 6mo 1y 2y 5y 10y ytd max`. Intervals: `1m … 60m, 1h, 1d, 1wk, 1mo` (Yahoo limits intraday history length).

## Caveats

- Unofficial API: Yahoo can change or rate-limit it (HTTP 429) without notice. Quotes may be delayed.
- Not for trading decisions without verifying against an official source (Saudi Exchange / your broker).
- Network must allow `query1.finance.yahoo.com` and `query2.finance.yahoo.com`.

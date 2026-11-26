# fin — direct market data (US + Saudi)

`marketdata.py` reads quotes and price history straight from Yahoo Finance's public chart API.
No API key, no connector, Python standard library only (3.9+).

## Usage

```bash
python3 marketdata.py quote AAPL MSFT 2222 1120 TASI ^GSPC     # table
python3 marketdata.py quote 2222 --json                         # JSON
python3 marketdata.py history 1120 --range 6mo                  # daily OHLCV
python3 marketdata.py history AAPL --range 5d --interval 15m --format csv > aapl.csv
python3 marketdata.py financials 2222                           # P/E, ratios, earnings
python3 marketdata.py financials AAPL --json
python3 marketdata.py earnings 1120                             # next date, estimates, surprises, targets
```

```python
from marketdata import get_quote, get_history
get_quote("2222")                     # Saudi Aramco
get_history("TASI", "1y", "1wk")      # Tadawul All Share Index, weekly
get_financials("1120")                # Al Rajhi: P/E, earnings, balance sheet
get_earnings("AAPL")                  # next earnings date, analyst estimates
```

## Use it as a Claude tool (MCP)

`mcp_server.py` exposes four tools to Claude: `get_quote`, `get_history`, `get_financials`, `get_earnings`.
No dependencies beyond Python 3.9+.

- **Claude Code, in this repo:** `.mcp.json` registers it automatically. Approve the `marketdata` server once when Claude Code asks (or via `/mcp`).
- **Claude Code, from anywhere:** `claude mcp add --scope user marketdata -- python3 /absolute/path/to/fin/mcp_server.py`
- **Claude Desktop (regular chat), easiest:** double-click `marketdata.mcpb` (or Settings → Extensions → Install Extension) and click Install. It runs on the Node.js built into Claude Desktop, so nothing else needs installing. Rebuild it after code changes with `npx @anthropic-ai/mcpb pack extension marketdata.mcpb`. `extension/server/index.js` is a Node.js port of `marketdata.py` + `mcp_server.py`: keep the two in sync.
- **Claude Desktop, manual (needs Python):** add to `claude_desktop_config.json`:
  ```json
  {"mcpServers": {"marketdata": {"command": "python3", "args": ["/absolute/path/to/fin/mcp_server.py"]}}}
  ```

Then ask in plain language, e.g. "What's Aramco's P/E and next earnings date?"

## Symbols

| Market | Format | Examples |
|---|---|---|
| US stocks / ETFs | ticker | `AAPL`, `NVDA`, `SPY` |
| US indices | `^` code or alias | `^GSPC`/`SP500`, `^IXIC`/`NASDAQ`, `^DJI`/`DOW` |
| Saudi (Tadawul) stocks | 4-digit code (`.SR` added automatically) | `2222` Aramco, `1120` Al Rajhi, `2010` SABIC |
| Saudi index | alias | `TASI` (= `^TASI.SR`) |

Ranges: `1d 5d 1mo 3mo 6mo 1y 2y 5y 10y ytd max`. Intervals: `1m … 60m, 1h, 1d, 1wk, 1mo` (Yahoo limits intraday history length).

## Financials

`financials` shows:
- **Valuation:** live P/E (current price ÷ latest 12-month diluted EPS), plus Yahoo's trailing and forward P/E, P/B, P/S, PEG, EV/EBITDA and market cap.
- **Earnings:** the last 5 quarters (revenue, net income, EPS) and the last 4 fiscal years (revenue, gross profit, operating income, net income, EPS, free cash flow, debt, equity).
- **Derived:** net margin, ROE and debt/equity.

Every figure shows its as-of date, because Yahoo updates fields at different times. Some can be stale:
for example, Al Rajhi's forward P/E is from 2024, and some quarters are missing EPS. Banks have no gross or operating income.

## Earnings & estimates

`earnings` shows:
- **Next earnings date** with Yahoo's consensus EPS and revenue for it. If the date has already passed, the tool says so: Yahoo hasn't published the next date yet.
- **Analyst estimates** for the current and next quarter and fiscal year: EPS avg/low/high, analyst count, year-ago EPS, revenue, growth.
- **Estimate trend** (now vs 30 and 90 days ago) and up/down revisions in the last 30 days.
- **Last 4 quarters:** actual vs estimated EPS and surprise %.
- **Analyst view:** recommendation, vote counts, price target (mean/low/high) and upside vs the current price.

Notes:
- It needs a Yahoo cookie, so the network must also allow `fc.yahoo.com`.
- Saudi stocks often have only 1–3 analysts on quarterly estimates.
- The "actual" EPS here can differ from the reported EPS in `financials` (e.g. Aramco Q3 2026: 0.49 vs 0.57), probably because it's an adjusted figure.

## Caveats

- Unofficial API: Yahoo can change or rate-limit it (HTTP 429) without notice. Quotes may be delayed.
- Not for trading decisions without verifying against an official source (Saudi Exchange / your broker).
- Network must allow `query1.finance.yahoo.com` and `query2.finance.yahoo.com` (plus `fc.yahoo.com` for `earnings`).

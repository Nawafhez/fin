#!/usr/bin/env python3
"""Direct market data for US and Saudi (Tadawul) stocks, without connectors.

Reads Yahoo Finance's public chart endpoint (no API key). Standard library only.

Symbols:
  US stocks / ETFs     AAPL, MSFT, SPY
  US indices           ^GSPC (S&P 500), ^DJI, ^IXIC
  Saudi stocks         2222 or 2222.SR (a bare 4-digit code gets ".SR" added)
  Saudi index          TASI (alias for ^TASI.SR)

CLI:
  python3 marketdata.py quote AAPL 2222 TASI
  python3 marketdata.py history 1120 --range 6mo --interval 1d --format csv > rajhi.csv
  python3 marketdata.py quote AAPL --json

Module:
  from marketdata import get_quote, get_history
"""
from __future__ import annotations

import argparse
import csv
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
UA = "Mozilla/5.0"  # Yahoo 429s some full browser UA strings; the short form works
ALIASES = {"TASI": "^TASI.SR", "SP500": "^GSPC", "NASDAQ": "^IXIC", "DOW": "^DJI"}
VALID_RANGES = ("1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max")
VALID_INTERVALS = ("1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk", "1mo", "3mo")


class MarketDataError(Exception):
    pass


def normalize_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    if s in ALIASES:
        return ALIASES[s]
    if re.fullmatch(r"\d{4}", s):  # Tadawul codes are 4 digits
        return s + ".SR"
    return s


def _fetch_chart(symbol: str, range_: str, interval: str, retries: int = 3) -> dict:
    sym = urllib.parse.quote(normalize_symbol(symbol), safe="")
    params = urllib.parse.urlencode({"range": range_, "interval": interval, "includePrePost": "false",
                                     "events": "div,split"})
    last_err: Exception | None = None
    for attempt in range(retries):
        host = HOSTS[attempt % len(HOSTS)]
        url = f"https://{host}/v8/finance/chart/{sym}?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                desc = json.loads(body)["chart"]["error"]["description"]
            except Exception:
                desc = body[:200]
            if e.code == 404:
                raise MarketDataError(f"{symbol}: {desc}") from None
            last_err = MarketDataError(f"{symbol}: HTTP {e.code} {desc}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = MarketDataError(f"{symbol}: {e}")
        else:
            chart = data.get("chart", {})
            if chart.get("error"):
                raise MarketDataError(f"{symbol}: {chart['error'].get('description')}")
            if not chart.get("result"):
                raise MarketDataError(f"{symbol}: no data")
            return chart["result"][0]
        time.sleep(0.5 * (2 ** attempt))
    raise last_err or MarketDataError(f"{symbol}: request failed")


def _ts(epoch: int | None, gmtoffset: int = 0) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone(timedelta(seconds=gmtoffset))).isoformat()


def get_quote(symbol: str) -> dict:
    """Latest quote. Note: Yahoo data can be delayed (often ~15 min; varies by exchange)."""
    res = _fetch_chart(symbol, "5d", "1d")
    m = res["meta"]
    price = m.get("regularMarketPrice")
    pct = m.get("regularMarketChangePercent")
    if price is not None and pct is not None:
        # Prefer Yahoo's own change figure: daily bars can have gaps (seen on Tadawul).
        prev = price / (1 + pct / 100)
    else:
        closes = [c for c in (res.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
        prev = closes[-2] if len(closes) >= 2 else m.get("chartPreviousClose")
    change = (price - prev) if (price is not None and prev) else None
    return {
        "symbol": m.get("symbol"),
        "name": m.get("longName") or m.get("shortName"),
        "exchange": m.get("fullExchangeName"),
        "currency": m.get("currency"),
        "price": price,
        "previous_close": round(prev, 4) if prev else None,
        "change": round(change, 4) if change is not None else None,
        "change_pct": round(change / prev * 100, 3) if change is not None else None,
        "day_high": m.get("regularMarketDayHigh"),
        "day_low": m.get("regularMarketDayLow"),
        "volume": m.get("regularMarketVolume"),
        "52w_high": m.get("fiftyTwoWeekHigh"),
        "52w_low": m.get("fiftyTwoWeekLow"),
        "market_time": _ts(m.get("regularMarketTime"), m.get("gmtoffset", 0)),
        "timezone": m.get("exchangeTimezoneName"),
    }


def get_history(symbol: str, range_: str = "1mo", interval: str = "1d") -> list[dict]:
    """OHLCV bars. adj_close is present for daily+ intervals."""
    if range_ not in VALID_RANGES:
        raise MarketDataError(f"range must be one of {VALID_RANGES}")
    if interval not in VALID_INTERVALS:
        raise MarketDataError(f"interval must be one of {VALID_INTERVALS}")
    res = _fetch_chart(symbol, range_, interval)
    off = res["meta"].get("gmtoffset", 0)
    ts = res.get("timestamp") or []
    q = res.get("indicators", {}).get("quote", [{}])[0]
    adj = (res.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose")
    rows = []
    for i, t in enumerate(ts):
        if q.get("close", [None])[i] is None:
            continue
        row = {"time": _ts(t, off)}
        for k in ("open", "high", "low", "close", "volume"):
            v = q.get(k, [None] * len(ts))[i]
            row[k] = round(v, 4) if isinstance(v, float) else v
        if adj:
            row["adj_close"] = round(adj[i], 4) if adj[i] is not None else None
        rows.append(row)
    return rows


# ---------------------------------------------------------------- financials
# Yahoo's fundamentals-timeseries endpoint works without the login cookie/crumb
# that quoteSummary requires. Each field comes with its own as-of date.
_RATIOS = ("PeRatio", "ForwardPeRatio", "PbRatio", "PsRatio", "PegRatio",
           "EnterprisesValueEBITDARatio", "MarketCap")
_TTM = ("DilutedEPS", "TotalRevenue", "NetIncome")
_QUARTERLY = ("TotalRevenue", "NetIncome", "DilutedEPS")
_ANNUAL = ("TotalRevenue", "GrossProfit", "OperatingIncome", "NetIncome", "DilutedEPS",
           "FreeCashFlow", "TotalDebt", "StockholdersEquity", "CashAndCashEquivalents")


def _fetch_timeseries(symbol: str, types: list[str], years: int = 6, retries: int = 3) -> dict:
    sym = urllib.parse.quote(normalize_symbol(symbol), safe="")
    now = int(time.time())
    params = urllib.parse.urlencode({"type": ",".join(types), "period1": now - years * 366 * 86400,
                                     "period2": now + 86400})
    last_err: Exception | None = None
    for attempt in range(retries):
        url = f"https://{HOSTS[attempt % len(HOSTS)]}/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            last_err = MarketDataError(f"{symbol}: HTTP {e.code} (fundamentals)")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = MarketDataError(f"{symbol}: {e}")
        else:
            out = {}
            for r in (data.get("timeseries") or {}).get("result") or []:
                t = r["meta"]["type"][0]
                pts = [{"date": x["asOfDate"], "value": x["reportedValue"]["raw"],
                        "currency": x.get("currencyCode")}
                       for x in (r.get(t) or []) if x and x.get("reportedValue")]
                out[t] = sorted(pts, key=lambda p: p["date"])
            return out
        time.sleep(0.5 * (2 ** attempt))
    raise last_err or MarketDataError(f"{symbol}: request failed")


def _last(series: list[dict] | None) -> dict | None:
    return series[-1] if series else None


def _ratio(a, b):
    return round(a / b, 4) if (a is not None and b) else None


def get_financials(symbol: str) -> dict:
    """Valuation ratios, TTM figures, quarterly and annual earnings, balance-sheet items.

    Every value carries its as-of date: Yahoo updates fields at different times,
    so some can lag (e.g. EPS a quarter behind revenue). pe_live uses the current
    price over the latest reported TTM diluted EPS.
    """
    types = ([f"trailing{t}" for t in _RATIOS + _TTM] + [f"quarterly{t}" for t in _QUARTERLY]
             + [f"annual{t}" for t in _ANNUAL])
    ts = _fetch_timeseries(symbol, types)
    if not any(ts.values()):
        raise MarketDataError(f"{symbol}: no fundamentals available")
    quote = get_quote(symbol)

    valuation = {t: _last(ts.get(f"trailing{t}")) for t in _RATIOS}
    ttm = {t: _last(ts.get(f"trailing{t}")) for t in _TTM}
    # Annual EPS at fiscal year-end is also a 12-month figure; use whichever is newer.
    cands = [x for x in (ttm["DilutedEPS"], _last(ts.get("annualDilutedEPS"))) if x]
    if cands:
        ttm["DilutedEPS"] = max(cands, key=lambda x: x["date"])
    eps = (ttm["DilutedEPS"] or {}).get("value")
    pe_live = _ratio(quote["price"], eps) if eps and eps > 0 else None

    def table(prefix, fields, n):
        dates = sorted({p["date"] for f in fields for p in ts.get(prefix + f, [])})[-n:]
        idx = {f: {p["date"]: p["value"] for p in ts.get(prefix + f, [])} for f in fields}
        return [{"period_end": d, **{f: idx[f].get(d) for f in fields}} for d in reversed(dates)]

    annual = table("annual", _ANNUAL, 5)
    latest = annual[0] if annual else {}
    ccy = next((p["currency"] for s in ts.values() for p in s if p.get("currency")), None)
    return {
        "symbol": quote["symbol"], "name": quote["name"], "price": quote["price"],
        "price_currency": quote["currency"], "report_currency": ccy,
        "pe_live": pe_live, "eps_ttm": ttm["DilutedEPS"],
        "valuation": valuation, "ttm": ttm,
        "quarterly": table("quarterly", _QUARTERLY, 5),
        "annual": annual,
        "derived_latest_annual": {
            "period_end": latest.get("period_end"),
            "net_margin_pct": _ratio(latest.get("NetIncome"), latest.get("TotalRevenue")) and
                              round(_ratio(latest.get("NetIncome"), latest.get("TotalRevenue")) * 100, 2),
            "roe_pct": _ratio(latest.get("NetIncome"), latest.get("StockholdersEquity")) and
                       round(_ratio(latest.get("NetIncome"), latest.get("StockholdersEquity")) * 100, 2),
            "debt_to_equity": _ratio(latest.get("TotalDebt"), latest.get("StockholdersEquity")),
        },
    }


def _big(v):
    if v is None:
        return "-"
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if abs(v) >= div:
            return f"{v / div:,.2f}{unit}"
    return f"{v:,.2f}"


def _print_financials(f: dict) -> None:
    print(f"{f['symbol']}  {f['name']}  price {_fmt(f['price'])} {f['price_currency']}"
          f"  (reports in {f['report_currency']})")
    eps = f["eps_ttm"] or {}
    pe = _fmt(f["pe_live"]) if f["pe_live"] is not None else ("n/a (negative EPS)" if (eps.get("value") or 0) < 0 else "-")
    print(f"\nP/E (live: price / 12-month EPS {_fmt(eps.get('value'))} as of {eps.get('date', '-')}): {pe}")
    print("\nValuation (Yahoo)            value       as of")
    labels = {"PeRatio": "Trailing P/E", "ForwardPeRatio": "Forward P/E", "PbRatio": "P/B",
              "PsRatio": "P/S", "PegRatio": "PEG", "EnterprisesValueEBITDARatio": "EV/EBITDA",
              "MarketCap": "Market cap"}
    for k, lab in labels.items():
        v = f["valuation"].get(k)
        val = (_big(v["value"]) if k == "MarketCap" else _fmt(v["value"])) if v else "-"
        print(f"  {lab:26s} {val:>10}  {v['date'] if v else ''}")

    def tbl(title, rows, cols):
        print(f"\n{title}")
        print("  " + "PERIOD END".ljust(12) + "".join(c[1].rjust(12) for c in cols))
        for r in rows:
            print("  " + r["period_end"].ljust(12) + "".join(
                (_fmt(r[c[0]]) if c[0] == "DilutedEPS" else _big(r[c[0]])).rjust(12) for c in cols))
    tbl("Quarterly earnings", f["quarterly"],
        [("TotalRevenue", "Revenue"), ("NetIncome", "Net income"), ("DilutedEPS", "EPS")])
    tbl("Annual", f["annual"],
        [("TotalRevenue", "Revenue"), ("GrossProfit", "Gross"), ("OperatingIncome", "Op. inc"),
         ("NetIncome", "Net inc"), ("DilutedEPS", "EPS"), ("FreeCashFlow", "FCF"),
         ("TotalDebt", "Debt"), ("StockholdersEquity", "Equity")])
    d = f["derived_latest_annual"]
    print(f"\nFY {d['period_end']}: net margin {_fmt(d['net_margin_pct'])}%  ROE {_fmt(d['roe_pct'])}%"
          f"  debt/equity {_fmt(d['debt_to_equity'])}")


# ---------------------------------------------------------------- earnings & estimates
# quoteSummary needs a Yahoo cookie (from fc.yahoo.com) plus a matching "crumb".
# Network must allow fc.yahoo.com in addition to the query hosts.
_session: dict = {}


def _crumb_session(refresh: bool = False):
    if refresh or "opener" not in _session:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        opener.addheaders = [("User-Agent", UA)]
        try:
            opener.open("https://fc.yahoo.com/", timeout=15)
        except urllib.error.HTTPError:
            pass  # 404 is normal; the cookie is still set
        except urllib.error.URLError as e:
            raise MarketDataError(f"cannot reach fc.yahoo.com for cookie: {e}") from None
        try:
            with opener.open("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=15) as r:
                crumb = r.read().decode().strip()
        except urllib.error.HTTPError as e:
            raise MarketDataError(f"could not get Yahoo crumb (HTTP {e.code})") from None
        if not crumb or "<" in crumb or " " in crumb:
            raise MarketDataError("could not get Yahoo crumb")
        _session.update(opener=opener, crumb=crumb)
    return _session["opener"], _session["crumb"]


def _quote_summary(symbol: str, modules: list[str]) -> dict:
    sym = urllib.parse.quote(normalize_symbol(symbol), safe="")
    for attempt in range(3):
        opener, crumb = _crumb_session(refresh=attempt > 0)
        q = urllib.parse.urlencode({"modules": ",".join(modules), "crumb": crumb})
        url = f"https://{HOSTS[attempt % 2]}/v10/finance/quoteSummary/{sym}?{q}"
        try:
            with opener.open(url, timeout=20) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise MarketDataError(f"{symbol}: not found") from None
            if e.code in (401, 429) and attempt < 2:
                time.sleep(1 + attempt)
                continue
            raise MarketDataError(f"{symbol}: HTTP {e.code} (quoteSummary)") from None
        res = (data.get("quoteSummary") or {}).get("result")
        if not res:
            err = (data.get("quoteSummary") or {}).get("error") or {}
            raise MarketDataError(f"{symbol}: {err.get('description', 'no data')}")
        return res[0]
    raise MarketDataError(f"{symbol}: quoteSummary failed")


def _raw(x):
    """Unwrap Yahoo's {raw, fmt} values recursively; {} becomes None."""
    if isinstance(x, dict):
        if "raw" in x:
            return x["raw"]
        if not x:
            return None
        return {k: _raw(v) for k, v in x.items() if k != "maxAge"}
    if isinstance(x, list):
        return [_raw(v) for v in x]
    return x


def _date(epoch_or_str):
    if isinstance(epoch_or_str, (int, float)):
        return datetime.fromtimestamp(epoch_or_str, timezone.utc).date().isoformat()
    return epoch_or_str


def _nz(v):
    return None if v in (0, None) else v


_PERIOD_LABEL = {"0q": "current quarter", "+1q": "next quarter", "0y": "current fiscal year",
                 "+1y": "next fiscal year"}


def get_earnings(symbol: str) -> dict:
    """Next earnings date, analyst EPS/revenue estimates, past surprises, price targets."""
    r = _quote_summary(symbol, ["price", "calendarEvents", "earningsTrend", "earningsHistory",
                                "financialData", "recommendationTrend"])
    price = _raw(r.get("price") or {}) or {}
    cal = (_raw(r.get("calendarEvents") or {}) or {}).get("earnings") or {}
    dates = [_date(d) for d in (cal.get("earningsDate") or [])]
    today = datetime.now(timezone.utc).date().isoformat()
    next_date = dates[0] if dates else None

    estimates = []
    for t in ((r.get("earningsTrend") or {}).get("trend") or []):
        t = _raw(t)
        if t.get("period") not in _PERIOD_LABEL:
            continue
        ee, re_ = t.get("earningsEstimate") or {}, t.get("revenueEstimate") or {}
        tr, rv = t.get("epsTrend") or {}, t.get("epsRevisions") or {}
        estimates.append({
            "period": _PERIOD_LABEL[t["period"]], "period_end": t.get("endDate"),
            "eps_avg": ee.get("avg"), "eps_low": ee.get("low"), "eps_high": ee.get("high"),
            "eps_year_ago": ee.get("yearAgoEps"), "eps_analysts": _nz(ee.get("numberOfAnalysts")),
            "revenue_avg": _nz(re_.get("avg")), "revenue_low": _nz(re_.get("low")),
            "revenue_high": _nz(re_.get("high")), "revenue_analysts": _nz(re_.get("numberOfAnalysts")),
            "growth": t.get("growth"),
            "eps_trend": {k: tr.get(k) for k in ("current", "7daysAgo", "30daysAgo", "60daysAgo", "90daysAgo")},
            "revisions_30d": {"up": rv.get("upLast30days"), "down": rv.get("downLast30days")},
        })

    history = []
    for h in ((r.get("earningsHistory") or {}).get("history") or []):
        h = _raw(h)
        history.append({"quarter_end": _date(h.get("quarter")), "eps_actual": h.get("epsActual"),
                        "eps_estimate": h.get("epsEstimate"),
                        "surprise_pct": round(h["surprisePercent"] * 100, 2)
                        if h.get("surprisePercent") is not None else None})

    fd = _raw(r.get("financialData") or {}) or {}
    rec = ((_raw(r.get("recommendationTrend") or {}) or {}).get("trend") or [{}])[0] or {}
    cur = fd.get("currentPrice") or price.get("regularMarketPrice")
    tgt = fd.get("targetMeanPrice")
    return {
        "symbol": price.get("symbol") or normalize_symbol(symbol),
        "name": price.get("longName") or price.get("shortName"),
        "currency": price.get("currency"), "price": cur,
        "next_earnings": {
            "date": next_date, "date_range": dates if len(dates) > 1 else None,
            "is_estimate": cal.get("isEarningsDateEstimate"),
            "already_passed": bool(next_date and next_date < today),
            "eps_avg": cal.get("earningsAverage"), "eps_low": cal.get("earningsLow"),
            "eps_high": cal.get("earningsHigh"),
            "revenue_avg": _nz(cal.get("revenueAverage")),
        },
        "estimates": estimates,
        "history": history,
        "analysts": {
            "recommendation": fd.get("recommendationKey"),
            "recommendation_mean": fd.get("recommendationMean"),  # 1 = strong buy … 5 = strong sell
            "count": fd.get("numberOfAnalystOpinions"),
            "votes": {k: rec.get(k) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")},
            "target_mean": tgt, "target_high": fd.get("targetHighPrice"),
            "target_low": fd.get("targetLowPrice"),
            "upside_pct": round((tgt / cur - 1) * 100, 2) if (tgt and cur) else None,
        },
    }


def _print_earnings(e: dict) -> None:
    print(f"{e['symbol']}  {e['name']}  price {_fmt(e['price'])} {e['currency']}")
    n = e["next_earnings"]
    flag = ""
    if n["already_passed"]:
        flag = "  (already passed; Yahoo has not published the next date yet)"
    elif n["is_estimate"]:
        flag = "  (estimated date)"
    rng = f" to {n['date_range'][-1]}" if n["date_range"] else ""
    print(f"\nNext earnings: {n['date'] or '-'}{rng}{flag}")
    if not n["already_passed"] and n["eps_avg"] is not None:
        print(f"  EPS est {_fmt(n['eps_avg'])} (range {_fmt(n['eps_low'])} to {_fmt(n['eps_high'])})"
              f"  revenue est {_big(n['revenue_avg'])}")

    print("\nEstimates             end         EPS avg   low      high     #   yr-ago   revenue    #   growth")
    for x in e["estimates"]:
        g = f"{x['growth'] * 100:+.1f}%" if x["growth"] is not None else "-"
        print(f"  {x['period']:20s}{x['period_end'] or '-':12s}{_fmt(x['eps_avg']):>8} {_fmt(x['eps_low']):>8}"
              f" {_fmt(x['eps_high']):>8} {x['eps_analysts'] or '-':>3} {_fmt(x['eps_year_ago']):>8}"
              f" {_big(x['revenue_avg']):>9} {x['revenue_analysts'] or '-':>3} {g:>8}")
    print("\nEPS estimate trend (current / 30d ago / 90d ago, revisions up/down last 30d)")
    for x in e["estimates"]:
        t, r = x["eps_trend"], x["revisions_30d"]
        print(f"  {x['period']:20s}{_fmt(t['current']):>8} {_fmt(t['30daysAgo']):>8} {_fmt(t['90daysAgo']):>8}"
              f"   up {r['up'] if r['up'] is not None else '-'} / down {r['down'] if r['down'] is not None else '-'}")

    print("\nPast quarters         actual   estimate  surprise")
    for h in e["history"]:
        s = f"{h['surprise_pct']:+.2f}%" if h["surprise_pct"] is not None else "-"
        print(f"  {h['quarter_end'] or '-':20s}{_fmt(h['eps_actual']):>7} {_fmt(h['eps_estimate']):>10} {s:>9}")

    a = e["analysts"]
    v = a["votes"]
    up = f" ({a['upside_pct']:+.1f}% vs price)" if a["upside_pct"] is not None else ""
    print(f"\nAnalysts ({a['count'] or '-'}): {a['recommendation'] or '-'}  mean {_fmt(a['recommendation_mean'])}"
          f" (1 = strong buy, 5 = strong sell)")
    print(f"  votes: strong buy {v['strongBuy']}, buy {v['buy']}, hold {v['hold']}, sell {v['sell']},"
          f" strong sell {v['strongSell']}")
    print(f"  price target: mean {_fmt(a['target_mean'])}{up}, low {_fmt(a['target_low'])},"
          f" high {_fmt(a['target_high'])}")


def _fmt(v, nd=2):
    if v is None:
        return "-"
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) > 1e5):
        return f"{int(v):,}"
    return f"{v:,.{nd}f}"


def _print_quotes(quotes: list[dict]) -> None:
    hdr = ("SYMBOL", "NAME", "PRICE", "CHG", "CHG%", "LOW", "HIGH", "VOLUME", "CCY", "TIME")
    rows = []
    for q in quotes:
        if "error" in q:
            rows.append((q["symbol"], "ERROR: " + q["error"], *[""] * 8))
            continue
        sign = "+" if (q["change"] or 0) >= 0 else ""
        rows.append((q["symbol"], (q["name"] or "")[:28], _fmt(q["price"]),
                     sign + _fmt(q["change"]), sign + _fmt(q["change_pct"]) + "%",
                     _fmt(q["day_low"]), _fmt(q["day_high"]), _fmt(q["volume"], 0),
                     q["currency"] or "", (q["market_time"] or "")[:16].replace("T", " ")))
    w = [max(len(str(r[i])) for r in [hdr, *rows]) for i in range(len(hdr))]
    for r in [hdr, *rows]:
        print("  ".join(str(c).ljust(w[i]) for i, c in enumerate(r)).rstrip())


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="US & Saudi stock data (Yahoo Finance chart API).")
    sub = p.add_subparsers(dest="cmd", required=True)
    pq = sub.add_parser("quote", help="latest quote(s)")
    pq.add_argument("symbols", nargs="+")
    pq.add_argument("--json", action="store_true")
    pf = sub.add_parser("financials", help="P/E and valuation ratios, earnings, balance sheet")
    pf.add_argument("symbol")
    pf.add_argument("--json", action="store_true")
    pe = sub.add_parser("earnings", help="next earnings date, analyst estimates, surprises, targets")
    pe.add_argument("symbol")
    pe.add_argument("--json", action="store_true")
    ph = sub.add_parser("history", help="OHLCV history")
    ph.add_argument("symbol")
    ph.add_argument("--range", default="1mo", choices=VALID_RANGES)
    ph.add_argument("--interval", default="1d", choices=VALID_INTERVALS)
    ph.add_argument("--format", default="table", choices=("table", "csv", "json"))
    a = p.parse_args(argv)

    if a.cmd == "quote":
        out, failed = [], False
        for s in a.symbols:
            try:
                out.append(get_quote(s))
            except MarketDataError as e:
                failed = True
                out.append({"symbol": normalize_symbol(s), "error": str(e)})
        if a.json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            _print_quotes(out)
        return 1 if failed else 0

    if a.cmd == "earnings":
        try:
            e = get_earnings(a.symbol)
        except MarketDataError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        if a.json:
            print(json.dumps(e, indent=2, ensure_ascii=False))
        else:
            _print_earnings(e)
        return 0

    if a.cmd == "financials":
        try:
            f = get_financials(a.symbol)
        except MarketDataError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        if a.json:
            print(json.dumps(f, indent=2, ensure_ascii=False))
        else:
            _print_financials(f)
        return 0

    try:
        rows = get_history(a.symbol, a.range, a.interval)
    except MarketDataError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.format == "json":
        print(json.dumps(rows, indent=2))
    elif rows:
        if a.format == "csv":
            w = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        else:
            cols = list(rows[0])
            print("  ".join(c.upper().ljust(16 if c == "time" else 12) for c in cols))
            for r in rows:
                print("  ".join(((r["time"][:10] if a.interval in ("1d", "5d", "1wk", "1mo", "3mo") else r["time"][:16].replace("T", " ")) if c == "time" else _fmt(r[c], 0 if c == "volume" else 2)).ljust(16 if c == "time" else 12)
                                for c in cols))
    return 0


if __name__ == "__main__":
    sys.exit(main())

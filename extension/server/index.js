#!/usr/bin/env node
// MCP server: US and Saudi (Tadawul) market data from Yahoo Finance.
// Node.js port of ../../marketdata.py + ../../mcp_server.py. No dependencies
// (Node 18+ built-in fetch), so it runs on the Node.js that ships with Claude Desktop.
"use strict";

const readline = require("readline");

const HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"];
const UA = "Mozilla/5.0"; // Yahoo returns 429 for some full browser UA strings
const ALIASES = { TASI: "^TASI.SR", SP500: "^GSPC", NASDAQ: "^IXIC", DOW: "^DJI" };
const VALID_RANGES = ["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"];
const VALID_INTERVALS = ["1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk", "1mo", "3mo"];

class MarketDataError extends Error {}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const round = (v, n = 4) => (typeof v === "number" ? Math.round(v * 10 ** n) / 10 ** n : v);
const ratio = (a, b) => (a != null && b ? round(a / b) : null);
const nz = (v) => (v === 0 || v == null ? null : v);
const last = (arr) => (arr && arr.length ? arr[arr.length - 1] : null);

function normalizeSymbol(symbol) {
  const s = String(symbol).trim().toUpperCase();
  if (ALIASES[s]) return ALIASES[s];
  if (/^\d{4}$/.test(s)) return s + ".SR"; // Tadawul codes are 4 digits
  return s;
}

function isoWithOffset(epoch, offsetSec = 0) {
  if (epoch == null) return null;
  const base = new Date((epoch + offsetSec) * 1000).toISOString().slice(0, 19);
  const sign = offsetSec >= 0 ? "+" : "-";
  const a = Math.abs(offsetSec);
  const hh = String(Math.floor(a / 3600)).padStart(2, "0");
  const mm = String(Math.floor((a % 3600) / 60)).padStart(2, "0");
  return `${base}${sign}${hh}:${mm}`;
}

async function getJson(url, headers = {}, timeoutMs = 20000) {
  const res = await fetch(url, {
    headers: { "User-Agent": UA, Accept: "application/json", ...headers },
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  let body = null;
  try { body = JSON.parse(text); } catch { /* not JSON */ }
  return { status: res.status, body, text };
}

// ------------------------------------------------------------------ quotes & history
async function fetchChart(symbol, range, interval, retries = 3) {
  const sym = encodeURIComponent(normalizeSymbol(symbol));
  const qs = new URLSearchParams({ range, interval, includePrePost: "false", events: "div,split" });
  let lastErr;
  for (let i = 0; i < retries; i++) {
    const url = `https://${HOSTS[i % 2]}/v8/finance/chart/${sym}?${qs}`;
    try {
      const { status, body, text } = await getJson(url, {}, 15000);
      const chart = body && body.chart;
      if (status === 404 || (chart && chart.error)) {
        throw new MarketDataError(`${symbol}: ${(chart && chart.error && chart.error.description) || "not found"}`);
      }
      if (status !== 200) {
        lastErr = new MarketDataError(`${symbol}: HTTP ${status} ${text.slice(0, 120)}`);
      } else if (!chart || !chart.result || !chart.result.length) {
        throw new MarketDataError(`${symbol}: no data`);
      } else {
        return chart.result[0];
      }
    } catch (e) {
      if (e instanceof MarketDataError) throw e;
      lastErr = new MarketDataError(`${symbol}: ${e.message}`);
    }
    await sleep(500 * 2 ** i);
  }
  throw lastErr || new MarketDataError(`${symbol}: request failed`);
}

async function getQuote(symbol) {
  const res = await fetchChart(symbol, "5d", "1d");
  const m = res.meta || {};
  const price = m.regularMarketPrice;
  const pct = m.regularMarketChangePercent;
  let prev;
  if (price != null && pct != null) {
    prev = price / (1 + pct / 100); // Yahoo's own figure: daily bars can have gaps (seen on Tadawul)
  } else {
    const closes = (((res.indicators || {}).quote || [{}])[0].close || []).filter((c) => c != null);
    prev = closes.length >= 2 ? closes[closes.length - 2] : m.chartPreviousClose;
  }
  const change = price != null && prev ? price - prev : null;
  return {
    symbol: m.symbol, name: m.longName || m.shortName, exchange: m.fullExchangeName,
    currency: m.currency, price, previous_close: prev ? round(prev) : null,
    change: change != null ? round(change) : null,
    change_pct: change != null ? round((change / prev) * 100, 3) : null,
    day_high: m.regularMarketDayHigh, day_low: m.regularMarketDayLow, volume: m.regularMarketVolume,
    "52w_high": m.fiftyTwoWeekHigh, "52w_low": m.fiftyTwoWeekLow,
    market_time: isoWithOffset(m.regularMarketTime, m.gmtoffset || 0), timezone: m.exchangeTimezoneName,
  };
}

async function getHistory(symbol, range = "1mo", interval = "1d") {
  if (!VALID_RANGES.includes(range)) throw new MarketDataError(`range must be one of ${VALID_RANGES}`);
  if (!VALID_INTERVALS.includes(interval)) throw new MarketDataError(`interval must be one of ${VALID_INTERVALS}`);
  const res = await fetchChart(symbol, range, interval);
  const off = (res.meta || {}).gmtoffset || 0;
  const ts = res.timestamp || [];
  const q = ((res.indicators || {}).quote || [{}])[0] || {};
  const adj = ((res.indicators || {}).adjclose || [{}])[0];
  const adjc = adj && adj.adjclose;
  const rows = [];
  ts.forEach((t, i) => {
    if (!q.close || q.close[i] == null) return;
    const row = { time: isoWithOffset(t, off) };
    for (const k of ["open", "high", "low", "close", "volume"]) row[k] = round((q[k] || [])[i] ?? null);
    if (adjc) row.adj_close = adjc[i] != null ? round(adjc[i]) : null;
    rows.push(row);
  });
  return rows;
}

// ------------------------------------------------------------------ financials
// fundamentals-timeseries works without the cookie/crumb quoteSummary needs.
const RATIOS = ["PeRatio", "ForwardPeRatio", "PbRatio", "PsRatio", "PegRatio", "EnterprisesValueEBITDARatio", "MarketCap"];
const TTM = ["DilutedEPS", "TotalRevenue", "NetIncome"];
const QUARTERLY = ["TotalRevenue", "NetIncome", "DilutedEPS"];
const ANNUAL = ["TotalRevenue", "GrossProfit", "OperatingIncome", "NetIncome", "DilutedEPS",
  "FreeCashFlow", "TotalDebt", "StockholdersEquity", "CashAndCashEquivalents"];

async function fetchTimeseries(symbol, types, years = 6, retries = 3) {
  const sym = encodeURIComponent(normalizeSymbol(symbol));
  const now = Math.floor(Date.now() / 1000);
  const qs = new URLSearchParams({ type: types.join(","), period1: String(now - years * 366 * 86400), period2: String(now + 86400) });
  let lastErr;
  for (let i = 0; i < retries; i++) {
    const url = `https://${HOSTS[i % 2]}/ws/fundamentals-timeseries/v1/finance/timeseries/${sym}?${qs}`;
    try {
      const { status, body } = await getJson(url);
      if (status === 200 && body) {
        const out = {};
        for (const r of ((body.timeseries || {}).result || [])) {
          const t = r.meta.type[0];
          out[t] = (r[t] || []).filter((x) => x && x.reportedValue)
            .map((x) => ({ date: x.asOfDate, value: x.reportedValue.raw, currency: x.currencyCode || null }))
            .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
        }
        return out;
      }
      lastErr = new MarketDataError(`${symbol}: HTTP ${status} (fundamentals)`);
    } catch (e) {
      lastErr = new MarketDataError(`${symbol}: ${e.message}`);
    }
    await sleep(500 * 2 ** i);
  }
  throw lastErr;
}

async function getFinancials(symbol) {
  const types = [...RATIOS, ...TTM].map((t) => "trailing" + t)
    .concat(QUARTERLY.map((t) => "quarterly" + t), ANNUAL.map((t) => "annual" + t));
  const ts = await fetchTimeseries(symbol, types);
  if (!Object.values(ts).some((v) => v.length)) throw new MarketDataError(`${symbol}: no fundamentals available`);
  const quote = await getQuote(symbol);

  const valuation = Object.fromEntries(RATIOS.map((t) => [t, last(ts["trailing" + t])]));
  const ttm = Object.fromEntries(TTM.map((t) => [t, last(ts["trailing" + t])]));
  // Annual EPS at fiscal year-end is also a 12-month figure; use whichever is newer.
  const cands = [ttm.DilutedEPS, last(ts.annualDilutedEPS)].filter(Boolean);
  if (cands.length) ttm.DilutedEPS = cands.reduce((a, b) => (b.date > a.date ? b : a));
  const eps = ttm.DilutedEPS ? ttm.DilutedEPS.value : null;
  const peLive = eps && eps > 0 ? ratio(quote.price, eps) : null;

  const table = (prefix, fields, n) => {
    const dates = [...new Set(fields.flatMap((f) => (ts[prefix + f] || []).map((p) => p.date)))].sort().slice(-n).reverse();
    const idx = Object.fromEntries(fields.map((f) => [f, Object.fromEntries((ts[prefix + f] || []).map((p) => [p.date, p.value]))]));
    return dates.map((d) => ({ period_end: d, ...Object.fromEntries(fields.map((f) => [f, idx[f][d] ?? null])) }));
  };
  const annual = table("annual", ANNUAL, 5);
  const L = annual[0] || {};
  const pct = (a, b) => { const r = ratio(a, b); return r == null ? null : round(r * 100, 2); };
  let ccy = null;
  for (const s of Object.values(ts)) for (const p of s) if (!ccy && p.currency) ccy = p.currency;
  return {
    symbol: quote.symbol, name: quote.name, price: quote.price, price_currency: quote.currency,
    report_currency: ccy, pe_live: peLive,
    pe_note: eps != null && eps < 0 ? "n/a: negative EPS" : undefined,
    eps_ttm: ttm.DilutedEPS, valuation, ttm,
    quarterly: table("quarterly", QUARTERLY, 5), annual,
    derived_latest_annual: {
      period_end: L.period_end ?? null,
      net_margin_pct: pct(L.NetIncome, L.TotalRevenue),
      roe_pct: pct(L.NetIncome, L.StockholdersEquity),
      debt_to_equity: ratio(L.TotalDebt, L.StockholdersEquity),
    },
    note: "Each value has an as-of date; Yahoo updates fields at different times, so some can be stale.",
  };
}

// ------------------------------------------------------------------ earnings & estimates
// quoteSummary needs a cookie from fc.yahoo.com plus a matching crumb.
let session = null;

async function crumbSession(refresh = false) {
  if (session && !refresh) return session;
  let cookie;
  try {
    const r = await fetch("https://fc.yahoo.com/", { headers: { "User-Agent": UA }, redirect: "manual", signal: AbortSignal.timeout(15000) });
    const set = typeof r.headers.getSetCookie === "function" ? r.headers.getSetCookie() : [r.headers.get("set-cookie")].filter(Boolean);
    cookie = set.map((c) => c.split(";")[0]).join("; ");
  } catch (e) {
    throw new MarketDataError(`cannot reach fc.yahoo.com for cookie: ${e.message}`);
  }
  if (!cookie) throw new MarketDataError("Yahoo did not set a cookie");
  const r = await fetch("https://query1.finance.yahoo.com/v1/test/getcrumb", {
    headers: { "User-Agent": UA, Cookie: cookie }, signal: AbortSignal.timeout(15000),
  });
  const crumb = (await r.text()).trim();
  if (r.status !== 200 || !crumb || /[<\s{]/.test(crumb)) throw new MarketDataError(`could not get Yahoo crumb (HTTP ${r.status})`);
  session = { cookie, crumb };
  return session;
}

async function quoteSummary(symbol, modules) {
  const sym = encodeURIComponent(normalizeSymbol(symbol));
  for (let i = 0; i < 3; i++) {
    const { cookie, crumb } = await crumbSession(i > 0);
    const qs = new URLSearchParams({ modules: modules.join(","), crumb });
    const { status, body } = await getJson(`https://${HOSTS[i % 2]}/v10/finance/quoteSummary/${sym}?${qs}`, { Cookie: cookie });
    if (status === 404) throw new MarketDataError(`${symbol}: not found`);
    if ((status === 401 || status === 429) && i < 2) { await sleep(1000 * (i + 1)); continue; }
    if (status !== 200) throw new MarketDataError(`${symbol}: HTTP ${status} (quoteSummary)`);
    const qsr = (body && body.quoteSummary) || {};
    if (!qsr.result || !qsr.result.length) throw new MarketDataError(`${symbol}: ${(qsr.error && qsr.error.description) || "no data"}`);
    return qsr.result[0];
  }
  throw new MarketDataError(`${symbol}: quoteSummary failed`);
}

function raw(x) { // unwrap {raw, fmt}; {} becomes null
  if (Array.isArray(x)) return x.map(raw);
  if (x && typeof x === "object") {
    if ("raw" in x) return x.raw;
    const keys = Object.keys(x).filter((k) => k !== "maxAge");
    if (!keys.length) return null;
    return Object.fromEntries(keys.map((k) => [k, raw(x[k])]));
  }
  return x;
}
const toDate = (v) => (typeof v === "number" ? new Date(v * 1000).toISOString().slice(0, 10) : v ?? null);
const PERIOD_LABEL = { "0q": "current quarter", "+1q": "next quarter", "0y": "current fiscal year", "+1y": "next fiscal year" };

async function getEarnings(symbol) {
  const r = await quoteSummary(symbol, ["price", "calendarEvents", "earningsTrend", "earningsHistory", "financialData", "recommendationTrend"]);
  const price = raw(r.price || {}) || {};
  const cal = ((raw(r.calendarEvents || {}) || {}).earnings) || {};
  const dates = (cal.earningsDate || []).map(toDate);
  const today = new Date().toISOString().slice(0, 10);
  const next = dates[0] || null;

  const estimates = [];
  for (const t0 of ((r.earningsTrend || {}).trend || [])) {
    const t = raw(t0);
    if (!PERIOD_LABEL[t.period]) continue;
    const ee = t.earningsEstimate || {}, re = t.revenueEstimate || {}, tr = t.epsTrend || {}, rv = t.epsRevisions || {};
    estimates.push({
      period: PERIOD_LABEL[t.period], period_end: t.endDate ?? null,
      eps_avg: ee.avg ?? null, eps_low: ee.low ?? null, eps_high: ee.high ?? null,
      eps_year_ago: ee.yearAgoEps ?? null, eps_analysts: nz(ee.numberOfAnalysts),
      revenue_avg: nz(re.avg), revenue_low: nz(re.low), revenue_high: nz(re.high), revenue_analysts: nz(re.numberOfAnalysts),
      growth: t.growth ?? null,
      eps_trend: { current: tr.current ?? null, "7daysAgo": tr["7daysAgo"] ?? null, "30daysAgo": tr["30daysAgo"] ?? null,
        "60daysAgo": tr["60daysAgo"] ?? null, "90daysAgo": tr["90daysAgo"] ?? null },
      revisions_30d: { up: rv.upLast30days ?? null, down: rv.downLast30days ?? null },
    });
  }
  const history = ((r.earningsHistory || {}).history || []).map(raw).map((h) => ({
    quarter_end: toDate(h.quarter), eps_actual: h.epsActual ?? null, eps_estimate: h.epsEstimate ?? null,
    surprise_pct: h.surprisePercent != null ? round(h.surprisePercent * 100, 2) : null,
  }));
  const fd = raw(r.financialData || {}) || {};
  const rec = (((raw(r.recommendationTrend || {}) || {}).trend) || [{}])[0] || {};
  const cur = fd.currentPrice ?? price.regularMarketPrice ?? null;
  const tgt = fd.targetMeanPrice ?? null;
  return {
    symbol: price.symbol || normalizeSymbol(symbol), name: price.longName || price.shortName,
    currency: price.currency, price: cur,
    next_earnings: {
      date: next, date_range: dates.length > 1 ? dates : null, is_estimate: cal.isEarningsDateEstimate ?? null,
      already_passed: Boolean(next && next < today),
      note: next && next < today ? "This date has passed; Yahoo has not published the next date yet." : undefined,
      eps_avg: cal.earningsAverage ?? null, eps_low: cal.earningsLow ?? null, eps_high: cal.earningsHigh ?? null,
      revenue_avg: nz(cal.revenueAverage),
    },
    estimates, history,
    analysts: {
      recommendation: fd.recommendationKey ?? null,
      recommendation_mean: fd.recommendationMean ?? null, // 1 = strong buy ... 5 = strong sell
      count: fd.numberOfAnalystOpinions ?? null,
      votes: { strongBuy: rec.strongBuy ?? null, buy: rec.buy ?? null, hold: rec.hold ?? null, sell: rec.sell ?? null, strongSell: rec.strongSell ?? null },
      target_mean: tgt, target_high: fd.targetHighPrice ?? null, target_low: fd.targetLowPrice ?? null,
      upside_pct: tgt && cur ? round((tgt / cur - 1) * 100, 2) : null,
    },
  };
}

// ------------------------------------------------------------------ MCP (stdio, JSON-RPC 2.0)
const SYMBOL_HELP = "US ticker (AAPL, ^GSPC), Saudi 4-digit Tadawul code (2222 = Aramco; '.SR' is added), or alias TASI / SP500 / NASDAQ / DOW";
const RO = { readOnlyHint: true, openWorldHint: true };
const symbolOnly = { type: "object", properties: { symbol: { type: "string", description: SYMBOL_HELP } }, required: ["symbol"] };
const TOOLS = [
  { name: "get_quote", annotations: RO,
    description: "Latest price, change, day range, volume and 52-week range for one or more US or Saudi (Tadawul) stocks or indices. Data may be delayed.",
    inputSchema: { type: "object", properties: { symbols: { type: "array", items: { type: "string" }, minItems: 1, maxItems: 25, description: SYMBOL_HELP } }, required: ["symbols"] } },
  { name: "get_history", annotations: RO,
    description: "OHLCV price history (with adjusted close for daily+ bars) for a US or Saudi symbol.",
    inputSchema: { type: "object", required: ["symbol"], properties: {
      symbol: { type: "string", description: SYMBOL_HELP },
      range: { type: "string", enum: VALID_RANGES, default: "1mo" },
      interval: { type: "string", enum: VALID_INTERVALS, default: "1d", description: "Intraday intervals only cover recent history (Yahoo limit)." },
      max_rows: { type: "integer", minimum: 1, maximum: 2000, default: 300, description: "Return only the most recent N bars." } } } },
  { name: "get_financials", annotations: RO, inputSchema: symbolOnly,
    description: "Valuation and fundamentals: live P/E (price / latest 12-month EPS), Yahoo trailing and forward P/E, P/B, P/S, PEG, EV/EBITDA, market cap; last 5 quarters and 4 fiscal years of revenue, net income, EPS, FCF, debt, equity; net margin, ROE, debt/equity. Every figure has an as-of date; some can be stale." },
  { name: "get_earnings", annotations: RO, inputSchema: symbolOnly,
    description: "Next earnings date (flagged if already passed), consensus EPS/revenue estimates for current/next quarter and fiscal year with analyst counts, estimate trend and revisions, last 4 quarters' EPS surprises, analyst recommendation and price target." },
];

async function callTool(name, a) {
  const need = (k) => { if (a[k] == null) throw new MarketDataError(`missing required argument '${k}'`); return a[k]; };
  if (name === "get_quote") {
    const out = [];
    for (const s of need("symbols")) {
      try { out.push(await getQuote(s)); } catch (e) { out.push({ symbol: normalizeSymbol(s), error: e.message }); }
    }
    return out;
  }
  if (name === "get_history") {
    const rows = await getHistory(need("symbol"), a.range || "1mo", a.interval || "1d");
    const n = Number(a.max_rows || 300);
    return { symbol: normalizeSymbol(a.symbol), bars: rows.slice(-n).length, truncated: rows.length > n, rows: rows.slice(-n) };
  }
  if (name === "get_financials") return getFinancials(need("symbol"));
  if (name === "get_earnings") return getEarnings(need("symbol"));
  throw new MarketDataError(`unknown tool ${name}`);
}

async function handle(msg) {
  const { method, id } = msg;
  if (id === undefined || id === null) return null; // notification
  const ok = (result) => ({ jsonrpc: "2.0", id, result });
  switch (method) {
    case "initialize":
      return ok({
        protocolVersion: (msg.params && msg.params.protocolVersion) || "2025-06-18",
        capabilities: { tools: {} }, serverInfo: { name: "marketdata", version: "1.0.0" },
        instructions: "US and Saudi (Tadawul) market data from Yahoo Finance (unofficial, may be delayed). Saudi stocks use 4-digit codes, e.g. 2222, 1120.",
      });
    case "ping": return ok({});
    case "tools/list": return ok({ tools: TOOLS });
    case "tools/call": {
      const p = msg.params || {};
      if (!TOOLS.some((t) => t.name === p.name)) return { jsonrpc: "2.0", id, error: { code: -32602, message: `unknown tool ${p.name}` } };
      try {
        const data = await callTool(p.name, p.arguments || {});
        return ok({ content: [{ type: "text", text: JSON.stringify(data) }], isError: false });
      } catch (e) {
        if (!(e instanceof MarketDataError)) console.error(e);
        return ok({ content: [{ type: "text", text: `error: ${e.message}` }], isError: true });
      }
    }
    default:
      return { jsonrpc: "2.0", id, error: { code: -32601, message: `method not found: ${method}` } };
  }
}

const rl = readline.createInterface({ input: process.stdin });
rl.on("line", async (line) => {
  line = line.trim();
  if (!line) return;
  let reply;
  try { reply = await handle(JSON.parse(line)); } catch (e) {
    reply = { jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } };
  }
  if (reply) process.stdout.write(JSON.stringify(reply) + "\n");
});

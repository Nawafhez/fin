#!/usr/bin/env python3
"""MCP server exposing marketdata.py as tools Claude can call directly.

Stdio transport (newline-delimited JSON-RPC 2.0), standard library only.
Register with Claude Code via the repo's .mcp.json, or:
  claude mcp add marketdata -- python3 /path/to/fin/mcp_server.py
"""
from __future__ import annotations

import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import marketdata as md  # noqa: E402

SERVER_INFO = {"name": "marketdata", "version": "1.0.0"}
DEFAULT_PROTOCOL = "2025-06-18"

SYMBOL_HELP = ("US ticker (AAPL, ^GSPC), Saudi 4-digit Tadawul code (2222 = Aramco; '.SR' is added), "
               "or alias TASI / SP500 / NASDAQ / DOW")

TOOLS = [
    {
        "name": "get_quote",
        "description": "Latest price, change, day range, volume and 52-week range for one or more US or "
                       "Saudi (Tadawul) stocks or indices. Data may be delayed.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbols": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                       "maxItems": 25, "description": SYMBOL_HELP}},
            "required": ["symbols"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "get_history",
        "description": "OHLCV price history (with adjusted close for daily+ bars) for a US or Saudi symbol.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": SYMBOL_HELP},
                "range": {"type": "string", "enum": list(md.VALID_RANGES), "default": "1mo"},
                "interval": {"type": "string", "enum": list(md.VALID_INTERVALS), "default": "1d",
                             "description": "Intraday intervals only cover recent history (Yahoo limit)."},
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 300,
                             "description": "Return only the most recent N bars."},
            },
            "required": ["symbol"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "get_financials",
        "description": "Valuation and fundamentals: live P/E (price / latest 12-month EPS), Yahoo trailing "
                       "and forward P/E, P/B, P/S, PEG, EV/EBITDA, market cap; last 5 quarters and 4 fiscal "
                       "years of revenue, net income, EPS, FCF, debt, equity; net margin, ROE, debt/equity. "
                       "Every figure has an as-of date; some can be stale.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": SYMBOL_HELP}},
            "required": ["symbol"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "get_earnings",
        "description": "Next earnings date (flagged if already passed), consensus EPS/revenue estimates for "
                       "current/next quarter and fiscal year with analyst counts, estimate trend and "
                       "revisions, last 4 quarters' EPS surprises, analyst recommendation and price target.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": SYMBOL_HELP}},
            "required": ["symbol"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
]


def _call(name: str, args: dict):
    if name == "get_quote":
        out = []
        for s in args["symbols"]:
            try:
                out.append(md.get_quote(s))
            except md.MarketDataError as e:
                out.append({"symbol": md.normalize_symbol(s), "error": str(e)})
        return out
    if name == "get_history":
        rows = md.get_history(args["symbol"], args.get("range", "1mo"), args.get("interval", "1d"))
        n = int(args.get("max_rows", 300))
        return {"symbol": md.normalize_symbol(args["symbol"]), "bars": len(rows[-n:]),
                "truncated": len(rows) > n, "rows": rows[-n:]}
    if name == "get_financials":
        return md.get_financials(args["symbol"])
    if name == "get_earnings":
        return md.get_earnings(args["symbol"])
    raise KeyError(name)


def _handle(msg: dict):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification (e.g. notifications/initialized): no reply
        return None
    if method == "initialize":
        proto = (msg.get("params") or {}).get("protocolVersion") or DEFAULT_PROTOCOL
        result = {"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO,
                  "instructions": "US and Saudi (Tadawul) market data from Yahoo Finance (unofficial, "
                                  "may be delayed). Saudi stocks use 4-digit codes, e.g. 2222, 1120."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params") or {}
        name = p.get("name")
        if name not in {t["name"] for t in TOOLS}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        try:
            data = _call(name, p.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                      "isError": False}
        except KeyError as e:
            result = {"content": [{"type": "text", "text": f"error: missing required argument {e}"}],
                      "isError": True}
        except (md.MarketDataError, ValueError, TypeError) as e:
            result = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
        except Exception as e:  # keep the server alive on unexpected failures
            traceback.print_exc(file=sys.stderr)
            result = {"content": [{"type": "text", "text": f"unexpected error: {e}"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = _handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

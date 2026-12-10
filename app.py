"""SolScope — Solana token due-diligence API. Zero third-party dependencies."""
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import risk
import sources
import watchtower

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
PORT = int(os.environ.get("SOLSCOPE_PORT", "8088"))

CACHE = {}
RETRY_AFTER = {}
LOCK = threading.Lock()
TTL = 300
BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _volume(v):
    if isinstance(v, dict):
        return _f(v.get("h24"))
    return _f(v)


def get_scan(mint):
    """Serve fresh data when possible, otherwise a recent good snapshot.

    Upstream rate limits are routine, so a cached answer is far better than a
    degraded one that suddenly calls a healthy token risky.
    """
    now = time.time()
    with LOCK:
        item = CACHE.get(mint)

    if item and now - item["ts"] < TTL:
        return dict(item["data"], cached=True, stale=False)

    if item and now - RETRY_AFTER.get(mint, 0) < 20:
        return dict(item["data"], cached=True, stale=True)

    payload = scan(mint)
    errors = len(payload.get("errors") or {})

    if errors:
        with LOCK:
            RETRY_AFTER[mint] = now
        if item:
            return dict(item["data"], cached=True, stale=True)
        return dict(payload, cached=False, stale=True)

    with LOCK:
        CACHE[mint] = {"ts": now, "data": payload}
        RETRY_AFTER.pop(mint, None)
    return dict(payload, cached=False, stale=False)


def scan(mint):
    errors = {}
    meta = gt = gtinfo = market = None

    try:
        meta = sources.token_account(mint)
    except sources.SourceError as e:
        errors["solana_account"] = str(e)

    gt = None

    try:
        gtinfo = sources.gt_info(mint)
    except sources.SourceError as e:
        errors["geckoterminal_info"] = str(e)

    pools = None
    try:
        pools = sources.gt_pools(mint)
    except sources.SourceError as e:
        errors["geckoterminal_pools"] = str(e)

    try:
        market = sources.coingecko_contract(mint)
    except sources.SourceError as e:
        errors["coingecko"] = str(e)

    # Only hit the token endpoint when CoinGecko had nothing; saves a rate-limited call.
    if market is None:
        try:
            gt = sources.gt_token(mint)
        except sources.SourceError as e:
            errors["geckoterminal_token"] = str(e)

    # Pool reserves are the honest measure of exit depth; the token-level field
    # is null for freshly launched mints.
    if pools is not None:
        liquidity = sources.pool_liquidity(pools)
    else:
        liquidity = _f((gt or {}).get("total_reserve_in_usd"))

    verdict = risk.evaluate(mint, meta, market, gt, gtinfo, liquidity)

    supply_raw = int((meta or {}).get("supply") or 0)
    decimals = (meta or {}).get("decimals")
    supply_ui = None
    if supply_raw and decimals is not None:
        supply_ui = supply_raw / (10 ** decimals)

    # Unified market view: CoinGecko first, GeckoTerminal as fallback.
    md = (market or {}).get("market_data") or {}
    cg_name = (market or {}).get("name")
    cg_symbol = ((market or {}).get("symbol") or "").upper() or None
    cg_image = ((market or {}).get("image") or {}).get("small")

    if market:
        price = _f((md.get("current_price") or {}).get("usd"))
        mcap = _f((md.get("market_cap") or {}).get("usd"))
        fdv = _f((md.get("fully_diluted_valuation") or {}).get("usd"))
        volume = _f((md.get("total_volume") or {}).get("usd"))
        change = _f(md.get("price_change_percentage_24h"))
        ath = _f((md.get("ath") or {}).get("usd"))
        source = "coingecko"
    else:
        price = _f((gt or {}).get("price_usd"))
        mcap = _f((gt or {}).get("market_cap_usd"))
        fdv = _f((gt or {}).get("fdv_usd"))
        volume = _volume((gt or {}).get("volume_usd"))
        change = None
        ath = None
        source = "geckoterminal" if gt else None

    token = {
        "name": cg_name or (gt or {}).get("name"),
        "symbol": cg_symbol or ((gt or {}).get("symbol") or "").upper() or None,
        "image": cg_image or (gt or {}).get("image_url"),
    }

    holders = (gtinfo or {}).get("holders") or {}
    dist = holders.get("distribution_percentage") or {}
    buckets = []
    for key in ("top_10", "11_20", "21_40", "rest"):
        if key in dist:
            buckets.append({"bucket": key, "pct": _f(dist.get(key), 0.0) / 100.0})

    liq = liquidity

    payload = {
        "mint": mint,
        "token": token,
        "risk": verdict,
        "meta": {
            "mint_authority": (meta or {}).get("mintAuthority"),
            "freeze_authority": (meta or {}).get("freezeAuthority"),
            "decimals": decimals,
            "supply_raw": supply_raw,
            "supply_ui": supply_ui,
            "mint_authority_revoked": meta is not None and not (meta or {}).get("mintAuthority"),
            "freeze_authority_revoked": meta is not None and not (meta or {}).get("freezeAuthority"),
        },
        "market": {
            "price_usd": price,
            "market_cap_usd": mcap,
            "fdv_usd": fdv,
            "volume_24h_usd": volume,
            "change_24h_pct": change,
            "ath_usd": ath,
            "liquidity_usd": liq,
            "source": source,
        },
        "holders": {
            "count": holders.get("count"),
            "buckets": buckets,
        },
        "socials": {
            "twitter": (gtinfo or {}).get("twitter_handle"),
            "telegram": (gtinfo or {}).get("telegram_handle"),
            "websites": (gtinfo or {}).get("websites"),
        },
        "sources": {
            "solana": "ok" if meta else "error",
            "geckoterminal": "ok" if (gtinfo or pools is not None) else "error",
            "coingecko": "ok" if market else "error",
        },
        "errors": errors,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return payload


class Handler(BaseHTTPRequestHandler):
    server_version = "SolScope/0.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _file(self, path):
        if not os.path.isfile(path):
            self._json(404, {"error": "not found"})
            return
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as fh:
            data = fh.read()
        self._send(200, data, CONTENT_TYPES.get(ext, "application/octet-stream"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            self._json(200, {
                "ok": True,
                "service": "solscope",
                "version": "0.5",
                "coingecko": "pro" if sources.CG_KEY else "demo",
            })
            return

        if path == "/api/watchtower":
            qs = parse_qs(parsed.query)
            try:
                limit = int((qs.get("limit") or ["20"])[0])
            except ValueError:
                limit = 20
            level = (qs.get("level") or [None])[0]
            self._json(200, {
                "alerts": watchtower.feed(limit, level),
                "stats": watchtower.stats(),
            })
            return

        if path == "/api/alerts":
            qs = parse_qs(parsed.query)

            def _int(name, default):
                try:
                    return int((qs.get(name) or [default])[0])
                except (TypeError, ValueError):
                    return default

            level = (qs.get("level") or [None])[0]
            query = (qs.get("q") or [None])[0]
            self._json(200, watchtower.page(_int("offset", 0), _int("limit", 50), level, query))
            return

        if path == "/api/scan":
            qs = parse_qs(parsed.query)
            mint = (qs.get("mint") or [""])[0].strip()
            if not BASE58.match(mint):
                self._json(400, {"error": "invalid Solana mint address"})
                return
            try:
                payload = get_scan(mint)
            except Exception as e:  # noqa: BLE001 - surface any upstream failure
                self._json(502, {"error": "scan failed", "detail": f"{type(e).__name__}: {e}"})
                return
            self._json(200, payload)
            return

        if path in ("/", "/index.html"):
            self._file(os.path.join(STATIC, "index.html"))
            return

        if path in ("/all", "/all.html"):
            self._file(os.path.join(STATIC, "all.html"))
            return

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            safe = os.path.normpath(rel).replace("\\", "/")
            if safe.startswith("..") or os.path.isabs(safe):
                self._json(403, {"error": "forbidden"})
                return
            self._file(os.path.join(STATIC, safe))
            return

        self._json(404, {"error": "not found"})


def main():
    port = PORT
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    watchtower.init()
    watchtower.start()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"SolScope listening on 127.0.0.1:{port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()

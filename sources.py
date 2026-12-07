"""Data sources: GeckoTerminal (CoinGecko), CoinGecko API, Solana JSON-RPC.

All outbound calls are throttled per host and cached one level up.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

RPC_ENDPOINTS = [
    "https://solana-rpc.publicnode.com",
    "https://api.mainnet-beta.solana.com",
]
CG_PRO = "https://pro-api.coingecko.com/api/v3"
CG_DEMO = "https://api.coingecko.com/api/v3"
CG_KEY = os.environ.get("COINGECKO_PRO_KEY", "").strip()
CG_BASE = CG_PRO if CG_KEY else CG_DEMO
CG_HEADERS = {"x-cg-pro-api-key": CG_KEY} if CG_KEY else {}
GT_BASE = "https://api.geckoterminal.com/api/v2"

_UA = {
    "User-Agent": "SolScope/0.1 (hackathon build; +https://superteam.fun)",
    "Accept": "application/json",
}


class SourceError(Exception):
    pass


def _request(url, payload=None, timeout=18, extra_headers=None):
    headers = dict(_UA)
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        raise SourceError(f"HTTP {e.code}") from e
    except Exception as e:
        raise SourceError(f"{type(e).__name__}") from e


class _Throttle:
    """Minimum interval between calls to one host."""

    def __init__(self, interval):
        self.interval = interval
        self.lock = threading.Lock()
        self.last = 0.0

    def wait(self):
        with self.lock:
            gap = self.interval - (time.time() - self.last)
            if gap > 0:
                time.sleep(gap)
            self.last = time.time()


_cg = _Throttle(0.8)
_gt = _Throttle(2.0)


def _with_retry(fn):
    try:
        return fn()
    except SourceError as e:
        if "429" not in str(e):
            raise
        time.sleep(3.0)
        return fn()


def _cg_get(path, params=None):
    url = CG_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    def call():
        _cg.wait()
        return _request(url, extra_headers=CG_HEADERS)

    return _with_retry(call)


def _gt_get(path):
    url = GT_BASE + path

    def call():
        _gt.wait()
        return _request(url)

    return _with_retry(call)


def _rpc(method, params):
    last = None
    for attempt in range(2):
        for endpoint in RPC_ENDPOINTS:
            try:
                d = _request(endpoint, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                if "error" in d:
                    last = SourceError(str(d["error"])[:120])
                    continue
                return d.get("result")
            except SourceError as e:
                last = e
                continue
        if attempt == 0:
            time.sleep(0.5)
    raise last or SourceError("rpc unavailable")


# ---------- Solana JSON-RPC ----------

def token_account(mint):
    """Parsed mint account info, or None when the address is not a mint."""
    res = _rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    value = (res or {}).get("value")
    if not value:
        return None
    parsed = (value.get("data") or {}).get("parsed") or {}
    if parsed.get("type") != "mint":
        return None
    return parsed.get("info") or {}


# ---------- GeckoTerminal ----------

def gt_token(mint):
    d = _gt_get(f"/networks/solana/tokens/{mint}")
    return (d.get("data") or {}).get("attributes") or {}


def gt_info(mint):
    d = _gt_get(f"/networks/solana/tokens/{mint}/info")
    return (d.get("data") or {}).get("attributes") or {}


def gt_pools(mint):
    d = _gt_get(f"/networks/solana/tokens/{mint}/pools")
    return d.get("data") or []


def gt_new_pools(page=1):
    d = _gt_get(f"/networks/solana/new_pools?page={page}")
    return d.get("data") or []


def pool_liquidity(pools):
    """Deepest single pool in USD. Summing pools double-counts shared liquidity,
    and the honest question is 'how much can I exit through one pool'."""
    best = 0.0
    for pool in pools:
        raw = (pool.get("attributes") or {}).get("reserve_in_usd")
        try:
            best = max(best, float(raw))
        except (TypeError, ValueError):
            continue
    return best


# ---------- CoinGecko ----------

def coingecko_contract(mint):
    return _cg_get(
        f"/coins/solana/contract/{mint}",
        {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "false",
            "developer_data": "false",
            "sparkline": "false",
        },
    )

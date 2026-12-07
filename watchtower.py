"""Watchtower: continuously screen freshly launched Solana pools.

Every cycle it pulls new pools from GeckoTerminal, scores any mint it has not
seen before with the same engine the API uses, and stores the result so the
dashboard can show a live feed instead of waiting for someone to paste an address.

Deliberately does not call CoinGecko: brand-new tokens are rarely indexed there,
and the decisive signals (authorities, liquidity, concentration) are on-chain.
"""
import json
import os
import sqlite3
import time

import risk
import sources

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchtower.db")
INTERVAL = int(os.environ.get("WATCHTOWER_INTERVAL", "600"))
BATCH = int(os.environ.get("WATCHTOWER_BATCH", "6"))
START_DELAY = int(os.environ.get("WATCHTOWER_START_DELAY", "20"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    mint            TEXT PRIMARY KEY,
    symbol          TEXT,
    name            TEXT,
    score           REAL,
    level           TEXT,
    liquidity_usd   REAL,
    top10_pct       REAL,
    holders         INTEGER,
    mint_authority  TEXT,
    freeze_authority TEXT,
    factors         TEXT,
    scanned_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_scanned ON alerts (scanned_at DESC);
"""


def _conn():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _conn() as c:
        c.executescript(SCHEMA)


def _known(mints):
    if not mints:
        return set()
    marks = ",".join("?" for _ in mints)
    with _conn() as c:
        rows = c.execute(f"SELECT mint FROM alerts WHERE mint IN ({marks})", mints)
        return {r["mint"] for r in rows}


def _candidate_mints(pools):
    """Return [(mint, pool_reserve_usd)] from the new-pools listing."""
    out = []
    seen = set()
    for pool in pools:
        try:
            tid = pool["relationships"]["base_token"]["data"]["id"]
        except (KeyError, TypeError):
            continue
        mint = tid.split("_", 1)[-1]
        if mint in seen:
            continue
        seen.add(mint)
        reserve = None
        try:
            reserve = float((pool.get("attributes") or {}).get("reserve_in_usd"))
        except (TypeError, ValueError):
            pass
        out.append((mint, reserve))
    return out


def _scan(mint, reserve_hint=None):
    meta = None
    gtinfo = None

    try:
        meta = sources.token_account(mint)
    except sources.SourceError:
        pass
    try:
        gtinfo = sources.gt_info(mint)
    except sources.SourceError:
        pass

    # The listing already tells us the pool's USD reserve; no extra call needed.
    liquidity = reserve_hint
    verdict = risk.evaluate(mint, meta, None, None, gtinfo, liquidity)

    interesting = [
        f for f in verdict["factors"]
        if f["severity"] in ("critical", "high", "medium")
    ]
    interesting.sort(key=lambda f: -f["impact"])

    return {
        "mint": mint,
        "symbol": ((gtinfo or {}).get("symbol") or "").upper() or None,
        "name": (gtinfo or {}).get("name"),
        "score": verdict["score"],
        "level": verdict["level"],
        "liquidity_usd": liquidity,
        "top10_pct": (verdict["metrics"] or {}).get("top10_pct"),
        "holders": (verdict["metrics"] or {}).get("holder_count"),
        "mint_authority": (meta or {}).get("mintAuthority"),
        "freeze_authority": (meta or {}).get("freezeAuthority"),
        "factors": json.dumps(interesting[:3]),
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def cycle():
    pools = sources.gt_new_pools()
    candidates = _candidate_mints(pools)
    seen = _known([m for m, _ in candidates])
    todo = [(m, r) for m, r in candidates if m not in seen][:BATCH]
    if not todo:
        return 0

    stored = 0
    for mint, reserve in todo:
        try:
            row = _scan(mint, reserve)
        except Exception as e:  # noqa: BLE001 - one bad token must not kill the loop
            print(f"watchtower skip {mint[:8]}: {type(e).__name__}: {e}", flush=True)
            continue
        with _conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO alerts (mint, symbol, name, score, level,"
                " liquidity_usd, top10_pct, holders, mint_authority, freeze_authority,"
                " factors, scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    row["mint"], row["symbol"], row["name"], row["score"], row["level"],
                    row["liquidity_usd"], row["top10_pct"], row["holders"],
                    row["mint_authority"], row["freeze_authority"],
                    row["factors"], row["scanned_at"],
                ),
            )
        stored += 1
        print(f"watchtower {row['level']:8} {row['score']:5.1f} "
              f"{(row['symbol'] or '?')[:12]:12} {mint[:8]}", flush=True)
    return stored


def _loop():
    time.sleep(START_DELAY)
    init()
    while True:
        try:
            n = cycle()
            if n:
                print(f"watchtower cycle stored {n}", flush=True)
        except Exception as e:  # noqa: BLE001 - keep the thread alive
            print(f"watchtower cycle failed: {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVAL)


def start():
    import threading

    t = threading.Thread(target=_loop, name="watchtower", daemon=True)
    t.start()
    return t


def feed(limit=20, level=None):
    init()
    sql = "SELECT * FROM alerts"
    args = []
    if level:
        sql += " WHERE level = ?"
        args.append(level)
    sql += " ORDER BY scanned_at DESC, score ASC LIMIT ?"
    args.append(max(1, min(int(limit), 100)))

    with _conn() as c:
        rows = [dict(r) for r in c.execute(sql, args)]

    for r in rows:
        try:
            r["factors"] = json.loads(r["factors"] or "[]")
        except Exception:
            r["factors"] = []
    return rows


def stats():
    init()
    with _conn() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM alerts").fetchone()["n"]
        by_level = {
            r["level"]: r["n"]
            for r in c.execute("SELECT level, COUNT(*) AS n FROM alerts GROUP BY level")
        }
        last = c.execute("SELECT MAX(scanned_at) AS t FROM alerts").fetchone()["t"]
    return {"total": total, "by_level": by_level, "last_scan": last}

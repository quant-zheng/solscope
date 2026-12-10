"""Heuristic risk scoring for a Solana SPL token.

Score starts at 100 (safe) and loses points per red flag. This is a screening
heuristic, not financial advice.
"""

LEVELS = [
    (80, "SAFE", "No major red flags found in the checked surface."),
    (60, "CAUTION", "Some controls or concentration worth understanding."),
    (35, "RISKY", "Multiple red flags. Treat with high suspicion."),
    (0, "DANGER", "Severe red flags. Classic rug-pull surface."),
]

# Regulated issuers legitimately keep mint/freeze authority for issuance and
# redemption. Penalising them like an anonymous deployer would be wrong.
KNOWN_ISSUERS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "Circle (USDC)",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "Tether (USDT)",
}


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _slippage(sell_usd, reserve_usd):
    """Constant-product estimate of price impact for selling `sell_usd` into a pool.

    A 50/50 pool holds roughly half its USD reserve on the quote side, so the
    impact is sell / (quote_side + sell). This is an estimate, not a quote.
    """
    if not reserve_usd or reserve_usd <= 0:
        return None
    quote_side = reserve_usd / 2.0
    return sell_usd / (quote_side + sell_usd)


def _level(score):
    for threshold, name, blurb in LEVELS:
        if score >= threshold:
            return name, blurb
    return "DANGER", LEVELS[-1][2]


def _volume(v):
    if isinstance(v, dict):
        return _f(v.get("h24"))
    return _f(v)


def evaluate(mint, meta, market, gt, gtinfo, liquidity=None):
    factors = []
    score = 100.0

    def add(fid, label, severity, impact, detail):
        nonlocal score
        score -= impact
        factors.append({
            "id": fid, "label": label, "severity": severity,
            "impact": round(impact, 1), "detail": detail,
        })

    def good(fid, label, detail):
        factors.append({
            "id": fid, "label": label, "severity": "good",
            "impact": 0, "detail": detail,
        })

    def note(fid, label, detail):
        factors.append({
            "id": fid, "label": label, "severity": "info",
            "impact": 0, "detail": detail,
        })

    if not meta:
        add("not_a_mint", "Address is not a token mint", "critical", 100,
            "No parsed mint account exists at this address on Solana mainnet.")
        return _pack(mint, 0.0, factors, None, None)

    supply_raw = int(meta.get("supply") or 0)
    decimals = meta.get("decimals")
    mint_auth = meta.get("mintAuthority")
    freeze_auth = meta.get("freezeAuthority")
    issuer = KNOWN_ISSUERS.get(mint)

    if supply_raw <= 0:
        add("zero_supply", "Zero total supply", "critical", 40,
            "The mint reports no supply, so there is no circulating asset to value.")

    # --- Authorities ---
    if issuer:
        good("known_issuer", f"Recognised issuer: {issuer}",
             "This mint belongs to a regulated stablecoin issuer, so privileged "
             "authorities are expected design rather than a rug vector.")

    if mint_auth:
        if issuer:
            add("mint_authority", "Mint authority held by issuer", "low", 2,
                f"`{mint_auth}` can mint new supply as part of issuance. Expected for {issuer}, "
                "but still a centralisation point.")
        else:
            add("mint_authority", "Mint authority is still active", "critical", 35,
                f"`{mint_auth}` can mint unlimited new tokens at any time, diluting holders to zero.")
    else:
        good("mint_authority_ok", "Mint authority revoked",
             "Supply is fixed: nobody can mint more of this token.")

    if freeze_auth:
        if issuer:
            add("freeze_authority", "Freeze authority held by issuer", "low", 5,
                f"`{freeze_auth}` can freeze accounts for compliance. Expected for {issuer}, "
                "but balances are not censorship-resistant.")
        else:
            add("freeze_authority", "Freeze authority is still active", "high", 20,
                f"`{freeze_auth}` can freeze any holder's token account, blocking them from selling.")
    else:
        good("freeze_authority_ok", "Freeze authority revoked",
             "No account can be frozen by a privileged key.")

    # --- Holder concentration (GeckoTerminal distribution) ---
    top10_pct = None
    holder_count = None
    if gtinfo:
        holders = gtinfo.get("holders") or {}
        holder_count = holders.get("count")
        dist = holders.get("distribution_percentage") or {}
        raw_top10 = _f(dist.get("top_10"))
        if raw_top10 is not None:
            top10_pct = raw_top10 / 100.0

    if issuer:
        note("concentration_issuer", "Concentration not scored for a stablecoin",
             "Top-10 concentration on a regulated stablecoin mostly reflects issuer and "
             "market-maker wallets, so it is not a rug signal.")
    elif top10_pct is not None:
        if top10_pct >= 0.90:
            add("concentration", "Extreme holder concentration", "critical", 30,
                f"Top 10 holders control {top10_pct:.1%} of supply. One seller can crater the price.")
        elif top10_pct >= 0.70:
            add("concentration", "Very high holder concentration", "high", 20,
                f"Top 10 holders control {top10_pct:.1%} of supply.")
        elif top10_pct >= 0.50:
            add("concentration", "High holder concentration", "medium", 10,
                f"Top 10 holders control {top10_pct:.1%} of supply.")
        elif top10_pct >= 0.30:
            add("concentration", "Moderate holder concentration", "low", 4,
                f"Top 10 holders control {top10_pct:.1%} of supply.")
    else:
        note("concentration_unknown", "Holder distribution unavailable",
             "No concentrated-ownership data was returned, so concentration was not "
             "scored. Treat the score as incomplete rather than clean.")

    # --- On-chain liquidity ---
    reserve = liquidity
    if reserve is None:
        add("liquidity_unknown", "On-chain liquidity unknown", "medium", 12,
            "No pool reserves could be read, so exit depth was not scored. Treat the "
            "score as incomplete rather than clean.")
    elif reserve <= 0:
        add("liquidity", "No on-chain liquidity", "critical", 40,
            "No DEX pool reserves were found for this mint. There is no market to exit into.")
    elif reserve < 5_000:
        add("liquidity", "Effectively no on-chain liquidity", "critical", 35,
            f"Pools hold only ${reserve:,.0f}. Selling any size will collapse the price.")
    elif reserve < 50_000:
        add("liquidity", "Very thin liquidity", "high", 18,
            f"Pools hold ${reserve:,.0f}. Exits are expensive and easy to front-run.")
    elif reserve < 250_000:
        add("liquidity", "Thin liquidity", "medium", 8,
            f"Pools hold ${reserve:,.0f}.")
    else:
        good("liquidity_ok", "Deep on-chain liquidity",
             f"Pools hold ${reserve:,.0f} in reserves.")

    # --- What an actual exit costs ---
    slip500 = _slippage(500, reserve)
    slip2500 = _slippage(2500, reserve)
    if slip2500 is not None:
        if slip2500 >= 0.15:
            add("exit_slip", "A $2,500 exit is destroyed by slippage", "critical", 20,
                f"Selling $2,500 into the deepest pool would move the price about {slip2500:.0%}. "
                "That exit is not available at anything near the quoted price.")
        elif slip2500 >= 0.05:
            add("exit_slip", "A $2,500 exit costs real money", "high", 12,
                f"Selling $2,500 into the deepest pool would move the price about {slip2500:.0%}.")
        elif slip2500 >= 0.02:
            add("exit_slip", "A $2,500 exit slips", "medium", 6,
                f"Selling $2,500 into the deepest pool would move the price about {slip2500:.0%}.")
        else:
            good("exit_slip_ok", "A $2,500 exit barely moves the price",
                 f"Selling $2,500 into the deepest pool would move the price about {slip2500:.2%}.")

    # --- Social footprint ---
    if gtinfo:
        socials = [
            gtinfo.get("twitter_handle"),
            gtinfo.get("telegram_handle"),
            gtinfo.get("websites"),
        ]
        if not any(socials):
            add("no_socials", "No social footprint", "medium", 8,
                "No website, X account or Telegram is linked. Anonymous tokens with no "
                "public presence are the most common rug profile.")

        if gtinfo.get("gt_verified") is True:
            good("gt_verified", "GeckoTerminal verified",
                 "The token is verified by GeckoTerminal.")
        gt_score = gtinfo.get("gt_score")
        if gt_score is not None:
            note("gt_score", f"GeckoTerminal trust score: {float(gt_score):.2f}",
                 "Independent trust score published by GeckoTerminal.")

    # --- Market signals ---
    price = mcap = volume = change = None
    if market:
        md = market.get("market_data") or {}
        price = _f((md.get("current_price") or {}).get("usd"))
        mcap = _f((md.get("market_cap") or {}).get("usd"))
        volume = _f((md.get("total_volume") or {}).get("usd"))
        change = _f(md.get("price_change_percentage_24h"))

        if mcap is not None:
            if mcap < 100_000:
                add("micro_cap", "Micro-cap token", "high", 15,
                    f"Market cap is only ${mcap:,.0f}. Thin books, easy manipulation.")
            elif mcap < 1_000_000:
                add("micro_cap", "Very small market cap", "medium", 8,
                    f"Market cap is ${mcap:,.0f}.")

        if change is not None and change <= -50:
            add("crash", "Price collapsed in 24h", "high", 12,
                f"Down {change:.1f}% in 24 hours.")
    else:
        add("unverified", "Not indexed by CoinGecko", "medium", 10,
            "No market data available. Unlisted tokens have no independent price check.")

    score = max(0.0, min(100.0, score))

    # Missing data must never masquerade as safety.
    if liquidity is None and not market:
        score = min(score, 55)
    elif liquidity is None or not market:
        score = min(score, 70)

    level, blurb = _level(score)
    return _pack(mint, score, factors, level, blurb, supply_raw, decimals,
                 top10_pct, holder_count, reserve, price, mcap, volume, change,
                 slip500, slip2500)


def _pack(mint, score, factors, level, blurb, supply_raw=0, decimals=None,
          top10_pct=None, holder_count=None, liquidity=None,
          price=None, mcap=None, volume=None, change=None,
          slip500=None, slip2500=None):
    if level is None:
        level, blurb = _level(score)
    return {
        "mint": mint,
        "score": round(score, 1),
        "level": level,
        "verdict": blurb,
        "factors": factors,
        "metrics": {
            "supply": supply_raw,
            "decimals": decimals,
            "top10_pct": top10_pct,
            "holder_count": holder_count,
            "liquidity_usd": liquidity,
            "slippage_500": slip500,
            "slippage_2500": slip2500,
            "price_usd": price,
            "market_cap_usd": mcap,
            "volume_24h_usd": volume,
            "change_24h_pct": change,
        },
    }

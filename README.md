> **作品集项目** · 作者：郑汪洋（闲鱼「代码杂货铺」）
> 承接 Python 脚本定制 / 数据采集 / Excel 报表 · [看作品集](https://github.com/quant-zheng)

---

![screenshot](assets/screenshot.png)

---

# SolScope

**Explainable Solana token due diligence.** Paste a mint address, get a 0–100 risk
score with a written reason for every point deducted.

Live demo: **http://47-85-60-231.sslip.io/solscope/**

Built for the [Long Tail hackathon](https://superteam.fun/earn/hackathon/long-tail)
by CoinGecko API × Superteam.

---

## The problem

The long tail of Solana is where money gets lost. Thousands of tokens launch every
week, and the tools people use to check them show price charts — not exit risk.

A token can look alive and still be a rug: mint authority still live, 90% of supply in
ten wallets, and $900 of liquidity behind it.

## What it checks

Four independent signals, combined into one score:

| Signal | Source | Why it matters |
|---|---|---|
| Mint / freeze authority | Solana JSON-RPC (`getAccountInfo`) | A live mint authority can dilute you to zero; a freeze authority can stop you selling |
| Holder concentration | GeckoTerminal `/tokens/{mint}/info` | Top-10 share tells you how easily one seller can crater the price |
| Exit depth | GeckoTerminal `/tokens/{mint}/pools` | USD reserve of the **deepest single pool** — answers "can I actually get out" |
| **Exit slippage** | Derived from pool reserves | What a **$500 and $2,500 sell actually costs** in price impact, not just how much sits in the pool |
| Market context | CoinGecko `/coins/solana/contract/{mint}` | Price, market cap, 24h volume, drawdown |

## Design principles

**Every score is explainable.** No black-box number. Each factor states what was found,
why it matters, and how many points it cost.

**It admits what it doesn't know.** When upstream data is missing, SolScope caps its own
score (55 when both liquidity and market data are unavailable, 70 when only one is)
instead of returning a high score by default. A token with no verifiable data can never
be labelled `SAFE`.

**Recognised issuers are not punished.** USDC keeps live mint and freeze authorities by
design. A naive checker calls that a critical rug vector; SolScope recognises the issuer
and scores the same facts as low-severity centralisation.

**Rate limits don't produce fake verdicts.** Upstream APIs throttle aggressively. SolScope
retries on HTTP 429 and serves its last good snapshot rather than downgrading a healthy
token to "risky" because a request failed.

## Watchtower

Screening only helps if you know which token to check. Watchtower removes that step.

A background thread pulls the newest Solana pools from GeckoTerminal, scores every
mint it has not seen before with the same engine, and stores the verdict. The
dashboard shows the feed, so a launch that fails to reach SAFE is visible before
anyone thinks to ask about it.

First cycle, six brand-new launches:

| Token | Score | Exit liquidity | Verdict |
|---|---|---|---|
| ROTH | 70 | $20,613 | CAUTION |
| DOGBATON | 55 | $1,564 | RISKY |
| KOLO | 55 | $1,084 | RISKY |
| PRUPLE | 47 | $1,012 | RISKY |

None reached SAFE. That is the product: the default assumption for a fresh launch
should not be "fine until proven otherwise".

## Exit slippage, not just liquidity

A pool holding $1,300 is not "a bit thin" — it means selling $500 moves the price 43%,
and selling $2,500 moves it 79%. SolScope shows the number that matters:

| Token | Deepest pool | Sell $500 | Sell $2,500 |
|---|---|---|---|
| USDC | $9.9B | ~0% | ~0% |
| BONK | $186K | 0.53% | 2.6% |
| A fresh launch | $1,348 | **42.6%** | **78.8%** |

The estimate assumes a 50/50 constant-product pool and half the USD reserve on the
quote side: `impact = sell / (reserve/2 + sell)`. It is an estimate, not a quote —
real routers split orders across pools and add fees.

## Score bands

| Score | Level | Meaning |
|---|---|---|
| 80–100 | SAFE | No major red flags in the checked surface |
| 60–79 | CAUTION | Some controls or concentration worth understanding |
| 35–59 | RISKY | Multiple red flags |
| 0–34 | DANGER | Severe red flags, classic rug surface |

## Run it

No framework, no dependencies — Python 3 standard library only.

```bash
python3 app.py 8088
# open http://127.0.0.1:8088
```

Optional environment variables:

| Variable | Purpose |
|---|---|
| `SOLSCOPE_PORT` | HTTP port (default `8088`) |
| `COINGECKO_PRO_KEY` | CoinGecko Analyst key. When set, the app calls `pro-api.coingecko.com` with the `x-cg-pro-api-key` header; otherwise it falls back to the free demo endpoint. Read server-side only and never exposed to the browser. |

## API

```
GET /api/scan?mint=<solana-mint-address>
GET /api/health
```

Example response (abridged):

```json
{
  "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
  "token": { "name": "USDC", "symbol": "USDC" },
  "risk": {
    "score": 93.0,
    "level": "SAFE",
    "factors": [
      { "label": "Recognised issuer: Circle (USDC)", "severity": "good", "impact": 0 },
      { "label": "Mint authority held by issuer", "severity": "low", "impact": 2 }
    ]
  },
  "market": { "price_usd": 0.99976, "liquidity_usd": 9915351853.77 },
  "holders": { "count": 9671056, "buckets": [{ "bucket": "top_10", "pct": 0.3937 }] }
}
```

## Validation

| Token | Score | Result |
|---|---|---|
| USDC | 93 | SAFE — issuer recognised, deep liquidity, verified |
| BONK | 82 | SAFE — authorities revoked, top 10 hold 40.8%, $2,500 exit costs 2.6% |
| Fresh pump.fun pools | 35–55 | RISKY — as little as $888 of exit liquidity, $2,500 exit would slip 79% |

The last row is the point. Before the data-confidence fix, those same fresh tokens
scored 90/100 `SAFE`. Finding and fixing that false-safe path was the most important
part of building this.

## Deployment

```bash
sudo install -m 644 solscope.service /etc/systemd/system/
sudo systemctl enable --now solscope
```

Reverse-proxied under `/solscope/` by nginx.

## Sharing a result

Every scan is addressable: `/app/?mint=<address>` opens the app with that token already
scanned, and the **Copy link** button puts that URL on the clipboard. Useful for sending a
scored token to someone without asking them to paste anything.

## Roadmap

- Wallet-level exposure: "what is my portfolio's aggregate rug risk?"
- Historical score snapshots, to show a token degrading over time.
- Telegram/X alerts when a Watchtower score drops below a threshold.

## License

MIT

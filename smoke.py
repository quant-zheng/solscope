import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8088"

for mint in sys.argv[1:]:
    try:
        with urllib.request.urlopen(f"{BASE}/api/scan?mint={mint}", timeout=120) as r:
            d = json.load(r)
        rk = d["risk"]
        met = rk["metrics"]
        print(f"\n=== {d['token']['symbol'] or '?'} score={rk['score']} level={rk['level']} "
              f"holders={met.get('holder_count')} top10={met.get('top10_pct')} "
              f"liq={met.get('liquidity_usd')}")
        print(f"    sources={d['sources']} errors={d['errors']}")
        print(f"    buckets={d['holders']['buckets']}")
        for f in rk["factors"]:
            print(f"   [{f['severity']:8}] -{f['impact']:<5} {f['label']}")
    except Exception as e:
        print(f"\nFAIL {mint} {type(e).__name__}: {e}")

const $ = (id) => document.getElementById(id);

const form = $("scanform");
const input = $("mint");
const go = $("go");
const statusEl = $("status");
const results = $("results");

const LEVEL_COLOR = {
  SAFE: "#3ddc97",
  CAUTION: "#f5c451",
  RISKY: "#ff9350",
  DANGER: "#ff5c6c",
};

const BUCKET_LABEL = {
  top_10: "Top 10",
  "11_20": "11 – 20",
  "21_40": "21 – 40",
  rest: "Everyone else",
};

function money(n, digits = 2) {
  if (n === null || n === undefined) return "—";
  if (n >= 1e9) return "$" + (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return "$" + (n / 1e3).toFixed(1) + "K";
  return "$" + n.toFixed(digits);
}

function num(n, digits = 2) {
  if (n === null || n === undefined) return "—";
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(2) + "K";
  return n.toFixed(digits);
}

function pct(n, digits = 2) {
  if (n === null || n === undefined) return "—";
  return (n * 100).toFixed(digits) + "%";
}

function count(n) {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString();
}

function short(addr, head = 4, tail = 4) {
  if (!addr) return "—";
  if (addr.length <= head + tail + 1) return addr;
  return addr.slice(0, head) + "…" + addr.slice(-tail);
}

function setStatus(text, isError = false) {
  statusEl.className = isError ? "err" : "";
  statusEl.innerHTML = text;
}

function setLoading(on) {
  go.disabled = on;
  go.textContent = on ? "Scanning" : "Scan";
}

async function scan(mint) {
  results.classList.remove("show");
  setLoading(true);
  setStatus('<span class="spin"></span>Checking authorities on-chain, holder distribution and market depth…');

  try {
    const res = await fetch("api/scan?mint=" + encodeURIComponent(mint));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "scan failed");
    render(data);
    setStatus(
      data.cached
        ? "Served from cache (under 2 minutes old)."
        : "Fresh scan · " + data.generated_at
    );
  } catch (err) {
    setStatus("Scan failed: " + err.message, true);
  } finally {
    setLoading(false);
  }
}

function render(d) {
  const r = d.risk;
  const color = LEVEL_COLOR[r.level] || "#8a97ad";

  const ring = $("ring");
  ring.style.setProperty("--score", Math.round(r.score));
  ring.style.setProperty("--color", color);
  $("score").textContent = Math.round(r.score);

  const level = $("level");
  level.textContent = r.level;
  level.className = "level " + r.level;
  $("verdict").textContent = r.verdict;

  $("name").textContent = d.token.name || "Unindexed token";
  $("sym").textContent = d.token.symbol || "";
  $("addr").textContent = short(d.mint, 6, 6);

  const logo = $("logo");
  if (d.token.image) {
    logo.src = d.token.image;
    logo.style.display = "";
  } else {
    logo.style.display = "none";
  }

  const m = d.market || {};
  const met = r.metrics || {};
  const stats = [
    ["Price", m.price_usd != null ? "$" + Number(m.price_usd).toLocaleString(undefined, { maximumFractionDigits: 8 }) : "—", ""],
    ["Market cap", money(m.market_cap_usd), ""],
    ["On-chain liquidity", money(m.liquidity_usd), ""],
    [
      "Exit $2.5K costs",
      met.slippage_2500 != null ? "−" + (met.slippage_2500 * 100).toFixed(1) + "%" : "—",
      met.slippage_2500 == null ? "" : met.slippage_2500 > 0.05 ? "neg" : met.slippage_2500 > 0.02 ? "" : "pos",
    ],
    ["24h volume", money(m.volume_24h_usd), ""],
    [
      "24h change",
      m.change_24h_pct != null ? (m.change_24h_pct > 0 ? "+" : "") + Number(m.change_24h_pct).toFixed(2) + "%" : "—",
      m.change_24h_pct == null ? "" : m.change_24h_pct > 0 ? "pos" : "neg",
    ],
    ["Supply", num(met.supply != null && met.decimals != null ? met.supply / Math.pow(10, met.decimals) : null), ""],
    ["Holders", count(met.holder_count), ""],
    ["Top 10 hold", met.top10_pct != null ? pct(met.top10_pct, 1) : "—", ""],
  ];

  $("stats").innerHTML = stats
    .map(
      ([k, v, cls]) =>
        `<div class="stat"><div class="k">${k}</div><div class="v ${cls || ""}">${v}</div></div>`
    )
    .join("");

  const factors = [...r.factors].sort((a, b) => {
    const order = { critical: 0, high: 1, medium: 2, low: 3, info: 4, good: 5 };
    return (order[a.severity] ?? 6) - (order[b.severity] ?? 6);
  });

  $("factors").innerHTML = factors
    .map((f) => {
      const pts = f.impact > 0 ? "−" + f.impact : f.severity === "good" ? "✓" : "·";
      return `<div class="factor sev-${f.severity}">
        <div>
          <div class="t">${f.label}</div>
          <div class="d">${f.detail}</div>
        </div>
        <div class="pts">${pts}</div>
      </div>`;
    })
    .join("");

  const pills = [];
  const src = d.sources || {};
  pills.push(`<span class="pill ${src.solana === "ok" ? "ok" : "bad"}">Solana RPC ${src.solana}</span>`);
  pills.push(`<span class="pill ${src.geckoterminal === "ok" ? "ok" : "bad"}">GeckoTerminal ${src.geckoterminal}</span>`);
  pills.push(`<span class="pill ${src.coingecko === "ok" ? "ok" : "bad"}">CoinGecko ${src.coingecko}</span>`);
  if (d.meta.mint_authority_revoked) pills.push(`<span class="pill ok">mint auth revoked</span>`);
  else if (d.meta.mint_authority) pills.push(`<span class="pill bad">mint auth ${short(d.meta.mint_authority, 4, 4)}</span>`);
  if (d.meta.freeze_authority_revoked) pills.push(`<span class="pill ok">freeze auth revoked</span>`);
  else if (d.meta.freeze_authority) pills.push(`<span class="pill bad">freeze auth ${short(d.meta.freeze_authority, 4, 4)}</span>`);
  $("meta").innerHTML = pills.join("");

  const buckets = (d.holders && d.holders.buckets) || [];
  const countText = d.holders && d.holders.count != null
    ? `${count(d.holders.count)} unique holders indexed by GeckoTerminal.`
    : "Holder count unavailable.";

  $("dist").innerHTML =
    `<p class="verdict" style="margin:0 0 14px">${countText}</p>` +
    (buckets.length
      ? buckets
          .map(
            (b) => `<div style="margin-bottom:12px">
              <div style="display:flex;justify-content:space-between;font-size:12.5px">
                <span>${BUCKET_LABEL[b.bucket] || b.bucket}</span>
                <span style="color:#8a97ad">${pct(b.pct, 2)}</span>
              </div>
              <div class="bar" style="height:7px"><i style="width:${Math.min(100, b.pct * 100)}%"></i></div>
            </div>`
          )
          .join("")
      : `<p style="color:#8a97ad;font-size:13px">No distribution data returned.</p>`);

  results.classList.add("show");
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const mint = input.value.trim();
  if (mint.length < 32) {
    setStatus("That does not look like a Solana mint address.", true);
    return;
  }
  scan(mint);
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    input.value = chip.dataset.mint;
    scan(chip.dataset.mint);
  });
});

async function loadTower() {
  const statsEl = $("tower-stats");
  const tower = $("tower");
  try {
    const r = await fetch("api/watchtower?limit=12", { cache: "no-store" });
    const d = await r.json();
    const s = d.stats || {};
    const last = (s.last_scan || "").replace("T", " ").replace("Z", "");
    statsEl.innerHTML = `${s.total || 0} screened${last ? " · " + last : ""}` +
      ` · <a href="all" style="color:#3ddc97">see every scan →</a>`;

    const alerts = d.alerts || [];
    if (!alerts.length) {
      tower.innerHTML =
        '<p style="color:#8a97ad;font-size:13px">Watchtower is warming up — the first cycle runs shortly after boot.</p>';
      return;
    }

    tower.innerHTML = alerts
      .map((a) => {
        const color = LEVEL_COLOR[a.level] || "#8a97ad";
        const f = (a.factors || [])[0];
        const liq = a.liquidity_usd != null ? money(a.liquidity_usd) : "—";
        const top10 = a.top10_pct != null ? (a.top10_pct * 100).toFixed(1) + "%" : "—";
        return `<div class="factor" style="border-left-color:${color}">
          <div>
            <div class="t">
              <span style="color:${color};font-weight:750;margin-right:8px">${Number(a.score).toFixed(0)}</span>
              ${a.symbol || "?"}
              <span style="color:${color};font-size:11px;letter-spacing:1px;margin-left:8px">${a.level}</span>
            </div>
            <div class="d">${f ? f.label : "no major flags"} · liquidity ${liq} · top10 ${top10}</div>
          </div>
          <div class="pts" style="color:#5d6a80">${a.mint ? a.mint.slice(0, 4) + "…" + a.mint.slice(-4) : ""}</div>
        </div>`;
      })
      .join("");
  } catch (err) {
    statsEl.textContent = "offline";
  }
}

loadTower();
setInterval(loadTower, 60000);


// DEEP_LINK: /app/?mint=<address> opens straight to a scored token.
(function () {
  const q = new URLSearchParams(location.search).get("mint");
  if (!q || !input) return;
  input.value = q.trim();
  setTimeout(function () {
    if (form && form.requestSubmit) form.requestSubmit();
    else if (form) form.dispatchEvent(new Event("submit", { cancelable: true }));
  }, 250);
})();

"""AstroTrade web dashboard.

A small FastAPI app: pick a dataset, run the astrological backtest, and
interactively inspect price charts, strategy equity, signals and the
upcoming astro event calendar. Serves on 0.0.0.0 so it works as a live
preview; all assets are self-contained (no CDN).

Run:  python run_astro_trade.py   (opens http://localhost:8100)
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .data import DATASETS, get_dataset, load_csv, synthetic_series
from .engine import run_backtest
from .ephemeris import compute_day, next_events
from .live import fetch_panchang, panchang_summary, live_dataset_choices
from .strategies import default_strategies

UPLOAD_DIR = Path(os.environ.get("ASTRO_UPLOAD_DIR", "data/uploads"))

app = FastAPI(title="AstroTrade - Financial Astrology Strategy Lab")

# Cache of uploaded datasets: name -> price points.
_uploads: dict[str, list[dict]] = {}


def _dataset_choices() -> list[dict]:
    choices = [{"id": k, "name": v["name"]} for k, v in DATASETS.items()]
    # Live Binance sources (real BTC/USDT & ETH/USDT, no API key).
    choices.extend(live_dataset_choices())
    for name, rows in _uploads.items():
        span = (rows[-1]["date"] - rows[0]["date"]).days
        choices.append({"id": name, "name": f"{name} (uploaded, {span}d)"})
    return choices


@app.get("/api/datasets")
def api_datasets():
    return {"datasets": _dataset_choices()}


@app.get("/api/panchang")
def api_panchang(city: str = "mumbai"):
    """Today's Vedic Panchang from Nitya Panchangam (free, no API key).

    Returns tithi, nakshatra, yoga, karana, sunrise/sunset and muhurta
    (rahu kalam, yamagandam, abhijit) plus Sun/Moon longitudes - the
    daily planetary options the Vedic strategies are built around.
    Falls back to None (HTTP 503) if the free API is unreachable.
    """
    data = fetch_panchang(city=city)
    if data is None:
        return JSONResponse({"error": "Panchang service unreachable"}, status_code=503)
    return {"panchang": panchang_summary(data)}


@app.get("/api/calendar")
def api_calendar(days: int = 60):
    events = next_events(datetime.now(timezone.utc), days=days)
    return {
        "events": [
            {"date": e["date"].date().isoformat(), "kind": e["kind"], "detail": e["detail"]}
            for e in events
        ]
    }


@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = (file.filename or "upload.csv").replace(".csv", "").replace("/", "_")
    path = UPLOAD_DIR / f"{name}.csv"
    content = await file.read()
    path.write_bytes(content)
    try:
        rows = load_csv(str(path))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    _uploads[name] = rows
    return {"ok": True, "dataset": name, "rows": len(rows),
            "start": rows[0]["date"].date().isoformat(),
            "end": rows[-1]["date"].date().isoformat()}


@app.get("/api/backtest")
def api_backtest(dataset: str = "btc", fee: float = 10.0):
    if dataset in DATASETS or dataset in ("btc_live", "eth_live"):
        prices = get_dataset(dataset)
    elif dataset in _uploads:
        prices = _uploads[dataset]
    else:
        return JSONResponse({"error": f"Unknown dataset {dataset!r}"}, status_code=400)

    # Fresh strategies for every run (they are stateful).
    strategies = default_strategies()
    report = run_backtest(prices, strategies=strategies, initial_cash=10_000.0, fee_bps=fee)

    # Astro calendar overlay for the chart (phases + retrogrades).
    first, last = prices[0]["date"], prices[-1]["date"]
    overlay: list[dict] = []
    for i in range((last - first).days + 1):
        day = compute_day(first + timedelta(days=i))
        if day.is_new_moon or day.is_full_moon:
            overlay.append({
                "date": day.date.date().isoformat(),
                "kind": "eclipse" if day.is_eclipse else ("new" if day.is_new_moon else "full"),
            })

    merc_retro: list[str] = []
    prev = None
    for i in range((last - first).days + 1):
        day = compute_day(first + timedelta(days=i))
        r = day.retrogrades["Mercury"]
        today = (first + timedelta(days=i)).date().isoformat()
        if r and prev is False:
            merc_retro.append(today + "|start")
        if not r and prev is True:
            merc_retro.append(today + "|end")
        prev = r

    return {
        "dataset": dataset,
        "range": {"start": first.date().isoformat(), "end": last.date().isoformat()},
        "report": report.to_dict(),
        "overlay": {"moon_phases": overlay, "mercury_retro": merc_retro},
    }


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(HTML_PAGE)


HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AstroTrade - Financial Astrology Strategy Lab</title>
<style>
  :root { --bg:#0d1117; --panel:#161b22; --line:#2d333b; --fg:#e6edf3; --mut:#8b949e;
          --green:#3fb950; --red:#f85149; --blue:#58a6ff; --amber:#d29922; --purple:#bc8cff; }
  * { box-sizing:border-box; }
  body { margin:0; font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
         background:var(--bg); color:var(--fg); }
  header { padding:18px 24px; border-bottom:1px solid var(--line); display:flex;
           align-items:baseline; gap:14px; flex-wrap:wrap; }
  header h1 { margin:0; font-size:20px; }
  header .sub { color:var(--mut); font-size:13px; }
  .disclaimer { background:#221c0b; border-bottom:1px solid #3a2f10; color:#d29922;
                padding:8px 24px; font-size:12.5px; }
  main { max-width:1180px; margin:0 auto; padding:20px 24px 60px; }
  .panel { background:var(--panel); border:1px solid var(--line); border-radius:10px;
           padding:16px; margin-bottom:18px; }
  .panel h2 { margin:0 0 12px; font-size:15px; color:var(--mut); text-transform:uppercase;
              letter-spacing:.05em; }
  .controls { display:flex; gap:14px; flex-wrap:wrap; align-items:center; }
  label.ctl { color:var(--mut); display:flex; align-items:center; gap:6px; }
  select, input[type=number] { background:#0d1117; color:var(--fg); border:1px solid var(--line);
        border-radius:6px; padding:6px 10px; font-size:13px; }
  button { background:var(--blue); border:none; color:#0d1117; font-weight:600; padding:8px 22px;
           border-radius:6px; cursor:pointer; font-size:14px; }
  button:disabled { opacity:.5; cursor:wait; }
  .grid2 { display:grid; grid-template-columns:1fr 300px; gap:18px; }
  @media (max-width:900px){ .grid2 { grid-template-columns:1fr; } }
  canvas { width:100%; height:380px; display:block; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { padding:7px 10px; text-align:right; border-bottom:1px solid var(--line); }
  th { color:var(--mut); font-weight:600; }
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) { text-align:left; }
  tr.row { cursor:pointer; }
  tr.row:hover { background:#1c2129; }
  tr.sel { background:#1c2433; }
  .pos { color:var(--green); } .neg { color:var(--red); }
  .pill { display:inline-block; padding:1px 8px; border-radius:99px; font-size:11.5px; }
  .pill.bull { background:#12361d; color:var(--green); }
  .pill.bear { background:#3a1417; color:var(--red); }
  .pill.neu { background:#21262d; color:var(--mut); }
  .cal { max-height:380px; overflow:auto; }
  .cal .ev { padding:7px 4px; border-bottom:1px solid var(--line); font-size:13px; }
  .cal .d { color:var(--mut); font-size:12px; }
  .legend { display:flex; gap:16px; flex-wrap:wrap; margin-top:10px; font-size:12px; color:var(--mut); }
  .legend span::before { content:""; display:inline-block; width:10px; height:10px;
           border-radius:2px; margin-right:5px; vertical-align:-1px; }
  .lg-buy::before{background:var(--green)} .lg-sell::before{background:var(--red)}
  .lg-new::before{background:var(--blue)} .lg-full::before{background:var(--purple)}
  .lg-retro::before{background:rgba(248,81,73,.35)} .lg-eq::before{background:var(--amber)}
  #sigList { max-height:300px; overflow:auto; font-size:12.5px; }
  #sigList .s { padding:5px 4px; border-bottom:1px solid var(--line); }
  .muted { color:var(--mut); }
  .err { color:var(--red); }
</style>
</head>
<body>
<header>
  <h1>🔮 AstroTrade</h1>
  <span class="sub">Financial-astrology strategy lab for crypto markets</span>
</header>
<div class="disclaimer">⚠️ Educational/experimental only. Financial astrology is not a
scientific trading method and nothing here is financial advice. Results are
backtests on synthetic or user-supplied data.</div>

<main>
  <div class="panel">
    <div class="controls">
      <label class="ctl">Dataset
        <select id="dataset"></select>
      </label>
      <label class="ctl">Fee (bps) <input id="fee" type="number" value="10" min="0" max="200"></label>
      <button id="run">Run backtest</button>
      <span id="status" class="muted"></span>
    </div>
    <div class="controls" style="margin-top:12px">
      <label class="ctl">Main chart
        <select id="view">
          <option value="price">Price + combined signals</option>
          <option value="equity">Equity curves</option>
        </select>
      </label>
      <label class="ctl"><input type="checkbox" id="showRetro" checked> Mercury retrograde bands</label>
      <label class="ctl"><input type="checkbox" id="showPhases" checked> Moon phase markers</label>
    </div>
  </div>

  <div class="grid2">
    <div class="panel">
      <h2>Chart</h2>
      <canvas id="chart" width="1100" height="380"></canvas>
      <div class="legend">
        <span class="lg-buy">BUY</span><span class="lg-sell">SELL</span>
        <span class="lg-new">New Moon</span><span class="lg-full">Full Moon</span>
        <span class="lg-retro">Mercury retrograde</span><span class="lg-eq">Equity</span>
      </div>
    </div>
    <div class="panel">
      <h2>Astro calendar</h2>
      <div class="cal" id="calendar"></div>
    </div>
  </div>

  <div class="panel">
    <h2>Today's Panchang <span class="muted" style="font-weight:400;text-transform:none;letter-spacing:0">· live from Nitya Panchangam (free)</span></h2>
    <div id="panchang" class="muted">Loading panchang…</div>
  </div>

  <div class="panel">
    <h2>Strategy performance <span class="muted" style="text-transform:none">(click a row to see its signals)</span></h2>
    <table>
      <thead><tr>
        <th>Strategy</th><th>Description</th><th>Return %</th><th>CAGR %</th>
        <th>Max DD %</th><th>Sharpe</th><th>Trades</th><th>Win %</th>
      </tr></thead>
      <tbody id="stratRows"></tbody>
    </table>
  </div>

  <div class="panel">
    <h2 id="sigTitle">Signals</h2>
    <div id="sigList" class="muted">Run a backtest, then click a strategy row.</div>
  </div>
</main>

<script>
let DATA = null;          // last backtest result
let selected = "combined";

const $ = id => document.getElementById(id);

async function init() {
  const r = await fetch("/api/datasets");
  const d = await r.json();
  const sel = $("dataset");
  d.datasets.forEach(x => {
    const o = document.createElement("option");
    o.value = x.id; o.textContent = x.name;
    sel.appendChild(o);
  });
  sel.addEventListener("change", () => run());
  $("run").addEventListener("click", run);
  $("view").addEventListener("change", draw);
  $("showRetro").addEventListener("change", draw);
  $("showPhases").addEventListener("change", draw);
  await run();
  const c = await fetch("/api/calendar?days=60");
  const cal = await c.json();
  $("calendar").innerHTML = cal.events.map(e =>
    `<div class="ev"><span class="d">${e.date}</span> ${e.detail}</div>`).join("") ||
    `<div class="muted">No events in the next 60 days.</div>`;
  loadPanchang();
}

async function loadPanchang() {
  const el = $("panchang");
  try {
    const r = await fetch("/api/panchang?city=mumbai");
    if (!r.ok) throw new Error("panchang unavailable");
    const d = await r.json();
    const p = d.panchang || {};
    if (!p.date) throw new Error("no panchang data");
    el.innerHTML =
      `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px 18px">` +
      item("Date", p.date) + item("Tithi", p.tithi) +
      item("Nakshatra", p.nakshatra + (p.nakshatra_pada ? ` (pada ${p.nakshatra_pada})` : "")) +
      item("Yoga", p.yoga) + item("Karana", p.karana) + item("Vara", p.vara) +
      item("Sunrise", p.sunrise) + item("Sunset", p.sunset) +
      item("Rahu Kalam", p.rahu_kalam) + item("Yamagandam", p.yamagandam) +
      item("Abhijit Muhurtam", p.abhijit_muhurtam) +
      item("Sun long.", p.sun_longitude != null ? p.sun_longitude + "°" : "—") +
      item("Moon long.", p.moon_longitude != null ? p.moon_longitude + "°" : "—") +
      `</div>`;
    el.className = "";
  } catch (e) {
    el.textContent = "Panchang service unreachable right now - Vedic signals fall back to the built-in ephemeris.";
    el.className = "muted";
  }
}
function item(label, value) {
  return `<div><div class="muted" style="font-size:11.5px">${label}</div>` +
         `<div style="font-weight:600">${value || "—"}</div></div>`;
}

async function run() {
  $("status").textContent = "running backtest…";
  $("run").disabled = true;
  try {
    const r = await fetch(`/api/backtest?dataset=${encodeURIComponent($("dataset").value)}&fee=${$("fee").value}`);
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    DATA = d;
    selected = "combined";
    renderTables();
    draw();
    $("status").textContent = `done · ${d.range.start} → ${d.range.end}`;
  } catch (e) {
    $("status").textContent = "";
    $("status").className = "err";
    $("status").textContent = e.message;
  } finally { $("run").disabled = false; }
}

function fmtPct(v) {
  if (v === null || v === undefined) return "";
  const n = Number(v);
  return (n > 0 ? "+" : "") + n.toFixed(1) + "%";
}

function renderTables() {
  const rep = DATA.report;
  const rows = [...rep.strategies.map(s => ({s, name: s.name})),
                {s: rep.combined, name: "combined"}];
  $("stratRows").innerHTML = rows.map(({s}) => `
    <tr class="row ${s.name === selected ? "sel" : ""}" data-name="${s.name}">
      <td>${s.label}</td><td class="muted">${s.description}</td>
      <td class="${s.metrics.total_return_pct >= 0 ? "pos" : "neg"}">${fmtPct(s.metrics.total_return_pct)}</td>
      <td>${fmtPct(s.metrics.cagr_pct)}</td>
      <td class="neg">${s.metrics.max_drawdown_pct.toFixed(1)}%</td>
      <td>${s.metrics.sharpe}</td>
      <td>${s.metrics.trades}</td>
      <td>${s.metrics.win_rate_pct}%</td>
    </tr>`).join("");
  document.querySelectorAll("#stratRows tr.row").forEach(tr =>
    tr.addEventListener("click", () => { selected = tr.dataset.name; renderTables(); renderSigs(); draw(); }));
  renderSigs();
}

function renderSigs() {
  const rep = DATA.report;
  const s = (rep.combined && rep.combined.name === selected) ? rep.combined
            : rep.strategies.find(x => x.name === selected);
  if (!s) return;
  $("sigTitle").textContent = "Signals · " + s.label;
  const recent = s.signals.slice(-60).reverse();
  $("sigList").innerHTML = recent.length ? recent.map(sig => `
    <div class="s"><span class="pill ${sig.action === "BUY" ? "bull" : sig.action === "SELL" ? "bear" : "neu"}">${sig.action}</span>
    <span class="d">${sig.date}</span> · ${sig.reason}</div>`).join("")
    : "<div class='muted'>No trade signals.</div>";
}

function draw() {
  const cv = $("chart"), ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height, PAD = {l: 60, r: 16, t: 14, b: 26};
  ctx.clearRect(0, 0, W, H);
  if (!DATA) return;
  const rep = DATA.report;
  const view = $("view").value;
  const s = rep.combined.name === selected ? rep.combined : rep.strategies.find(x => x.name === selected);
  const series = (s ? s.equity : rep.combined.equity).map(p => p.value);
  const prices = rep.strategies[0].equity.map(p => p.price);
  const n = prices.length;
  const x = i => PAD.l + (W - PAD.l - PAD.r) * (i / Math.max(n - 1, 1));
  const yv = v => {
    const lo = Math.min(...series), hi = Math.max(...series);
    return H - PAD.b - (H - PAD.t - PAD.b) * ((v - lo) / Math.max(hi - lo, 1e-9));
  };
  const yp = p => {
    const lo = Math.min(...prices), hi = Math.max(...prices);
    return H - PAD.b - (H - PAD.t - PAD.b) * ((p - lo) / Math.max(hi - lo, 1e-9));
  };

  // Grid + axis labels.
  ctx.strokeStyle = "#2d333b"; ctx.fillStyle = "#8b949e"; ctx.font = "11px sans-serif";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 4; g++) {
    const yy = PAD.t + (H - PAD.t - PAD.b) * g / 4;
    ctx.beginPath(); ctx.moveTo(PAD.l, yy); ctx.lineTo(W - PAD.r, yy); ctx.stroke();
  }
  ctx.textAlign = "right";
  const lastVal = view === "equity" ? series[series.length - 1] : prices[n - 1];
  const lastY = view === "equity" ? yv(lastVal) : yp(lastVal);
  ctx.fillText(view === "equity" ? lastVal.toFixed(0) : lastVal.toLocaleString(), PAD.l - 6, lastY + 4);

  // Mercury retrograde bands.
  if ($("showRetro").checked && DATA.overlay.mercury_retro) {
    const bands = groupRetro(DATA.overlay.mercury_retro);
    bands.forEach(([a, b]) => {
      ctx.fillStyle = "rgba(248,81,73,0.08)";
      const x0 = dateIndex(a), x1 = dateIndex(b);
      if (x0 != null && x1 != null) ctx.fillRect(x(x0), PAD.t, x(x1) - x(x0), H - PAD.t - PAD.b);
    });
  }

  // Main line.
  ctx.strokeStyle = "#e6edf3"; ctx.lineWidth = 1.6;
  ctx.beginPath();
  (view === "equity" ? series : prices).forEach((v, i) => {
    const yy = (view === "equity" ? yv(v) : yp(v));
    i ? ctx.lineTo(x(i), yy) : ctx.moveTo(x(i), yy);
  });
  ctx.stroke();

  // Moon phase markers.
  if ($("showPhases").checked) {
    DATA.overlay.moon_phases.forEach(ev => {
      const i = dateIndex(ev.date);
      if (i == null) return;
      ctx.fillStyle = ev.kind === "full" ? "#bc8cff" : "#58a6ff";
      ctx.beginPath(); ctx.arc(x(i), PAD.t + 6, 3, 0, 7); ctx.fill();
    });
  }

  // Signal markers for the selected strategy.
  const sigs = (s ? s.signals : []);
  sigs.forEach(sig => {
    const i = dateIndex(sig.date);
    if (i == null) return;
    const yy = view === "equity" ? yv(series[i]) : yp(prices[i]);
    ctx.fillStyle = sig.action === "BUY" ? "#3fb950" : "#f85149";
    ctx.beginPath();
    if (sig.action === "BUY") {
      ctx.moveTo(x(i), yy - 6); ctx.lineTo(x(i) - 5, yy - 12); ctx.lineTo(x(i) + 5, yy - 12);
    } else {
      ctx.moveTo(x(i), yy + 6); ctx.lineTo(x(i) - 5, yy + 12); ctx.lineTo(x(i) + 5, yy + 12);
    }
    ctx.closePath(); ctx.fill();
  });

  // X axis date labels.
  ctx.textAlign = "center";
  for (let k = 0; k <= 5; k++) {
    const i = Math.round(n * k / 5);
    ctx.fillText(prices[i].date ? prices[i].date.slice(0, 7) : "", x(i), H - 8);
  }
}

function dateIndex(iso) {
  if (!DATA || !iso) return null;
  const start = DATA.report.strategies[0].equity[0].date;
  const d = new Date(iso);
  const s = new Date(start);
  return Math.round((d - s) / 86400000);
}

function groupRetro(list) {
  // list entries: "date|start" / "date|end" strings
  const out = []; let start = null;
  const items = list.map(s => {
    const [d, kind] = s.split("|");
    return {d, kind};
  }).sort((a, b) => new Date(a.d) - new Date(b.d));
  for (const it of items) {
    if (it.kind === "start") start = it.d;
    else if (start) { out.push([start, it.d]); start = null; }
  }
  return out;
}

init();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("ASTRO_PORT", "8100"))
    uvicorn.run(app, host="0.0.0.0", port=port)

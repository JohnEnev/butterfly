# Butterfly — European Power Grid What-If Machine

**Live demo: [butterfly-dusky.vercel.app](https://butterfly-dusky.vercel.app)**

![Butterfly: Storm Zeynep with German wind cut by 50%](static/og.png)

> **An interactive what-if machine for Europe's power grid.** Click a power plant to shut it down — or cut German Wind by 50% — and watch **F13 Espresso** vector SVGs physically react as cross-border power-flow arcs surge across the **Espresso Map of Europe**, while live **€/MWh wholesale clearing prices**, **gCO₂/kWh carbon intensity**, and **50.00 Hz grid frequency** update in < 1 ms.
>
> Butterfly is an **illustrative** model for exploring cause and effect, not a forecast or a calibrated market simulation.

---

## The 10-Second Demo Moment

1. Launch on the **Winter Dunkelflaute (`2022-12-12`)** scenario, nudged by air-quality sensor readings from **ClickHouse's 20.69B-row `environmental.sensors`** dataset.
2. Click the **Nuclear** or **Gas** F13 Espresso power plant card to **shut it down** (or hit **`German Wind −50%`**).
3. Watch simultaneously:
   - The embedded **Espresso semantic vector SVGs** physically respond — wind turbine rotors slow or halt, offline plants black out with `[OFFLINE]` stamps, and gas/coal backup meters ignite amber → crimson.
   - Live animated SVG transmission arcs overlaid directly onto the **Espresso Map of Europe** thicken, reverse direction if needed, and shift **emerald → amber → crimson** as France, Norway, Poland, Spain, and Italy absorb the shock.
   - Slide the **2D Vector ↔ 3D Realistic X-Ray** slider to reveal pixel-aligned Espresso `photo: true` 3D renders beneath every power plant.
   - Click **Generate Live Espresso Mix Chart** to have F13 Espresso render your exact simulated Baseline vs What-If GW mix as a live vector chart inline.

---

## Architecture & Tech Stack

**Zero external dependencies (`pip install` / `npm install` not required!)**
- **Backend:** Pure Python 3.13 stdlib (`http.server.ThreadingHTTPServer`, `urllib.request`, `sqlite3`, `xml.etree.ElementTree`, `json`) on port `8003` (configurable via `PORT`).
- **Frontend:** Static HTML5 + CSS3 + ES Modules (`static/index.html`, `static/styles.css`, `static/app.js`).

### Sponsor Integrations

| Pillar | Integration | Role in Butterfly |
|---|---|---|
| **F13 Espresso** | `POST /v1/chat/completions` (`model: "espresso"`, `photo: true` for plants) | Real vector Map of Europe + 5 isometric single-object semantic vector power plants (`wind`, `solar`, `nuclear`, `gas`, `hydro`) with pixel-aligned 3D photos + live on-demand stacked-bar Energy Mix chart (`POST /api/espresso/chart`). |
| **ClickHouse** | `https://sql-clickhouse.clickhouse.com` (`environmental.sensors`, **20.69B rows**) | Air-quality sensor readings (temperature, station pressure, humidity, PM2.5) from 24h primary-index regional queries; they *nudge* demand and weather around each scenario's documented values. Queries cover across Germany, France, Poland, and Alps/Nordic for 4 real European weather episodes (`2022-12-12` Dunkelflaute, `2022-02-18` Storm Zeynep, `2022-07-19` Summer Heatwave, `2023-02-01` Balanced Baseline), displaying live ClickHouse Engine ms and rows read + collapsible SQL Console. |
| **Tavily** | `POST https://api.tavily.com/search` | HTML-scrubbed 2–3 bullet real-world context per scenario (one fixed query each, cached). The Dunkelflaute briefing is hand-curated from SMARD (Bundesnetzagentur) and KIT sources because search results mixed in the December 2024 episode. |

---

## Simplified Merit-Order Dispatch (`simulation.py`)

Butterfly runs a deterministic, **simplified merit-order dispatch** for Germany in `< 1 ms`. The parameters are **illustrative**: round numbers inspired by ENTSO-E, Fraunhofer ISE Energy-Charts and IPCC lifecycle emission figures. They are not calibrated to market data.

1. A 10 GW must-run lignite floor always runs.
2. Every other unit is sorted by marginal cost and dispatched cheapest-first until German demand is met: renewables, nuclear, hydro, coal blocks, gas (CCGT block, then OCGT peakers), and import offers from 9 neighbours. Gas and coal costs come from each scenario; in all four 2022–23 scenarios coal is cheaper to run (as it was during the gas crisis), so gas usually sets the price. Swap the costs and the order flips automatically.
3. **Price = marginal cost of the last unit needed.** When Germany has surplus, it exports up to the border limits and the price couples to the neighbours' bid. When load can't be met, scarcity pricing applies.
4. Grid frequency reacts to running output that is actually lost and to unmet demand, not to idle capacity being switched off.

| Source | Marginal Cost | Carbon Intensity | Behavior |
|---|---|---|---|
| **Solar PV** | €4/MWh | 45 gCO₂/kWh | Scenario value × humidity cloud proxy |
| **Wind** | €5/MWh | 12 gCO₂/kWh | Scenario value nudged by station-pressure anomaly vs the sensor network's own ~990 hPa mean, PM2.5 stagnation penalty |
| **Nuclear (DE)** | €28/MWh | 12 gCO₂/kWh | 4 GW fleet |
| **Hydro & pumped** | €34/MWh | 24 gCO₂/kWh | 3.2–3.8 GW |
| **Gas CCGT / OCGT** | scenario gas cost / ×1.35 | 460 gCO₂/kWh | 25 GW (60% CCGT, 40% peakers) |
| **Coal / lignite** | scenario coal cost / ×1.15 | 960 gCO₂/kWh | 10 GW must-run + 19 GW flexible |
| **Imports** | priced off the scenario's gas/coal cost per neighbour | 24–750 gCO₂/kWh | FR 3.5, NO 1.4, PL 2.0, NL 3.0, BE 1.0, DK 2.5, CZ 1.5, AT 3.0, CH 1.5 GW (~19 GW). NL/BE/DK/CZ/AT/CH are shown as "Other neighbours" outside the map |

**Weather inputs.** Heating demand uses the daily mean sensor temperature. Cooling demand and French nuclear river-cooling derating use the sensors' 90th-percentile temperature as a daily-high proxy: 35.3 °C in Germany on 2022-07-19, when the daily mean was only 13.3 °C. If that proxy is missing, the model blends the daily mean with the scenario's documented high.

**Invariants (tested).** Demand = domestic supply + net imports + unserved load in every scenario and shock. Removing supply never lowers the price.

### Credit protection

Public routes can't spend Espresso/Tavily credits freely:
- The chart prompt is rebuilt server-side from scenario + controls, rounded to whole GW so repeat states hit the cache.
- Tavily queries are fixed per scenario.
- Cache misses that would call a paid API are rate-limited per IP (`guard.py`; tune with the `RL_*` env vars).
- `force_refresh` only works with an `X-Admin-Token` header that matches the `ADMIN_TOKEN` env var.

---

## Setup, Prewarm & Run

```bash
# 1. Configure API keys (copy .env.example to .env)
cp .env.example .env
# Add ESPRESSO_API_KEY and TAVILY_API_KEY (ClickHouse Playground needs no key)

# 2. Run offline verification tests (zero network calls)
python3 test_local.py

# 3. Prewarm ClickHouse weather scenarios, 6 Espresso SVGs (+3D photos), demo mix charts & Tavily context
#    (Optional — prewarmed assets are included in this repo!)
python3 prewarm.py

# 4. Start the server (default port 8003)
python3 server.py
# Open http://127.0.0.1:8003
```

---

## HTTP API Endpoints

| Method & Route | Description |
| :--- | :--- |
| `GET /` | Serves the European Grid Control Room UI |
| `GET /api/health` | Server status, cached ClickHouse scenarios, and Espresso SVG/PNG counts |
| `GET /api/scenarios` | Lists the 4 real ClickHouse historical European weather scenarios |
| `GET /api/scenario/<id>` | Returns ClickHouse `environmental.sensors` regional weather, SQL + engine ms, and baseline dispatch |
| `POST /api/simulate` | Runs `<1 ms` European merit-order dispatch for any plant outage / slider override |
| `GET /api/assets/bundle` | Returns sanitized semantic Espresso Europe map + 5 `photo: true` power plants |
| `POST /api/espresso/chart` | `{scenario_id, controls}` → Espresso stacked-bar Energy Mix SVG (cached; live call rate-limited, vector fallback otherwise) |
| `POST /api/tavily/context` | `{scenario_id}` → context bullets + source links for the active scenario |
| `POST /api/clickhouse/refresh` | Re-runs the scenario's ClickHouse query live (rate-limited, 429 when exceeded) |

---

## Project Structure

```text
butterfly/
├── server.py              # Stdlib ThreadingHTTPServer (port 8003) & REST API
├── simulation.py          # Simplified, illustrative merit-order dispatch & interconnector flows
├── svg_compiler.py        # Semantic Espresso SVG compiler, XSS sanitizer, ID namespacer, fallbacks
├── clickhouse_client.py   # 20.69B-row environmental.sensors client & disk cache
├── espresso_client.py     # F13 Espresso vector + photo:true + live mix chart client
├── tavily_client.py       # HTML-scrubbed live European grid context client
├── guard.py               # Per-IP rate limiter + ADMIN_TOKEN check for paid routes
├── prewarm.py             # Paced prewarm script for live hackathon demos
├── test_local.py          # Comprehensive offline unittest suite
└── static/
    ├── index.html         # European Grid Control Room UI (+ Open Graph / Twitter card tags)
    ├── og.png             # 1200x630 social preview (Storm Zeynep, wind −50%)
    ├── styles.css         # Control room styling & semantic SVG physics animations
    └── app.js             # Map flow overlay projection, live telemetry & Espresso X-Ray
```

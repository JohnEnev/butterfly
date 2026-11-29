# Butterfly — European Power Grid What-If Machine

> **An interactive what-if machine for Europe's power grid.** Click a power plant to shut it down — or cut German Wind by 50% — and watch **F13 Espresso** vector SVGs physically react as cross-border power-flow arcs surge across the **Espresso Map of Europe**, while live **€/MWh wholesale clearing prices**, **gCO₂/kWh carbon intensity**, and **50.00 Hz grid frequency** update in < 1 ms.

---

## The 10-Second Demo Moment

1. Launch on the **Winter Dunkelflaute (`2022-12-12`)** scenario grounded in **ClickHouse's 20.69B-row `environmental.sensors`** dataset.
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
| **ClickHouse** | `https://sql-clickhouse.clickhouse.com` (`environmental.sensors`, **20.69B rows**) | Primary-index 24h regional queries across Germany, France, Poland, and Alps/Nordic for 4 real European weather episodes (`2022-12-12` Dunkelflaute, `2022-02-18` Storm Zeynep, `2022-07-19` Summer Heatwave, `2023-02-01` Balanced Baseline), displaying live ClickHouse Engine ms and rows read + collapsible SQL Console. |
| **Tavily** | `POST https://api.tavily.com/search` | Live HTML-scrubbed 2–3 bullet real-world context on European grid resilience, *Dunkelflaute* wholesale spikes, Storm Zeynep wind records, and cross-border interconnectors. |

---

## Merit-Order Grid Physics (`simulation.py`)

Butterfly runs a deterministic, ENTSO-E / Fraunhofer ISE / IPCC-calibrated merit-order dispatch engine in `< 1 ms`:

| Source | Marginal Cost | Carbon Intensity | Behavior |
|---|---|---|---|
| **Solar PV** | €4/MWh | 45 gCO₂/kWh | Weather-driven seasonal curve + humidity cloud proxy |
| **Wind (Offshore/Onshore)** | €5/MWh | 12 gCO₂/kWh | Atmospheric pressure gradient (`hPa`) + PM2.5 stagnation penalty |
| **Nuclear (FR/DE Interconnect)** | €28/MWh | 12 gCO₂/kWh | Thermally derates during French >26°C river heatwaves |
| **Hydro (Norway/Alps)** | €35/MWh | 24 gCO₂/kWh | Flexible NordLink & Alpine pumped storage |
| **Natural Gas Peakers** | €95–135/MWh | 490 gCO₂/kWh | Ramps marginal cost with utilization |
| **Coal / Lignite Backup** | €145/MWh | 980 gCO₂/kWh | Auto-dispatched strategic reserve when deficit persists |

---

## Setup, Prewarm & Run

```bash
# 1. Configure API keys (copy .env.example to .env)
cp .env.example .env
# Add ESPRESSO_API_KEY and TAVILY_API_KEY (ClickHouse Playground needs no key)

# 2. Run offline verification tests (zero network calls)
python3 test_local.py

# 3. Prewarm ClickHouse weather scenarios, 6 Espresso SVGs (+3D photos), sample mix chart & Tavily context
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
| `POST /api/espresso/chart` | Calls F13 Espresso live to draw a stacked-bar Energy Mix SVG for the current simulated GW state |
| `POST /api/tavily/context` | Fetches HTML-scrubbed Tavily context bullets + source links for the active scenario |

---

## Project Structure

```text
butterfly/
├── server.py              # Stdlib ThreadingHTTPServer (port 8003) & REST API
├── simulation.py          # Deterministic European merit-order dispatch & interconnector flows
├── svg_compiler.py        # Semantic Espresso SVG compiler, XSS sanitizer, ID namespacer, fallbacks
├── clickhouse_client.py   # 20.69B-row environmental.sensors client & disk cache
├── espresso_client.py     # F13 Espresso vector + photo:true + live mix chart client
├── tavily_client.py       # HTML-scrubbed live European grid context client
├── prewarm.py             # Paced prewarm script for live hackathon demos
├── test_local.py          # Comprehensive offline unittest suite
└── static/
    ├── index.html         # European Grid Control Room UI
    ├── styles.css         # Control room styling & semantic SVG physics animations
    └── app.js             # Map flow overlay projection, live telemetry & Espresso X-Ray
```

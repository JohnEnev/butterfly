/* Butterfly — European Power Grid What-If Machine Frontend
 * Clean ES Module JS — Zero build tools required.
 */

const SVG_NS = "http://www.w3.org/2000/svg";

const PLANT_ORDER = ["wind", "solar", "nuclear", "hydro", "gas"];
const MIX_ORDER = [
  { id: "wind", label: "Wind", color: "#38bdf8" },
  { id: "solar", label: "Solar", color: "#f59e0b" },
  { id: "nuclear", label: "Nuclear", color: "#a78bfa" },
  { id: "hydro", label: "Hydro", color: "#2dd4bf" },
  { id: "gas", label: "Gas", color: "#fb923c" },
  { id: "coal", label: "Coal", color: "#ef4444" },
];

// Proportional fallback coordinates within the Europe SVG viewBox
// used only if a specific country <text> label is not present in the mounted SVG
const FALLBACK_COUNTRY_RATIOS = {
  Norway: { x: 0.47, y: 0.25 },
  Germany: { x: 0.48, y: 0.51 },
  Poland: { x: 0.62, y: 0.50 },
  France: { x: 0.35, y: 0.62 },
  Spain: { x: 0.23, y: 0.81 },
  Italy: { x: 0.53, y: 0.75 },
};

const SEVERITY_COLORS = {
  clean: "#10b981",
  amber: "#f59e0b",
  crimson: "#ef4444",
};

const state = {
  scenarios: [],
  presets: [],
  activeScenarioId: "dunkelflaute",
  weather: null,
  simulation: null,
  controls: {
    wind: { scale: 100, online: true },
    solar: { scale: 100, online: true },
    nuclear: { scale: 100, online: true },
    hydro: { scale: 100, online: true },
    gas: { scale: 100, online: true },
  },
  assets: null,
  selectedCountry: "Germany",
  mapCoords: {},
  mapViewBox: { x: 0, y: 0, w: 920, h: 680 },
  simReqSeq: 0,
};

function $(id) {
  return document.getElementById(id);
}

function fmtRows(n) {
  const num = Number(n || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M rows`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K rows`;
  return `${num} rows`;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

// ---------------------------------------------------------------------------
// Initialization
// ---------------------------------------------------------------------------

async function init() {
  bindStaticEvents();
  try {
    const [meta, bundle] = await Promise.all([
      fetchJson("/api/scenarios"),
      fetchJson("/api/assets/bundle"),
    ]);
    state.scenarios = meta.scenarios || [];
    state.presets = meta.presets || [];
    state.assets = bundle;

    renderScenarioPills();
    renderShockPresets();
    mountEuropeMap(bundle.europe_map);
    renderPlantCards(bundle.plants, bundle.status);

    await loadScenario(state.activeScenarioId);
  } catch (err) {
    $("impact-headline").textContent = `Initialization error: ${err.message}`;
  }
}

function bindStaticEvents() {
  const toggleSql = () => {
    const drawer = $("sql-drawer");
    const isHidden = drawer.classList.toggle("hidden");
    $("toggle-sql-btn").setAttribute("aria-expanded", String(!isHidden));
  };

  $("toggle-sql-btn").addEventListener("click", toggleSql);
  $("clickhouse-telemetry-pill").addEventListener("click", toggleSql);
  $("close-sql-btn").addEventListener("click", () => {
    $("sql-drawer").classList.add("hidden");
    $("toggle-sql-btn").setAttribute("aria-expanded", "false");
  });

  $("rerun-clickhouse-btn").addEventListener("click", async () => {
    const btn = $("rerun-clickhouse-btn");
    btn.disabled = true;
    btn.textContent = "Querying ClickHouse…";
    try {
      const data = await fetchJson("/api/clickhouse/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenario_id: state.activeScenarioId }),
      });
      state.weather = data.weather;
      renderClickHouseTelemetry(data.weather);
      renderWeatherCards(data.weather);
      await runSimulation();
    } catch (err) {
      $("sql-stats-text").textContent = `Live query error: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = "Re-run Live on ClickHouse";
    }
  });

  const xraySlider = $("xray-slider");
  xraySlider.addEventListener("input", () => {
    const pct = Number(xraySlider.value);
    document.documentElement.style.setProperty("--xray-opacity", (pct / 100).toFixed(2));
    $("xray-pct-label").textContent = `${pct}%`;
  });

  $("generate-espresso-chart-btn").addEventListener("click", generateLiveEspressoChart);
  $("refresh-tavily-btn").addEventListener("click", () => loadTavilyContext(true));
}

// ---------------------------------------------------------------------------
// Scenario Loading & Simulation Loop
// ---------------------------------------------------------------------------

function renderScenarioPills() {
  const container = $("scenario-pills");
  container.innerHTML = "";
  for (const sc of state.scenarios) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `scenario-pill${sc.id === state.activeScenarioId ? " active" : ""}`;
    btn.dataset.scenarioId = sc.id;
    btn.innerHTML = `
      <span class="scenario-pill-title">${sc.short_name}</span>
      <span class="scenario-pill-date">${sc.date}</span>
    `;
    btn.addEventListener("click", () => loadScenario(sc.id));
    container.appendChild(btn);
  }
}

function renderShockPresets() {
  const container = $("shock-buttons");
  container.innerHTML = "";
  for (const preset of state.presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `shock-btn${preset.id === "reset" ? " is-reset" : ""}`;
    btn.textContent = preset.label;
    btn.title = preset.description;
    btn.addEventListener("click", () => {
      for (const pid of PLANT_ORDER) {
        const cfg = preset.controls[pid] || { scale: 100, online: true };
        state.controls[pid] = { scale: cfg.scale, online: cfg.online };
      }
      syncPlantControlInputs();
      runSimulation();
    });
    container.appendChild(btn);
  }
}

async function loadScenario(scenarioId) {
  state.activeScenarioId = scenarioId;
  for (const el of $("scenario-pills").querySelectorAll(".scenario-pill")) {
    el.classList.toggle("active", el.dataset.scenarioId === scenarioId);
  }

  // Reset controls to clean scenario baseline on episode switch
  for (const pid of PLANT_ORDER) {
    state.controls[pid] = { scale: 100, online: true };
  }
  syncPlantControlInputs();

  const data = await fetchJson(`/api/scenario/${encodeURIComponent(scenarioId)}`);
  state.weather = data.weather;
  state.simulation = data.simulation;

  renderClickHouseTelemetry(data.weather);
  renderWeatherCards(data.weather);
  applySimulation(data.simulation);
  loadTavilyContext(false);
}

async function runSimulation() {
  const seq = ++state.simReqSeq;
  try {
    const sim = await fetchJson("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario_id: state.activeScenarioId,
        controls: state.controls,
        weather_regions: state.weather ? state.weather.regions : null,
      }),
    });
    if (seq !== state.simReqSeq) return;
    state.simulation = sim;
    applySimulation(sim);
  } catch (err) {
    console.error("Simulation error:", err);
  }
}

// ---------------------------------------------------------------------------
// ClickHouse Telemetry & Weather Grounding
// ---------------------------------------------------------------------------

function renderClickHouseTelemetry(weather) {
  const engineMs = Number(weather.server_ms || 0);
  const engineText =
    engineMs > 0
      ? `ClickHouse Engine: ${engineMs.toFixed(1)} ms`
      : "ClickHouse Engine: Ready";
  $("ch-engine-label").textContent = engineText;
  $("ch-rows-label").textContent = `${fmtRows(weather.rows_read)} (20.69B table)`;

  const cacheChip = $("ch-cache-chip");
  if (weather.source === "cache" && weather.cache_ms != null) {
    cacheChip.textContent = `Cache ${Number(weather.cache_ms).toFixed(1)} ms`;
    cacheChip.classList.remove("hidden");
  } else if (weather.source === "clickhouse") {
    cacheChip.textContent = "Live";
    cacheChip.classList.remove("hidden");
  } else {
    cacheChip.classList.add("hidden");
  }

  $("sql-code-block").textContent = weather.sql || "";
  const statsParts = [
    `Engine: ${engineMs > 0 ? `${engineMs.toFixed(1)} ms` : "snapshot"}`,
    `Rows scanned: ${Number(weather.rows_read || 0).toLocaleString()}`,
    `Source: ${weather.source}`,
  ];
  if (weather.cache_ms != null) {
    statsParts.push(`Cache read: ${Number(weather.cache_ms).toFixed(2)} ms`);
  }
  $("sql-stats-text").textContent = statsParts.join(" · ");
}

function renderWeatherCards(weather) {
  const grid = $("weather-grid");
  grid.innerHTML = "";
  const regions = weather.regions || {};
  const scMeta = state.scenarios.find((s) => s.id === state.activeScenarioId);
  if (scMeta) {
    $("weather-episode-sub").textContent = `${scMeta.name} (${scMeta.date}) — ClickHouse environmental.sensors`;
  }

  const displayOrder = [
    { key: "Germany", label: "Germany" },
    { key: "France", label: "France" },
    { key: "Poland", label: "Poland" },
    { key: "Alps_Nordic", label: "Alps / Nordic Proxy" },
  ];

  for (const item of displayOrder) {
    const r = regions[item.key];
    if (!r) continue;
    const card = document.createElement("div");
    card.className = "weather-card";
    card.innerHTML = `
      <div class="weather-card-head">
        <span class="weather-region">${item.label}</span>
        <span class="weather-temp">${Number(r.avg_temp_c).toFixed(1)}°C</span>
      </div>
      <div class="weather-metrics">
        <span>${Number(r.avg_pressure_hpa).toFixed(1)} hPa</span>
        <span>RH ${Number(r.avg_humidity_pct).toFixed(0)}%</span>
        <span>PM2.5 ${Number(r.avg_pm25).toFixed(1)} µg/m³</span>
      </div>
      <div class="weather-sensors">${Number(r.sensors || 0).toLocaleString()} sensors · ${Number(r.readings || 0).toLocaleString()} readings</div>
    `;
    grid.appendChild(card);
  }
}

// ---------------------------------------------------------------------------
// Espresso Europe Map + Live SVG Power-Flow Overlay
// ---------------------------------------------------------------------------

function mountEuropeMap(mapAsset) {
  const stage = $("europe-map-stage");
  stage.innerHTML = mapAsset.svg;
  const svgEl = stage.querySelector("svg");
  if (!svgEl) return;

  svgEl.setAttribute("preserveAspectRatio", "xMidYMid meet");

  // Parse viewBox dimensions
  const vbAttr = svgEl.getAttribute("viewBox") || "0 0 920 680";
  const parts = vbAttr.trim().split(/[\s,]+/).map(Number);
  const vb = {
    x: Number.isFinite(parts[0]) ? parts[0] : 0,
    y: Number.isFinite(parts[1]) ? parts[1] : 0,
    w: Number.isFinite(parts[2]) && parts[2] > 0 ? parts[2] : 920,
    h: Number.isFinite(parts[3]) && parts[3] > 0 ? parts[3] : 680,
  };
  state.mapViewBox = vb;

  // Locate country coordinates from real Espresso <text> elements using getBBox()
  const detected = {};
  const countryNames = Object.keys(FALLBACK_COUNTRY_RATIOS);
  const textEls = svgEl.querySelectorAll("text");

  for (const tEl of textEls) {
    const raw = (tEl.textContent || "").trim().toLowerCase();
    if (!raw) continue;
    for (const cname of countryNames) {
      if (detected[cname]) continue;
      if (raw === cname.toLowerCase() || raw.includes(cname.toLowerCase())) {
        try {
          const box = tEl.getBBox();
          if (box && (box.width > 0 || box.height > 0)) {
            let cx = box.x + box.width / 2;
            let cy = box.y + box.height / 2;
            const elCtm = typeof tEl.getCTM === "function" ? tEl.getCTM() : null;
            const rootCtm = typeof svgEl.getCTM === "function" ? svgEl.getCTM() : null;
            if (elCtm && rootCtm && typeof svgEl.createSVGPoint === "function") {
              const pt = svgEl.createSVGPoint();
              pt.x = cx;
              pt.y = cy;
              const rel = pt.matrixTransform(rootCtm.inverse().multiply(elCtm));
              if (Number.isFinite(rel.x) && Number.isFinite(rel.y)) {
                cx = rel.x;
                cy = rel.y;
              }
            }
            detected[cname] = { x: cx, y: cy };
          }
        } catch {
          // Fallback handled below
        }
      }
    }
  }

  const coords = {};
  for (const cname of countryNames) {
    if (detected[cname]) {
      coords[cname] = detected[cname];
    } else {
      const r = FALLBACK_COUNTRY_RATIOS[cname];
      coords[cname] = {
        x: vb.x + vb.w * r.x,
        y: vb.y + vb.h * r.y,
      };
    }
  }
  state.mapCoords = coords;

  // Create dedicated overlay layer inside the Espresso SVG
  let overlay = svgEl.querySelector("#bf-flow-overlay");
  if (!overlay) {
    overlay = document.createElementNS(SVG_NS, "g");
    overlay.setAttribute("id", "bf-flow-overlay");
    svgEl.appendChild(overlay);
  }
}

function renderMapOverlay(sim) {
  const stage = $("europe-map-stage");
  const svgEl = stage.querySelector("svg");
  if (!svgEl) return;
  const overlay = svgEl.querySelector("#bf-flow-overlay");
  if (!overlay) return;

  overlay.innerHTML = "";
  const vb = state.mapViewBox;
  const scale = Math.max(0.55, Math.min(1.6, vb.w / 920));
  const coords = state.mapCoords;
  const flows = sim.simulated.flows || [];
  const countries = sim.simulated.countries || {};
  const sel = state.selectedCountry;

  // 1. Draw curved interconnector arcs with directional arrows & GW pills
  for (const fl of flows) {
    const p1 = coords[fl.from];
    const p2 = coords[fl.to];
    if (!p1 || !p2) continue;

    const color = SEVERITY_COLORS[fl.severity] || SEVERITY_COLORS.clean;
    const isConnected = !sel || fl.from === sel || fl.to === sel;

    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const dist = Math.hypot(dx, dy) || 1;
    // Perpendicular curve bend
    const bend = Math.min(48 * scale, dist * 0.22);
    const nx = -dy / dist;
    const ny = dx / dist;
    const cx = (p1.x + p2.x) / 2 + nx * bend;
    const cy = (p1.y + p2.y) / 2 + ny * bend;

    const dPath = `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    const strokeW = Math.max(2.6, Math.min(9.2, 2.2 + fl.gw * 0.95)) * scale;
    const speedSec = Math.max(0.45, Math.min(2.4, 2.1 - fl.gw * 0.22));

    const grp = document.createElementNS(SVG_NS, "g");
    if (!isConnected) grp.classList.add("bf-flow-dimmed");

    // Outer glow arc
    const glowPath = document.createElementNS(SVG_NS, "path");
    glowPath.setAttribute("d", dPath);
    glowPath.setAttribute("class", "bf-flow-arc-glow");
    glowPath.setAttribute("stroke", color);
    glowPath.setAttribute("stroke-width", (strokeW * 2.1).toFixed(1));
    grp.appendChild(glowPath);

    // Animated dashed power arc
    const arcPath = document.createElementNS(SVG_NS, "path");
    arcPath.setAttribute("d", dPath);
    arcPath.setAttribute("class", "bf-flow-arc");
    arcPath.setAttribute("stroke", color);
    arcPath.setAttribute("stroke-width", strokeW.toFixed(1));
    arcPath.style.setProperty("--flow-speed", `${speedSec.toFixed(2)}s`);
    grp.appendChild(arcPath);

    // Midpoint on quadratic curve (t = 0.5) + tangent angle for directional chevron
    const mx = 0.25 * p1.x + 0.5 * cx + 0.25 * p2.x;
    const my = 0.25 * p1.y + 0.5 * cy + 0.25 * p2.y;
    const tx = 0.5 * (p2.x - p1.x);
    const ty = 0.5 * (p2.y - p1.y);
    const angleDeg = (Math.atan2(ty, tx) * 180) / Math.PI;

    const arrow = document.createElementNS(SVG_NS, "polygon");
    const aSize = 7.5 * scale;
    arrow.setAttribute(
      "points",
      `${aSize},0 ${-aSize * 0.7},${-aSize * 0.65} ${-aSize * 0.35},0 ${-aSize * 0.7},${aSize * 0.65}`
    );
    arrow.setAttribute("fill", "#ffffff");
    arrow.setAttribute("stroke", color);
    arrow.setAttribute("stroke-width", (1.2 * scale).toFixed(1));
    arrow.setAttribute("transform", `translate(${mx.toFixed(1)}, ${my.toFixed(1)}) rotate(${angleDeg.toFixed(1)})`);
    grp.appendChild(arrow);

    // Floating GW label pill slightly offset from midpoint
    const lx = mx + nx * 16 * scale;
    const ly = my + ny * 16 * scale;
    const pillW = Math.max(72, fl.label.length * 6.5) * scale;
    const pillH = 20 * scale;

    const pillRect = document.createElementNS(SVG_NS, "rect");
    pillRect.setAttribute("x", (lx - pillW / 2).toFixed(1));
    pillRect.setAttribute("y", (ly - pillH / 2).toFixed(1));
    pillRect.setAttribute("width", pillW.toFixed(1));
    pillRect.setAttribute("height", pillH.toFixed(1));
    pillRect.setAttribute("rx", (pillH / 2).toFixed(1));
    pillRect.setAttribute("fill", "rgba(6, 11, 20, 0.88)");
    pillRect.setAttribute("stroke", color);
    pillRect.setAttribute("stroke-width", (1.3 * scale).toFixed(1));
    grp.appendChild(pillRect);

    const pillTxt = document.createElementNS(SVG_NS, "text");
    pillTxt.setAttribute("x", lx.toFixed(1));
    pillTxt.setAttribute("y", (ly + 4 * scale).toFixed(1));
    pillTxt.setAttribute("text-anchor", "middle");
    pillTxt.setAttribute("fill", "#f8fafc");
    pillTxt.setAttribute("font-family", "Inter, system-ui, sans-serif");
    pillTxt.setAttribute("font-size", (10.5 * scale).toFixed(1));
    pillTxt.setAttribute("font-weight", "700");
    pillTxt.textContent = fl.label;
    grp.appendChild(pillTxt);

    overlay.appendChild(grp);
  }

  // 2. Draw clickable Country Balance Nodes
  for (const [cname, cdata] of Object.entries(countries)) {
    const pt = coords[cname];
    if (!pt) continue;

    const nodeColor =
      cdata.status === "stressed"
        ? "#ef4444"
        : cdata.status === "exporter"
        ? "#10b981"
        : cdata.status === "importer"
        ? "#f59e0b"
        : "#38bdf8";

    const isSelected = sel === cname;
    const ng = document.createElementNS(SVG_NS, "g");
    ng.setAttribute("class", "bf-country-node");
    ng.setAttribute("role", "button");
    ng.setAttribute("tabindex", "0");
    ng.setAttribute("aria-label", `${cname}: net ${cdata.net_balance_gw} GW`);

    const ring = document.createElementNS(SVG_NS, "circle");
    ring.setAttribute("cx", pt.x.toFixed(1));
    ring.setAttribute("cy", pt.y.toFixed(1));
    ring.setAttribute("r", ((isSelected ? 16 : 11) * scale).toFixed(1));
    ring.setAttribute("fill", nodeColor);
    ring.setAttribute("fill-opacity", isSelected ? "0.32" : "0.2");
    ring.setAttribute("stroke", isSelected ? "#ffffff" : nodeColor);
    ring.setAttribute("stroke-width", ((isSelected ? 2.2 : 1.4) * scale).toFixed(1));
    ng.appendChild(ring);

    const core = document.createElementNS(SVG_NS, "circle");
    core.setAttribute("class", "bf-node-core");
    core.setAttribute("cx", pt.x.toFixed(1));
    core.setAttribute("cy", pt.y.toFixed(1));
    core.setAttribute("r", (5.5 * scale).toFixed(1));
    core.setAttribute("fill", nodeColor);
    core.setAttribute("stroke", "#060b14");
    core.setAttribute("stroke-width", (1.6 * scale).toFixed(1));
    ng.appendChild(core);

    const badgeTxt = `${cdata.net_balance_gw >= 0 ? "+" : ""}${cdata.net_balance_gw.toFixed(1)} GW`;
    const bw = 58 * scale;
    const bh = 16 * scale;
    const bx = pt.x - bw / 2;
    const by = pt.y + 13 * scale;

    const bRect = document.createElementNS(SVG_NS, "rect");
    bRect.setAttribute("x", bx.toFixed(1));
    bRect.setAttribute("y", by.toFixed(1));
    bRect.setAttribute("width", bw.toFixed(1));
    bRect.setAttribute("height", bh.toFixed(1));
    bRect.setAttribute("rx", (4 * scale).toFixed(1));
    bRect.setAttribute("fill", "rgba(6, 11, 20, 0.86)");
    bRect.setAttribute("stroke", nodeColor);
    bRect.setAttribute("stroke-width", (1 * scale).toFixed(1));
    ng.appendChild(bRect);

    const bLabel = document.createElementNS(SVG_NS, "text");
    bLabel.setAttribute("x", pt.x.toFixed(1));
    bLabel.setAttribute("y", (by + 11.5 * scale).toFixed(1));
    bLabel.setAttribute("text-anchor", "middle");
    bLabel.setAttribute("fill", "#f1f5f9");
    bLabel.setAttribute("font-family", "JetBrains Mono, monospace");
    bLabel.setAttribute("font-size", (9.5 * scale).toFixed(1));
    bLabel.setAttribute("font-weight", "700");
    bLabel.textContent = badgeTxt;
    ng.appendChild(bLabel);

    ng.addEventListener("click", () => {
      state.selectedCountry = state.selectedCountry === cname ? null : cname;
      renderMapOverlay(state.simulation);
      renderCountryInspector(state.simulation);
    });
    overlay.appendChild(ng);
  }
}

function renderCountryInspector(sim) {
  const cname = state.selectedCountry || "Germany";
  const cdata = (sim.simulated.countries || {})[cname];
  if (!cdata) return;

  $("insp-country-name").textContent = cname;
  $("insp-country-status").textContent = cdata.status;
  const sign = cdata.net_balance_gw >= 0 ? "+" : "";
  $("insp-country-balance").textContent =
    cdata.net_balance_gw >= 0
      ? `Net Export ${sign}${cdata.net_balance_gw.toFixed(1)} GW`
      : `Net Import ${Math.abs(cdata.net_balance_gw).toFixed(1)} GW`;
  $("insp-country-note").textContent = cdata.note;

  const flowsEl = $("insp-country-flows");
  flowsEl.innerHTML = "";
  const rel = (sim.simulated.flows || []).filter((f) => f.from === cname || f.to === cname);
  for (const fl of rel) {
    const chip = document.createElement("span");
    chip.className = `flow-chip sev-${fl.severity}`;
    chip.textContent = `${fl.label} (${fl.utilization_pct.toFixed(0)}% cap)`;
    flowsEl.appendChild(chip);
  }
}

// ---------------------------------------------------------------------------
// Interactive Espresso Power Plant Cards
// ---------------------------------------------------------------------------

function renderPlantCards(plantAssets, assetStatus) {
  const grid = $("plant-grid");
  grid.innerHTML = "";

  if (assetStatus) {
    const liveTag =
      assetStatus.core_cached > 0
        ? `Espresso ${assetStatus.core_cached}/${assetStatus.core_total} · ${assetStatus.plants_with_photo} 3D`
        : "Semantic Vector Fleet";
    $("espresso-asset-badge").textContent = liveTag;
  }

  for (const pid of PLANT_ORDER) {
    const asset = plantAssets[pid];
    const card = document.createElement("article");
    card.className = "plant-card";
    card.id = `plant-card-${pid}`;
    card.dataset.plantId = pid;

    const photoHtml = asset && asset.png_url
      ? `<img class="plant-photo-layer" src="${asset.png_url}" alt="${asset.title} 3D photo" loading="lazy" />`
      : "";

    card.innerHTML = `
      <div class="plant-card-head">
        <span class="plant-name" id="plant-name-${pid}">${asset ? asset.title : pid}</span>
        <button type="button" class="breaker-btn" id="plant-breaker-${pid}" title="Click to shut down or restore this plant">
          ONLINE
        </button>
      </div>
      <div class="plant-body-row">
        <div class="plant-visual-stage" id="plant-stage-${pid}" title="Click plant to Shut Down / Restore">
          <div class="plant-svg-layer">${asset ? asset.svg : ""}</div>
          ${photoHtml}
          <div class="plant-offline-scrim"><span class="offline-stamp">OFFLINE</span></div>
        </div>
        <div class="plant-controls">
          <div class="plant-gw-row">
            <span class="plant-gw-main" id="plant-gw-${pid}">0.0 / 0.0 GW</span>
            <span class="plant-meta-pill" id="plant-meta-${pid}">—</span>
          </div>
          <div class="plant-slider-row">
            <input
              type="range"
              class="plant-slider"
              id="plant-slider-${pid}"
              min="0"
              max="150"
              step="5"
              value="100"
              aria-label="${pid} availability percentage"
            />
            <span class="plant-scale-val" id="plant-scale-${pid}">100%</span>
          </div>
        </div>
      </div>
    `;

    grid.appendChild(card);

    const togglePlant = () => {
      state.controls[pid].online = !state.controls[pid].online;
      syncPlantControlInputs();
      runSimulation();
    };

    $(`plant-stage-${pid}`).addEventListener("click", togglePlant);
    $(`plant-breaker-${pid}`).addEventListener("click", togglePlant);

    const slider = $(`plant-slider-${pid}`);
    slider.addEventListener("input", () => {
      const val = Number(slider.value);
      state.controls[pid].scale = val;
      if (val > 0 && !state.controls[pid].online) {
        state.controls[pid].online = true;
      }
      $(`plant-scale-${pid}`).textContent = `${val}%`;
      runSimulation();
    });
  }
}

function syncPlantControlInputs() {
  for (const pid of PLANT_ORDER) {
    const ctrl = state.controls[pid];
    const slider = $(`plant-slider-${pid}`);
    const scaleEl = $(`plant-scale-${pid}`);
    if (slider) slider.value = String(ctrl.scale);
    if (scaleEl) scaleEl.textContent = ctrl.online ? `${ctrl.scale}%` : "OFF";
  }
}

// ---------------------------------------------------------------------------
// Apply Simulation Output to KPIs, Plant Vector Animations, Map & Mix Bars
// ---------------------------------------------------------------------------

function applySimulation(sim) {
  const cur = sim.simulated;
  const deltas = sim.deltas;

  // Headline banner
  const headEl = $("impact-headline");
  headEl.textContent = deltas.headline;
  headEl.classList.toggle("is-alert", cur.stress_level === "critical" || cur.stress_level === "strained");

  // 1. Price KPI
  $("kpi-price-val").textContent = cur.clearing_price_eur_mwh.toFixed(1);
  setDeltaPill("kpi-price-delta", deltas.price_eur_mwh, "€/MWh", true);
  $("kpi-price-foot").textContent = `Marginal unit: ${cur.marginal_unit.toUpperCase()} · Base €${sim.baseline.clearing_price_eur_mwh.toFixed(1)}`;
  $("kpi-price-card").classList.toggle("is-warn", cur.clearing_price_eur_mwh >= 135 && cur.clearing_price_eur_mwh < 200);
  $("kpi-price-card").classList.toggle("is-crit", cur.clearing_price_eur_mwh >= 200);

  // 2. Carbon KPI
  $("kpi-carbon-val").textContent = Math.round(cur.carbon_intensity_g_kwh).toString();
  setDeltaPill("kpi-carbon-delta", deltas.carbon_g_kwh, "g", true);
  $("kpi-carbon-foot").textContent = `${Number(cur.co2_tonnes_per_hour).toLocaleString()} tCO₂/h · Base ${Math.round(sim.baseline.carbon_intensity_g_kwh)} g`;

  // 3. Reserve Margin KPI
  $("kpi-reserve-val").textContent =
    cur.unserved_load_gw > 0
      ? `-${cur.unserved_load_gw.toFixed(1)}`
      : `+${Math.max(0, cur.reserve_margin_gw).toFixed(1)}`;
  setDeltaPill("kpi-reserve-delta", deltas.reserve_gw, "GW", false);
  $("kpi-reserve-foot").textContent =
    cur.unserved_load_gw > 0
      ? `UNSERVED LOAD ${cur.unserved_load_gw.toFixed(1)} GW · Demand ${cur.demand_gw.toFixed(1)} GW`
      : `Demand ${cur.demand_gw.toFixed(1)} GW · DE Net ${cur.de_net_import_gw >= 0 ? "Import" : "Export"} ${Math.abs(cur.de_net_import_gw).toFixed(1)} GW`;
  $("kpi-reserve-card").classList.toggle("is-crit", cur.unserved_load_gw > 0);
  $("kpi-reserve-card").classList.toggle("is-warn", cur.unserved_load_gw === 0 && cur.reserve_margin_pct < 8);

  // 4. Grid Frequency KPI
  $("kpi-freq-val").textContent = cur.frequency_hz.toFixed(2);
  const stressEl = $("kpi-stress-badge");
  stressEl.textContent = cur.stress_label;
  stressEl.className = `stress-badge stress-${cur.stress_level}`;
  $("kpi-freq-card").classList.toggle("is-crit", cur.stress_level === "critical");
  $("kpi-freq-card").classList.toggle("is-warn", cur.stress_level === "strained");

  // Map 49.55 Hz .. 50.08 Hz onto 5% .. 95% needle position
  const freqPct = Math.max(4, Math.min(96, ((cur.frequency_hz - 49.55) / (50.08 - 49.55)) * 100));
  $("freq-needle").style.left = `${freqPct.toFixed(1)}%`;

  // 5. Update Power Plant Cards + Physical SVG Vector Speeds / Glows
  for (const pid of PLANT_ORDER) {
    const p = cur.plants[pid];
    const card = $(`plant-card-${pid}`);
    if (!p || !card) continue;

    const isOffline = !p.online;
    const isIdle = p.dispatched_gw <= 0.05;
    const isHeavyStress = !isOffline && pid === "gas" && p.utilization_pct >= 72;

    card.classList.toggle("is-offline", isOffline);
    card.classList.toggle("is-idle", isIdle);
    card.classList.toggle("is-marginal", p.is_marginal);
    card.classList.toggle("is-heavy-stress", isHeavyStress);

    const breaker = $(`plant-breaker-${pid}`);
    breaker.textContent = isOffline ? "OFFLINE" : "ONLINE";
    breaker.classList.toggle("is-offline", isOffline);

    $(`plant-gw-${pid}`).textContent = `${p.dispatched_gw.toFixed(1)} / ${p.available_gw.toFixed(1)} GW`;
    $(`plant-meta-${pid}`).textContent = `€${Math.round(p.marginal_cost_eur)} · ${Math.round(p.emissions_g_kwh)}g`;
    $(`plant-scale-${pid}`).textContent = isOffline ? "OFF" : `${p.scale}%`;

    // Drive physical SVG animation rates proportional to live GW!
    if (pid === "wind") {
      // Faster rotor spin at high wind output (1.1s at 45 GW, 6.5s at 5 GW)
      const spinSec = p.dispatched_gw > 0.1 ? Math.max(1.0, Math.min(6.8, 7.2 - p.dispatched_gw * 0.14)) : 12;
      card.style.setProperty("--rotor-duration", `${spinSec.toFixed(2)}s`);
    } else if (pid === "nuclear" || pid === "gas") {
      const steamSec = p.utilization_pct > 5 ? Math.max(1.4, 4.4 - (p.utilization_pct / 100) * 2.6) : 5.0;
      card.style.setProperty("--steam-duration", `${steamSec.toFixed(2)}s`);
      card.style.setProperty("--energy-duration", `${Math.max(1.1, steamSec * 0.8).toFixed(2)}s`);
    } else if (pid === "solar") {
      const glowSec = p.dispatched_gw > 0.5 ? Math.max(1.6, 4.0 - p.dispatched_gw * 0.07) : 5.0;
      card.style.setProperty("--energy-duration", `${glowSec.toFixed(2)}s`);
    }
  }

  // 6. Auto-Dispatched Coal Strategic Reserve Bar
  const coal = cur.plants.coal;
  const coalBox = $("coal-reserve-box");
  $("coal-gw-val").textContent = `${coal.dispatched_gw.toFixed(1)} / ${coal.available_gw.toFixed(1)} GW`;
  $("coal-meter-fill").style.width = `${Math.min(100, coal.utilization_pct).toFixed(1)}%`;
  coalBox.classList.toggle("is-active", coal.dispatched_gw > 0.2 && coal.dispatched_gw < 6.0);
  coalBox.classList.toggle("is-heavy", coal.dispatched_gw >= 6.0);

  // 7. Update Europe Map Flow Overlay + Country Inspector + Instant Mix Bars
  renderMapOverlay(sim);
  renderCountryInspector(sim);
  renderInstantMixBars(sim);
}

function setDeltaPill(elId, delta, unit, higherIsBad) {
  const el = $(elId);
  const rounded = Math.round(delta * 10) / 10;
  if (Math.abs(rounded) < 0.05) {
    el.textContent = "Baseline";
    el.className = "kpi-delta";
    return;
  }
  const sign = rounded > 0 ? "+" : "";
  el.textContent = `${sign}${rounded} ${unit}`;
  const isBad = higherIsBad ? rounded > 0 : rounded < 0;
  el.className = `kpi-delta ${isBad ? "delta-bad" : "delta-good"}`;
}

function renderInstantMixBars(sim) {
  const container = $("live-mix-bars");
  const baseGw = sim.mix_summary.baseline_gw;
  const simGw = sim.mix_summary.simulated_gw;
  const demand = Math.max(1, sim.simulated.demand_gw);

  const buildRow = (title, gwMap, totalGw) => {
    const segs = MIX_ORDER.map((m) => {
      const v = Number(gwMap[m.id] || 0);
      const pct = (v / demand) * 100;
      if (pct < 0.5) return "";
      const txt = pct >= 9.5 ? `${m.label} ${v.toFixed(0)}` : "";
      return `<div class="mix-seg" style="width:${pct.toFixed(1)}%;background:${m.color}" title="${m.label}: ${v.toFixed(1)} GW">${txt}</div>`;
    }).join("");
    return `
      <div class="mix-row">
        <div class="mix-row-head">
          <strong>${title}</strong>
          <span>${totalGw.toFixed(1)} / ${demand.toFixed(1)} GW</span>
        </div>
        <div class="mix-stack-track">${segs}</div>
      </div>
    `;
  };

  const legend = MIX_ORDER.map(
    (m) =>
      `<span class="mix-leg-chip"><i class="mix-leg-swatch" style="background:${m.color}"></i>${m.label} ${Number(simGw[m.id] || 0).toFixed(1)} GW</span>`
  ).join("");

  container.innerHTML =
    buildRow("Scenario Baseline", baseGw, sim.baseline.total_supply_gw) +
    buildRow("Your Simulated What-If", simGw, sim.simulated.total_supply_gw) +
    `<div class="mix-legend-row">${legend}</div>`;
}

// ---------------------------------------------------------------------------
// Live On-Demand F13 Espresso Mix Chart (`POST /api/espresso/chart`)
// ---------------------------------------------------------------------------

async function generateLiveEspressoChart() {
  if (!state.simulation) return;
  const btn = $("generate-espresso-chart-btn");
  const statusEl = $("espresso-chart-status");
  const latencyEl = $("espresso-chart-latency");
  const canvasEl = $("espresso-chart-canvas");
  const promptBox = $("espresso-chart-prompt-box");

  btn.disabled = true;
  btn.textContent = "Generating Espresso SVG…";
  statusEl.textContent = "Calling F13 Espresso with your exact Baseline vs Simulated GW mix…";

  try {
    const res = await fetchJson("/api/espresso/chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario_id: state.activeScenarioId,
        baseline_gw: state.simulation.mix_summary.baseline_gw,
        simulated_gw: state.simulation.mix_summary.simulated_gw,
      }),
    });
    canvasEl.innerHTML = res.svg;
    const modeLabel = res.is_fallback
      ? "Offline Vector Fallback"
      : res.source === "espresso-cache"
      ? "F13 Espresso Vector (Cached)"
      : "F13 Espresso Vector (Live)";
    statusEl.textContent = `${modeLabel} · ${res.path_count} vector paths`;

    if (res.latency_ms > 0) {
      latencyEl.textContent = `${(res.latency_ms / 1000).toFixed(2)}s`;
      latencyEl.classList.remove("hidden");
    } else {
      latencyEl.classList.add("hidden");
    }

    $("espresso-chart-prompt-text").textContent = res.prompt || "";
    promptBox.classList.remove("hidden");
  } catch (err) {
    statusEl.textContent = `Chart generation failed: ${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate Live Espresso Mix Chart";
  }
}

// ---------------------------------------------------------------------------
// Tavily Live Grid Context (`POST /api/tavily/context`)
// ---------------------------------------------------------------------------

async function loadTavilyContext(forceRefresh = false) {
  const bulletsEl = $("tavily-bullets");
  const linksEl = $("tavily-links");
  const metaEl = $("tavily-meta");

  const offlineNames = PLANT_ORDER.filter((pid) => !state.controls[pid].online);
  const shockNote = offlineNames.length > 0 ? `${offlineNames.join(" ")} outage` : "";

  metaEl.textContent = "Fetching…";
  try {
    const res = await fetchJson("/api/tavily/context", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario_id: state.activeScenarioId,
        shock_note: shockNote,
        force_refresh: forceRefresh,
      }),
    });

    bulletsEl.innerHTML = "";
    for (const b of res.bullets || []) {
      const li = document.createElement("li");
      li.textContent = b;
      bulletsEl.appendChild(li);
    }

    linksEl.innerHTML = "";
    for (const src of res.sources || []) {
      if (!src.url) continue;
      const a = document.createElement("a");
      a.className = "tavily-link";
      a.href = src.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = src.title || src.url;
      linksEl.appendChild(a);
    }

    metaEl.textContent =
      res.elapsed_ms > 0
        ? `${res.source} · ${Math.round(res.elapsed_ms)} ms`
        : res.source;
  } catch (err) {
    metaEl.textContent = "offline";
    bulletsEl.innerHTML = `<li>Unable to load context: ${err.message}</li>`;
  }
}

init();

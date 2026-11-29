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

// Proportional fallback coordinates if a country <text> label is absent
const FALLBACK_COUNTRY_RATIOS = {
  Norway: { x: 0.47, y: 0.25 },
  Germany: { x: 0.48, y: 0.51 },
  Poland: { x: 0.62, y: 0.50 },
  France: { x: 0.35, y: 0.62 },
  Spain: { x: 0.23, y: 0.81 },
  Italy: { x: 0.53, y: 0.75 },
};

// Per-country balance badge offsets (multipliers of `unit`) to guarantee zero overlap
const COUNTRY_BADGE_OFFSETS = {
  Norway: { dx: 0.0, dy: -0.055 },
  Germany: { dx: -0.005, dy: -0.048 },
  Poland: { dx: 0.062, dy: -0.015 },
  France: { dx: -0.068, dy: -0.018 },
  Spain: { dx: -0.058, dy: 0.042 },
  Italy: { dx: 0.065, dy: 0.038 },
};

// Per-arc curve direction & label nudge (multipliers of `unit`) so flow pills never collide
const ARC_STYLE_HINTS = {
  de_fr: { bendSign: -1, labelOffset: 0.032 },
  de_no: { bendSign: -1, labelOffset: 0.036 },
  de_pl: { bendSign: -1, labelOffset: 0.034 },
  fr_es: { bendSign: 1, labelOffset: 0.036 },
  fr_it: { bendSign: 1, labelOffset: 0.038 },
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
  prevScale: {
    wind: 100,
    solar: 100,
    nuclear: 100,
    hydro: 100,
    gas: 100,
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

function fmtMsInt(ms) {
  return Math.round(Number(ms || 0)).toLocaleString();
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
    document.body.classList.toggle("is-xray-blending", pct > 2);
  });

  $("generate-espresso-chart-btn").addEventListener("click", generateLiveEspressoChart);
  $("refresh-tavily-btn").addEventListener("click", () => loadTavilyContext(true));
}

// ---------------------------------------------------------------------------
// Scenario Switcher & Stackable Shock Presets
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

function isPresetActive(preset) {
  if (preset.id === "reset" || !preset.toggle_plant) return false;
  const pid = preset.toggle_plant;
  const cur = state.controls[pid];
  const tgt = preset.target;
  if (!cur || !tgt) return false;
  if (tgt.online === false) return !cur.online;
  return cur.online && cur.scale === tgt.scale;
}

function syncShockPresetHighlights() {
  for (const btn of $("shock-buttons").querySelectorAll(".shock-btn")) {
    const pid = btn.dataset.presetId;
    const preset = state.presets.find((p) => p.id === pid);
    if (!preset) continue;
    btn.classList.toggle("is-active", isPresetActive(preset));
  }
}

function renderShockPresets() {
  const container = $("shock-buttons");
  container.innerHTML = "";
  for (const preset of state.presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.presetId = preset.id;
    btn.className = `shock-btn${preset.id === "reset" ? " is-reset" : ""}`;
    btn.textContent = preset.label;
    btn.title = preset.description;
    btn.addEventListener("click", () => {
      if (preset.id === "reset") {
        for (const pid of PLANT_ORDER) {
          state.controls[pid] = { scale: 100, online: true };
          state.prevScale[pid] = 100;
        }
      } else if (preset.toggle_plant && preset.target) {
        // Stackable toggle: clicking an active shock turns it back to 100% online;
        // clicking an inactive shock stacks it on top of any other active shocks!
        const pid = preset.toggle_plant;
        if (isPresetActive(preset)) {
          state.controls[pid] = { scale: 100, online: true };
          state.prevScale[pid] = 100;
        } else {
          if (preset.target.online === false) {
            if (state.controls[pid].online && state.controls[pid].scale > 0) {
              state.prevScale[pid] = state.controls[pid].scale;
            }
            state.controls[pid] = { scale: 0, online: false };
          } else {
            state.controls[pid] = { scale: preset.target.scale, online: true };
            state.prevScale[pid] = preset.target.scale;
          }
        }
      }
      syncPlantControlInputs();
      syncShockPresetHighlights();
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

  for (const pid of PLANT_ORDER) {
    state.controls[pid] = { scale: 100, online: true };
    state.prevScale[pid] = 100;
  }
  syncPlantControlInputs();
  syncShockPresetHighlights();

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
      ? `ClickHouse Engine: ${fmtMsInt(engineMs)} ms`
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
  const rowsFmt = Number(weather.rows_read || 0).toLocaleString();
  if (weather.source === "cache" && engineMs > 0) {
    const readMs = weather.cache_ms != null ? Number(weather.cache_ms).toFixed(1) : "0.3";
    $("sql-stats-text").innerHTML =
      `Cached from <strong>${fmtMsInt(engineMs)} ms</strong> ClickHouse run (read: ${readMs} ms) · ${rowsFmt} rows scanned`;
  } else if (engineMs > 0) {
    $("sql-stats-text").innerHTML =
      `Live ClickHouse run: <strong>${fmtMsInt(engineMs)} ms</strong> · ${rowsFmt} rows scanned`;
  } else {
    $("sql-stats-text").textContent = `Offline snapshot · ${rowsFmt} readings`;
  }
}

function renderWeatherCards(weather) {
  const grid = $("weather-grid");
  grid.innerHTML = "";
  const regions = weather.regions || {};
  const scMeta = state.scenarios.find((s) => s.id === state.activeScenarioId);
  if (scMeta) {
    $("weather-episode-sub").textContent =
      `${scMeta.name} (${scMeta.date}) — Raw station avg (Sensor.Community via ClickHouse)`;
  }

  const displayOrder = [
    { key: "Germany", label: "Germany" },
    { key: "France", label: "France" },
    { key: "Poland", label: "Poland" },
    { key: "Alpine_Hydro", altKey: "Alps_Nordic", label: "Alpine Hydro Region" },
  ];

  for (const item of displayOrder) {
    const r = regions[item.key] || (item.altKey ? regions[item.altKey] : null);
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
// Espresso Europe Map Auto-Framing + Proportional SVG Power-Flow Overlay
// ---------------------------------------------------------------------------

function mountEuropeMap(mapAsset) {
  const stage = $("europe-map-stage");
  stage.innerHTML = mapAsset.svg;
  const svgEl = stage.querySelector("svg");
  if (!svgEl) return;

  // Match light cartographic sea backdrop when Espresso's live Europe map is mounted
  stage.classList.toggle("is-espresso-light", !mapAsset.is_fallback);
  svgEl.setAttribute("preserveAspectRatio", "xMidYMid meet");

  // Parse original viewBox dimensions
  const vbAttr = svgEl.getAttribute("viewBox") || "0 0 920 680";
  const parts = vbAttr.trim().split(/[\s,]+/).map(Number);
  const origVb = {
    x: Number.isFinite(parts[0]) ? parts[0] : 0,
    y: Number.isFinite(parts[1]) ? parts[1] : 0,
    w: Number.isFinite(parts[2]) && parts[2] > 0 ? parts[2] : 920,
    h: Number.isFinite(parts[3]) && parts[3] > 0 ? parts[3] : 680,
  };

  // Detect real Espresso <text> label positions for all 6 European countries
  const detected = {};
  const countryNames = Object.keys(FALLBACK_COUNTRY_RATIOS);
  const textEls = svgEl.querySelectorAll("text");

  for (const tEl of textEls) {
    const raw = (tEl.textContent || "").trim().toLowerCase();
    if (!raw) continue;
    for (const cname of countryNames) {
      if (detected[cname]) continue;
      if (raw === cname.toLowerCase() || raw.includes(cname.toLowerCase())) {
        let cx = null;
        let cy = null;
        try {
          const box = tEl.getBBox();
          if (box && (box.width > 0 || box.height > 0)) {
            cx = box.x + box.width / 2;
            cy = box.y + box.height / 2;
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
          }
        } catch {
          // fallback to x/y attributes below
        }
        if (cx === null || cy === null) {
          const ax = parseFloat(tEl.getAttribute("x") || "");
          const ay = parseFloat(tEl.getAttribute("y") || "");
          if (Number.isFinite(ax) && Number.isFinite(ay)) {
            cx = ax;
            cy = ay;
          }
        }
        if (cx !== null && cy !== null) {
          detected[cname] = { x: cx, y: cy };
        }
      }
    }
  }

  // Smart auto-zoom viewBox when all 6 countries occupy a compact sub-region
  // (e.g., Espresso's 0..100 Europe map where Svalbard occupies y=0..45!)
  let activeVb = { ...origVb };
  const detectedPts = Object.values(detected);
  if (detectedPts.length >= 4) {
    const xs = detectedPts.map((p) => p.x);
    const ys = detectedPts.map((p) => p.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const spanX = Math.max(maxX - minX, origVb.w * 0.12);
    const spanY = Math.max(maxY - minY, origVb.h * 0.12);

    if (spanY < origVb.h * 0.62 || spanX < origVb.w * 0.52) {
      const padTop = spanY * 0.34;
      const padBottom = spanY * 0.22;
      const frameH = Math.min(origVb.h, spanY + padTop + padBottom);
      const targetAspect = 16 / 11.4;
      const frameW = Math.min(origVb.w, Math.max(spanX * 2.25, frameH * targetAspect));
      const midX = (minX + maxX) / 2;
      const fx = Math.max(origVb.x, Math.min(origVb.x + origVb.w - frameW, midX - frameW / 2));
      const fy = Math.max(origVb.y, minY - padTop);
      activeVb = {
        x: Number(fx.toFixed(2)),
        y: Number(fy.toFixed(2)),
        w: Number(frameW.toFixed(2)),
        h: Number(frameH.toFixed(2)),
      };
      svgEl.setAttribute("viewBox", `${activeVb.x} ${activeVb.y} ${activeVb.w} ${activeVb.h}`);
    }
  }

  state.mapViewBox = activeVb;

  const coords = {};
  for (const cname of countryNames) {
    if (detected[cname]) {
      coords[cname] = detected[cname];
    } else {
      const r = FALLBACK_COUNTRY_RATIOS[cname];
      coords[cname] = {
        x: activeVb.x + activeVb.w * r.x,
        y: activeVb.y + activeVb.h * r.y,
      };
    }
  }
  state.mapCoords = coords;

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
  // Strictly proportional unit based on active viewBox (works identically for 58px or 680px!)
  const unit = Math.min(vb.w, vb.h);
  const coords = state.mapCoords;
  const flows = sim.simulated.flows || [];
  const countries = sim.simulated.countries || {};
  const sel = state.selectedCountry;

  // 1. Draw curved interconnector arcs with proportional widths, dashes, arrows & pills
  for (const fl of flows) {
    const p1 = coords[fl.from];
    const p2 = coords[fl.to];
    if (!p1 || !p2) continue;

    const color = SEVERITY_COLORS[fl.severity] || SEVERITY_COLORS.clean;
    const isConnected = !sel || fl.from === sel || fl.to === sel;
    const hint = ARC_STYLE_HINTS[fl.id] || { bendSign: 1, labelOffset: 0.032 };

    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const dist = Math.hypot(dx, dy) || 1;
    const bend = Math.min(unit * 0.095, dist * 0.24) * hint.bendSign;
    const nx = -dy / dist;
    const ny = dx / dist;
    const cx = (p1.x + p2.x) / 2 + nx * bend;
    const cy = (p1.y + p2.y) / 2 + ny * bend;

    const dPath = `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)} Q ${cx.toFixed(2)} ${cy.toFixed(2)} ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`;
    const utilFrac = Math.max(0.15, Math.min(1.0, (fl.utilization_pct || 0) / 100));
    const strokeW = unit * (0.0052 + utilFrac * 0.0078);
    const dashOn = unit * 0.020;
    const dashOff = unit * 0.014;
    const dashCycle = (dashOn + dashOff) * 2;
    const speedSec = fl.gw > 0.05 ? Math.max(0.55, Math.min(2.2, 2.0 - utilFrac * 1.2)) : 6.0;

    const grp = document.createElementNS(SVG_NS, "g");
    if (!isConnected) grp.classList.add("bf-flow-dimmed");

    // Soft outer glow arc
    const glowPath = document.createElementNS(SVG_NS, "path");
    glowPath.setAttribute("d", dPath);
    glowPath.setAttribute("class", "bf-flow-arc-glow");
    glowPath.setAttribute("stroke", color);
    glowPath.setAttribute("stroke-width", (strokeW * 2.1).toFixed(3));
    grp.appendChild(glowPath);

    // Animated dashed power arc
    const arcPath = document.createElementNS(SVG_NS, "path");
    arcPath.setAttribute("d", dPath);
    arcPath.setAttribute("class", "bf-flow-arc");
    arcPath.setAttribute("stroke", color);
    arcPath.setAttribute("stroke-width", strokeW.toFixed(3));
    arcPath.setAttribute("stroke-dasharray", `${dashOn.toFixed(3)} ${dashOff.toFixed(3)}`);
    arcPath.style.setProperty("--dash-cycle", dashCycle.toFixed(3));
    arcPath.style.setProperty("--flow-speed", `${speedSec.toFixed(2)}s`);
    grp.appendChild(arcPath);

    // Midpoint on quadratic Bézier + directional chevron
    const mx = 0.25 * p1.x + 0.5 * cx + 0.25 * p2.x;
    const my = 0.25 * p1.y + 0.5 * cy + 0.25 * p2.y;
    if (fl.gw > 0.05) {
      const tx = 0.5 * (p2.x - p1.x);
      const ty = 0.5 * (p2.y - p1.y);
      const angleDeg = (Math.atan2(ty, tx) * 180) / Math.PI;
      const aSize = unit * 0.0155;

      const arrow = document.createElementNS(SVG_NS, "polygon");
      arrow.setAttribute(
        "points",
        `${aSize.toFixed(3)},0 ${(-aSize * 0.7).toFixed(3)},${(-aSize * 0.62).toFixed(3)} ${(-aSize * 0.32).toFixed(3)},0 ${(-aSize * 0.7).toFixed(3)},${(aSize * 0.62).toFixed(3)}`
      );
      arrow.setAttribute("fill", "#ffffff");
      arrow.setAttribute("stroke", color);
      arrow.setAttribute("stroke-width", (unit * 0.0024).toFixed(3));
      arrow.setAttribute("transform", `translate(${mx.toFixed(2)}, ${my.toFixed(2)}) rotate(${angleDeg.toFixed(1)})`);
      grp.appendChild(arrow);
    }

    // Crisp compact floating GW pill nudged along arc normal
    const lx = mx + nx * unit * hint.labelOffset * hint.bendSign;
    const ly = my + ny * unit * hint.labelOffset * hint.bendSign;
    const fontSize = unit * 0.0195;
    const pillH = unit * 0.034;
    const pillW = Math.max(unit * 0.135, fl.label.length * fontSize * 0.58 + unit * 0.022);

    const pillRect = document.createElementNS(SVG_NS, "rect");
    pillRect.setAttribute("x", (lx - pillW / 2).toFixed(2));
    pillRect.setAttribute("y", (ly - pillH / 2).toFixed(2));
    pillRect.setAttribute("width", pillW.toFixed(2));
    pillRect.setAttribute("height", pillH.toFixed(2));
    pillRect.setAttribute("rx", (pillH / 2).toFixed(2));
    pillRect.setAttribute("fill", "rgba(7, 13, 24, 0.90)");
    pillRect.setAttribute("stroke", color);
    pillRect.setAttribute("stroke-width", (unit * 0.0025).toFixed(3));
    grp.appendChild(pillRect);

    const pillTxt = document.createElementNS(SVG_NS, "text");
    pillTxt.setAttribute("x", lx.toFixed(2));
    pillTxt.setAttribute("y", (ly + fontSize * 0.35).toFixed(2));
    pillTxt.setAttribute("text-anchor", "middle");
    pillTxt.setAttribute("fill", "#f8fafc");
    pillTxt.setAttribute("stroke", "none");
    pillTxt.setAttribute("font-family", "Inter, system-ui, sans-serif");
    pillTxt.setAttribute("font-size", fontSize.toFixed(3));
    pillTxt.setAttribute("font-weight", "700");
    pillTxt.textContent = fl.label;
    grp.appendChild(pillTxt);

    overlay.appendChild(grp);
  }

  // 2. Draw clickable Country Balance Nodes (compact, well-separated, accurate hit targets)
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
    ng.setAttribute("data-country", cname);
    ng.setAttribute("role", "button");
    ng.setAttribute("tabindex", "0");
    ng.setAttribute("aria-label", `${cname}: net ${cdata.net_balance_gw} GW`);

    // Dedicated centered invisible hit circle for crisp click accuracy
    const hitCircle = document.createElementNS(SVG_NS, "circle");
    hitCircle.setAttribute("cx", pt.x.toFixed(2));
    hitCircle.setAttribute("cy", pt.y.toFixed(2));
    hitCircle.setAttribute("r", (unit * 0.036).toFixed(3));
    hitCircle.setAttribute("fill", "transparent");
    hitCircle.setAttribute("stroke", "none");
    ng.appendChild(hitCircle);

    const ring = document.createElementNS(SVG_NS, "circle");
    ring.setAttribute("cx", pt.x.toFixed(2));
    ring.setAttribute("cy", pt.y.toFixed(2));
    ring.setAttribute("r", (unit * (isSelected ? 0.028 : 0.020)).toFixed(3));
    ring.setAttribute("fill", nodeColor);
    ring.setAttribute("fill-opacity", isSelected ? "0.34" : "0.22");
    ring.setAttribute("stroke", isSelected ? "#0f172a" : nodeColor);
    ring.setAttribute("stroke-width", (unit * (isSelected ? 0.0042 : 0.0026)).toFixed(3));
    ng.appendChild(ring);

    const core = document.createElementNS(SVG_NS, "circle");
    core.setAttribute("class", "bf-node-core");
    core.setAttribute("cx", pt.x.toFixed(2));
    core.setAttribute("cy", pt.y.toFixed(2));
    core.setAttribute("r", (unit * 0.011).toFixed(3));
    core.setAttribute("fill", nodeColor);
    core.setAttribute("stroke", "#ffffff");
    core.setAttribute("stroke-width", (unit * 0.0028).toFixed(3));
    ng.appendChild(core);

    const off = COUNTRY_BADGE_OFFSETS[cname] || { dx: 0, dy: 0.042 };
    const bxCenter = pt.x + unit * off.dx;
    const byCenter = pt.y + unit * off.dy;
    const bFont = unit * 0.018;
    const badgeTxt = `${cdata.net_balance_gw >= 0 ? "+" : ""}${cdata.net_balance_gw.toFixed(1)} GW`;
    const bw = Math.max(unit * 0.098, badgeTxt.length * bFont * 0.62 + unit * 0.016);
    const bh = unit * 0.030;

    const bRect = document.createElementNS(SVG_NS, "rect");
    bRect.setAttribute("x", (bxCenter - bw / 2).toFixed(2));
    bRect.setAttribute("y", (byCenter - bh / 2).toFixed(2));
    bRect.setAttribute("width", bw.toFixed(2));
    bRect.setAttribute("height", bh.toFixed(2));
    bRect.setAttribute("rx", (unit * 0.008).toFixed(3));
    bRect.setAttribute("fill", "rgba(7, 13, 24, 0.88)");
    bRect.setAttribute("stroke", isSelected ? "#ffffff" : nodeColor);
    bRect.setAttribute("stroke-width", (unit * 0.0022).toFixed(3));
    ng.appendChild(bRect);

    const bLabel = document.createElementNS(SVG_NS, "text");
    bLabel.setAttribute("x", bxCenter.toFixed(2));
    bLabel.setAttribute("y", (byCenter + bFont * 0.35).toFixed(2));
    bLabel.setAttribute("text-anchor", "middle");
    bLabel.setAttribute("fill", "#f8fafc");
    bLabel.setAttribute("stroke", "none");
    bLabel.setAttribute("font-family", "JetBrains Mono, monospace");
    bLabel.setAttribute("font-size", bFont.toFixed(3));
    bLabel.setAttribute("font-weight", "700");
    bLabel.textContent = badgeTxt;
    ng.appendChild(bLabel);

    ng.addEventListener("click", (evt) => {
      evt.stopPropagation();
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
    chip.textContent = `${fl.label} (${fl.utilization_pct.toFixed(0)}% of ${fl.capacity_gw} GW cap)`;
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

    const photoHtml =
      asset && asset.png_url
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
      const ctrl = state.controls[pid];
      if (ctrl.online) {
        if (ctrl.scale > 0) state.prevScale[pid] = ctrl.scale;
        ctrl.online = false;
        ctrl.scale = 0;
      } else {
        ctrl.online = true;
        ctrl.scale = state.prevScale[pid] > 0 ? state.prevScale[pid] : 100;
      }
      syncPlantControlInputs();
      syncShockPresetHighlights();
      runSimulation();
    };

    $(`plant-stage-${pid}`).addEventListener("click", togglePlant);
    $(`plant-breaker-${pid}`).addEventListener("click", togglePlant);

    const slider = $(`plant-slider-${pid}`);
    slider.addEventListener("input", () => {
      const val = Number(slider.value);
      state.controls[pid].scale = val;
      if (val > 0) {
        state.prevScale[pid] = val;
        if (!state.controls[pid].online) state.controls[pid].online = true;
      }
      $(`plant-scale-${pid}`).textContent = `${val}%`;
      syncShockPresetHighlights();
      runSimulation();
    });
  }
}

function syncPlantControlInputs() {
  for (const pid of PLANT_ORDER) {
    const ctrl = state.controls[pid];
    const slider = $(`plant-slider-${pid}`);
    const scaleEl = $(`plant-scale-${pid}`);
    if (slider) {
      slider.value = String(ctrl.online ? ctrl.scale : 0);
      slider.disabled = !ctrl.online;
    }
    if (scaleEl) {
      scaleEl.textContent = ctrl.online ? `${ctrl.scale}%` : "OFF";
    }
  }
}

// ---------------------------------------------------------------------------
// Apply Simulation Output to KPIs, Plant Vector Animations, Map & Mix Bars
// ---------------------------------------------------------------------------

function applySimulation(sim) {
  const cur = sim.simulated;
  const deltas = sim.deltas;

  const headEl = $("impact-headline");
  headEl.textContent = deltas.headline;
  headEl.classList.toggle("is-alert", cur.stress_level === "critical" || cur.stress_level === "strained");

  // 1. Wholesale Clearing Price KPI
  $("kpi-price-val").textContent = cur.clearing_price_eur_mwh.toFixed(1);
  setDeltaPill("kpi-price-delta", deltas.price_eur_mwh, "€/MWh", true);
  const margName = cur.marginal_unit.replace("import_", "Import ").toUpperCase();
  $("kpi-price-foot").textContent = `Marginal: ${margName} · Base €${sim.baseline.clearing_price_eur_mwh.toFixed(1)}`;
  $("kpi-price-card").classList.toggle("is-warn", cur.clearing_price_eur_mwh >= 260 && cur.clearing_price_eur_mwh < 450);
  $("kpi-price-card").classList.toggle("is-crit", cur.clearing_price_eur_mwh >= 450);

  // 2. Carbon Intensity KPI
  $("kpi-carbon-val").textContent = Math.round(cur.carbon_intensity_g_kwh).toString();
  setDeltaPill("kpi-carbon-delta", deltas.carbon_g_kwh, "g", true);
  $("kpi-carbon-foot").textContent = `${Number(cur.co2_tonnes_per_hour).toLocaleString()} tCO₂/h · Base ${Math.round(sim.baseline.carbon_intensity_g_kwh)} g`;

  // 3. Reserve Margin & Conservation Balance KPI
  $("kpi-reserve-val").textContent =
    cur.unserved_load_gw > 0
      ? `-${cur.unserved_load_gw.toFixed(1)}`
      : `${cur.reserve_margin_gw >= 0 ? "+" : ""}${cur.reserve_margin_gw.toFixed(1)}`;
  setDeltaPill("kpi-reserve-delta", deltas.reserve_gw, "GW", false);
  const flowWord = cur.de_net_import_gw >= 0 ? "Import" : "Export";
  $("kpi-reserve-foot").textContent =
    cur.unserved_load_gw > 0
      ? `UNSERVED ${cur.unserved_load_gw.toFixed(1)} GW · Demand ${cur.demand_gw.toFixed(1)} GW · Net ${flowWord} ${Math.abs(cur.de_net_import_gw).toFixed(1)} GW`
      : `Demand ${cur.demand_gw.toFixed(1)} GW = ${cur.domestic_supply_gw.toFixed(1)} DE ${cur.de_net_import_gw >= 0 ? "+" : "−"} ${Math.abs(cur.de_net_import_gw).toFixed(1)} ${flowWord}`;
  $("kpi-reserve-card").classList.toggle("is-crit", cur.unserved_load_gw > 0 || cur.reserve_margin_gw < 0);
  $("kpi-reserve-card").classList.toggle("is-warn", cur.unserved_load_gw === 0 && cur.reserve_margin_gw >= 0 && cur.reserve_margin_gw < 12);

  // 4. Grid Frequency & Transient Nadir KPI
  $("kpi-freq-val").textContent = cur.frequency_hz.toFixed(2);
  const nadirEl = $("kpi-freq-nadir");
  if (cur.frequency_nadir_hz < cur.frequency_hz - 0.01) {
    nadirEl.textContent = `Nadir ${cur.frequency_nadir_hz.toFixed(2)} → ${cur.frequency_hz.toFixed(2)} Hz`;
  } else {
    nadirEl.textContent = "";
  }

  const stressEl = $("kpi-stress-badge");
  stressEl.textContent = cur.stress_label;
  stressEl.className = `stress-badge stress-${cur.stress_level}`;
  $("kpi-freq-card").classList.toggle("is-crit", cur.stress_level === "critical");
  $("kpi-freq-card").classList.toggle("is-warn", cur.stress_level === "strained");

  // Map 49.30 Hz .. 50.08 Hz onto 4% .. 96% needle position
  const freqPct = Math.max(4, Math.min(96, ((cur.frequency_hz - 49.3) / (50.08 - 49.3)) * 100));
  $("freq-needle").style.left = `${freqPct.toFixed(1)}%`;

  // 5. Power Plant Cards + Rigid Rotor Speeds / Semantic Animations
  for (const pid of PLANT_ORDER) {
    const p = cur.plants[pid];
    const card = $(`plant-card-${pid}`);
    if (!p || !card) continue;

    const isOffline = !p.online;
    const isIdle = p.dispatched_gw <= 0.05;
    const isHeavyStress = !isOffline && pid === "gas" && p.utilization_pct >= 75;

    card.classList.toggle("is-offline", isOffline);
    card.classList.toggle("is-idle", isIdle);
    card.classList.toggle("is-marginal", p.is_marginal);
    card.classList.toggle("is-heavy-stress", isHeavyStress);

    const breaker = $(`plant-breaker-${pid}`);
    breaker.textContent = isOffline ? "OFFLINE" : "ONLINE";
    breaker.classList.toggle("is-offline", isOffline);

    const nameEl = $(`plant-name-${pid}`);
    if (nameEl) nameEl.textContent = p.name;

    // Preserve plant's rated capacity readout even when toggled OFF!
    if (isOffline) {
      $(`plant-gw-${pid}`).textContent = `0.0 / ${p.base_available_gw.toFixed(1)} GW cap`;
    } else {
      $(`plant-gw-${pid}`).textContent = `${p.dispatched_gw.toFixed(1)} / ${p.available_gw.toFixed(1)} GW`;
    }
    $(`plant-meta-${pid}`).textContent = `€${Math.round(p.marginal_cost_eur)} · ${Math.round(p.emissions_g_kwh)}g`;
    $(`plant-scale-${pid}`).textContent = isOffline ? "OFF" : `${p.scale}%`;

    if (pid === "wind") {
      const spinSec = p.dispatched_gw > 0.1 ? Math.max(1.2, Math.min(7.5, 8.0 - p.dispatched_gw * 0.15)) : 14;
      card.style.setProperty("--rotor-duration", `${spinSec.toFixed(2)}s`);
    } else if (pid === "nuclear" || pid === "gas") {
      const steamSec = p.utilization_pct > 5 ? Math.max(1.5, 4.4 - (p.utilization_pct / 100) * 2.5) : 5.0;
      card.style.setProperty("--steam-duration", `${steamSec.toFixed(2)}s`);
      card.style.setProperty("--energy-duration", `${Math.max(1.2, steamSec * 0.8).toFixed(2)}s`);
    } else if (pid === "solar") {
      const glowSec = p.dispatched_gw > 0.5 ? Math.max(1.6, 4.0 - p.dispatched_gw * 0.07) : 5.0;
      card.style.setProperty("--energy-duration", `${glowSec.toFixed(2)}s`);
    }
  }

  // 6. Auto-Dispatched Lignite & Coal Reserve Bar
  const coal = cur.plants.coal;
  const coalBox = $("coal-reserve-box");
  $("coal-gw-val").textContent = `${coal.dispatched_gw.toFixed(1)} / ${coal.available_gw.toFixed(1)} GW`;
  $("coal-meter-fill").style.width = `${Math.min(100, coal.utilization_pct).toFixed(1)}%`;
  coalBox.classList.toggle("is-active", coal.dispatched_gw > 14.0 && coal.dispatched_gw < 22.0);
  coalBox.classList.toggle("is-heavy", coal.dispatched_gw >= 22.0);

  // 7. Map Flow Overlay + Country Inspector + Instant Mix Bars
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
  const scaleMax = Math.max(
    sim.simulated.demand_gw,
    sim.baseline.domestic_supply_gw,
    sim.simulated.domestic_supply_gw,
    1
  );

  const buildRow = (title, gwMap, domesticGw, netImportGw, unservedGw) => {
    const segs = MIX_ORDER.map((m) => {
      const v = Number(gwMap[m.id] || 0);
      const pct = (v / scaleMax) * 100;
      if (pct < 0.6) return "";
      const txt = pct >= 9.5 ? `${m.label} ${v.toFixed(0)}` : "";
      return `<div class="mix-seg" style="width:${pct.toFixed(1)}%;background:${m.color}" title="${m.label}: ${v.toFixed(1)} GW">${txt}</div>`;
    }).join("");

    let impSeg = "";
    if (netImportGw > 0.1) {
      const pct = (netImportGw / scaleMax) * 100;
      impSeg = `<div class="mix-seg" style="width:${pct.toFixed(1)}%;background:#e2e8f0" title="Net Imports: ${netImportGw.toFixed(1)} GW">${pct >= 8 ? "Imp" : ""}</div>`;
    }

    const impLabel =
      netImportGw >= 0
        ? `+${netImportGw.toFixed(1)} Imp`
        : `−${Math.abs(netImportGw).toFixed(1)} Exp`;
    const deficitTxt = unservedGw > 0.05 ? ` · ${unservedGw.toFixed(1)} Unserved` : "";
    return `
      <div class="mix-row">
        <div class="mix-row-head">
          <strong>${title}</strong>
          <span>${domesticGw.toFixed(1)} GW DE (${impLabel}${deficitTxt}) = ${sim.simulated.demand_gw.toFixed(1)} GW load</span>
        </div>
        <div class="mix-stack-track">${segs}${impSeg}</div>
      </div>
    `;
  };

  const legend = MIX_ORDER.map(
    (m) =>
      `<span class="mix-leg-chip"><i class="mix-leg-swatch" style="background:${m.color}"></i>${m.label} ${Number(simGw[m.id] || 0).toFixed(1)} GW</span>`
  ).join("");

  container.innerHTML =
    buildRow(
      "Scenario Baseline",
      baseGw,
      sim.baseline.domestic_supply_gw,
      sim.baseline.de_net_import_gw,
      sim.baseline.unserved_load_gw
    ) +
    buildRow(
      "Your What-If Simulation",
      simGw,
      sim.simulated.domestic_supply_gw,
      sim.simulated.de_net_import_gw,
      sim.simulated.unserved_load_gw
    ) +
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
  statusEl.textContent = "Calling F13 Espresso with your exact 5-series Baseline vs What-If GW mix…";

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
    const secStr = res.latency_ms > 0 ? `${(res.latency_ms / 1000).toFixed(1)}s` : "";

    if (res.is_fallback) {
      statusEl.textContent = `Offline Vector Fallback · ${res.path_count} vector paths`;
      latencyEl.classList.add("hidden");
    } else if (res.source === "espresso-cache") {
      statusEl.textContent = `F13 Espresso 5-Series Vector · ${res.path_count} paths`;
      latencyEl.textContent = secStr ? `Cached SVG (orig. gen: ${secStr})` : "Cached SVG";
      latencyEl.classList.remove("hidden");
    } else {
      statusEl.textContent = `F13 Espresso 5-Series Vector · ${res.path_count} paths`;
      latencyEl.textContent = secStr ? `Live Espresso (${secStr})` : "Live Espresso";
      latencyEl.classList.remove("hidden");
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

    const origSec = res.elapsed_ms > 0 ? `${(Number(res.elapsed_ms) / 1000).toFixed(1)}s` : "";
    if (res.source === "cache") {
      metaEl.textContent = origSec ? `Cached briefing (orig. search: ${origSec})` : "Cached briefing";
    } else if (res.source === "tavily") {
      metaEl.textContent = origSec ? `Live Tavily (${origSec})` : "Live Tavily";
    } else {
      metaEl.textContent = "Curated briefing";
    }
  } catch (err) {
    metaEl.textContent = "offline";
    bulletsEl.innerHTML = `<li>Unable to load context: ${err.message}</li>`;
  }
}

init();

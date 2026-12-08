"""
Butterfly — European Power Grid What-If Simulation Engine.

Simplified, illustrative merit-order dispatch for Germany. Parameters (fleet sizes,
marginal costs in EUR/MWh, carbon intensities in gCO2/kWh, interconnector limits) are
round numbers *inspired by* ENTSO-E, Fraunhofer ISE Energy-Charts and IPCC lifecycle
figures; they are not a calibrated market model.

  - Must-run lignite floor, then every other unit (renewables, nuclear, hydro, gas
    CCGT/OCGT blocks, coal blocks and import offers from 9 neighbours) dispatched
    cheapest-first; price = marginal cost of the last unit needed, coupled to the
    neighbours' bid when Germany exports, plus scarcity pricing when load is unserved.
  - German import NTCs: FR 3.5, NO 1.4, PL 2.0, NL 3.0, BE 1.0, DK 2.5, CZ 1.5,
    AT 3.0, CH 1.5 GW (~19 GW). NL/BE/DK/CZ/AT/CH are aggregated as "Other neighbours".
  - ClickHouse air-quality sensor readings (temperature, station pressure, humidity,
    PM2.5) nudge demand, wind and solar around each scenario's documented values.

Energy balance holds for every scenario & shock:
  german_demand_gw == domestic_supply_gw + de_net_import_gw + unserved_load_gw

Pure Python stdlib only. Executes in < 1 ms.
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# 4 Real Historical European Weather Scenarios (ClickHouse environmental.sensors)
# ---------------------------------------------------------------------------

SCENARIOS: dict[str, dict[str, Any]] = {
    "dunkelflaute": {
        "id": "dunkelflaute",
        "name": "Winter Dunkelflaute",
        "short_name": "Dunkelflaute",
        "date": "2022-12-12",
        "timestamp_start": "2022-12-12 00:00:00",
        "timestamp_end": "2022-12-13 00:00:00",
        "season": "winter",
        "badge": "Cold High-Pressure Still Air",
        "tagline": "Freezing calm across Central Europe — collapsing wind & solar collide with peak winter heating load.",
        "description": (
            "On 12 December 2022, stagnant Arctic high pressure settled over Germany and Poland. "
            "Sub-zero cold drove German electricity demand near 68 GW while wind fell under 6 GW and winter "
            "solar barely registered — requiring lignite baseload, gas peakers, and maximum cross-border imports."
        ),
        "solar_elevation_gw": 2.0,
        "wind_base_gw": 5.4,
        "documented_high_c": -1.0,
        # Wide-area cold calm: neighbours are short too, so only part of the NTC is offered
        "import_availability": 0.55,
        "gas_price_base_eur": 245.0,
        "coal_price_base_eur": 295.0,
        "fallback_weather": {
            "Germany": {
                "region": "Germany",
                "readings": 1842500,
                "sensors": 6420,
                "avg_temp_c": -3.1,
                "avg_humidity_pct": 84.6,
                "avg_pressure_hpa": 1025.8,
                "avg_pm25": 24.8,
            },
            "France": {
                "region": "France",
                "readings": 392100,
                "sensors": 1410,
                "avg_temp_c": 0.4,
                "avg_humidity_pct": 81.2,
                "avg_pressure_hpa": 1022.4,
                "avg_pm25": 18.6,
            },
            "Poland": {
                "region": "Poland",
                "readings": 248600,
                "sensors": 890,
                "avg_temp_c": -5.8,
                "avg_humidity_pct": 86.1,
                "avg_pressure_hpa": 1027.2,
                "avg_pm25": 36.4,
            },
            "Alpine_Hydro": {
                "region": "Alpine_Hydro",
                "readings": 176400,
                "sensors": 620,
                "avg_temp_c": -4.6,
                "avg_humidity_pct": 79.4,
                "avg_pressure_hpa": 1024.1,
                "avg_pm25": 16.2,
            },
        },
        "tavily_query": "Germany Dunkelflaute December 2022 cold snap low wind electricity prices",
        "tavily_start_date": "2022-12-01",
        "tavily_end_date": "2023-01-31",
        "tavily_years": ["2022", "2023"],
    },
    "storm_zeynep": {
        "id": "storm_zeynep",
        "name": "Storm Zeynep Wind Surge",
        "short_name": "Storm Zeynep",
        "date": "2022-02-18",
        "timestamp_start": "2022-02-18 00:00:00",
        "timestamp_end": "2022-02-19 00:00:00",
        "season": "winter_storm",
        "badge": "Deep North Sea Low Pressure",
        "tagline": "Extratropical cyclone Zeynep drives near-record German wind output and flips borders into clean exports.",
        "description": (
            "On 18 February 2022, Storm Zeynep swept across the North Sea with barometric pressure plunging. "
            "German wind output surged past 42 GW, pushing wholesale prices sharply downward while Germany "
            "exported surplus electricity across FR, PL, and NordLink interconnectors."
        ),
        "solar_elevation_gw": 5.8,
        "wind_base_gw": 42.5,
        "documented_high_c": 10.0,
        "import_availability": 1.0,
        "gas_price_base_eur": 125.0,
        "coal_price_base_eur": 155.0,
        "fallback_weather": {
            "Germany": {
                "region": "Germany",
                "readings": 1910400,
                "sensors": 6580,
                "avg_temp_c": 7.9,
                "avg_humidity_pct": 76.4,
                "avg_pressure_hpa": 991.6,
                "avg_pm25": 5.2,
            },
            "France": {
                "region": "France",
                "readings": 411200,
                "sensors": 1460,
                "avg_temp_c": 9.6,
                "avg_humidity_pct": 74.1,
                "avg_pressure_hpa": 1001.8,
                "avg_pm25": 6.4,
            },
            "Poland": {
                "region": "Poland",
                "readings": 261900,
                "sensors": 920,
                "avg_temp_c": 5.4,
                "avg_humidity_pct": 78.9,
                "avg_pressure_hpa": 996.2,
                "avg_pm25": 9.1,
            },
            "Alpine_Hydro": {
                "region": "Alpine_Hydro",
                "readings": 182300,
                "sensors": 640,
                "avg_temp_c": 4.2,
                "avg_humidity_pct": 71.5,
                "avg_pressure_hpa": 1008.4,
                "avg_pm25": 6.8,
            },
        },
        "tavily_query": "Storm Zeynep Eunice February 2022 Germany wind power record electricity exports European grid",
    },
    "summer_heatwave": {
        "id": "summer_heatwave",
        "name": "European Summer Heatwave",
        "short_name": "Summer Heatwave",
        "date": "2022-07-19",
        "timestamp_start": "2022-07-19 00:00:00",
        "timestamp_end": "2022-07-20 00:00:00",
        "season": "summer",
        "badge": "35°C+ Peak & River Cooling Limits",
        "tagline": "Blazing July solar offsets cooling demand, while warm French rivers thermally derate FR→DE nuclear exports.",
        "description": (
            "On 19 July 2022, an extreme heat dome pushed afternoon highs past 35°C across Western Europe. "
            "German solar PV surged above 33 GW to cover air-conditioning peaks, while elevated Rhone and Garonne "
            "river temperatures derated French nuclear export headroom."
        ),
        "solar_elevation_gw": 34.0,
        "wind_base_gw": 12.6,
        "documented_high_c": 35.0,
        "import_availability": 0.85,
        "gas_price_base_eur": 195.0,
        "coal_price_base_eur": 235.0,
        "fallback_weather": {
            "Germany": {
                "region": "Germany",
                "readings": 1885200,
                "sensors": 6510,
                "avg_temp_c": 29.8,
                "avg_humidity_pct": 42.3,
                "avg_pressure_hpa": 1016.2,
                "avg_pm25": 11.4,
            },
            "France": {
                "region": "France",
                "readings": 405800,
                "sensors": 1445,
                "avg_temp_c": 31.6,
                "avg_humidity_pct": 38.7,
                "avg_pressure_hpa": 1013.9,
                "avg_pm25": 13.8,
            },
            "Poland": {
                "region": "Poland",
                "readings": 254100,
                "sensors": 905,
                "avg_temp_c": 26.2,
                "avg_humidity_pct": 48.5,
                "avg_pressure_hpa": 1018.4,
                "avg_pm25": 12.1,
            },
            "Alpine_Hydro": {
                "region": "Alpine_Hydro",
                "readings": 179600,
                "sensors": 635,
                "avg_temp_c": 26.8,
                "avg_humidity_pct": 46.1,
                "avg_pressure_hpa": 1017.8,
                "avg_pm25": 10.5,
            },
        },
        "tavily_query": "Europe July 2022 heatwave French nuclear river cooling EDF derating solar electricity grid",
    },
    "balanced_spring": {
        "id": "balanced_spring",
        "name": "Balanced Grid Baseline",
        "short_name": "Balanced Baseline",
        "date": "2023-02-01",
        "timestamp_start": "2023-02-01 00:00:00",
        "timestamp_end": "2023-02-02 00:00:00",
        "season": "balanced",
        "badge": "Moderate Wind & Nominal Load",
        "tagline": "Steady westerly winds and healthy reserve margins — ideal baseline for isolated what-if shocks.",
        "description": (
            "On 1 February 2023, moderate North Sea winds met mild late-winter electricity demand and healthy "
            "cross-border interconnector headroom. Toggle individual power plants offline to trace exact "
            "conservation-of-energy shifts across borders, prices, and emissions."
        ),
        "solar_elevation_gw": 8.6,
        "wind_base_gw": 23.0,
        "documented_high_c": 7.0,
        "import_availability": 0.85,
        "gas_price_base_eur": 120.0,
        "coal_price_base_eur": 152.0,
        "fallback_weather": {
            "Germany": {
                "region": "Germany",
                "readings": 1796800,
                "sensors": 6290,
                "avg_temp_c": 5.2,
                "avg_humidity_pct": 75.8,
                "avg_pressure_hpa": 1011.4,
                "avg_pm25": 8.6,
            },
            "France": {
                "region": "France",
                "readings": 388400,
                "sensors": 1390,
                "avg_temp_c": 7.1,
                "avg_humidity_pct": 73.2,
                "avg_pressure_hpa": 1016.5,
                "avg_pm25": 9.2,
            },
            "Poland": {
                "region": "Poland",
                "readings": 241200,
                "sensors": 875,
                "avg_temp_c": 2.8,
                "avg_humidity_pct": 79.4,
                "avg_pressure_hpa": 1007.8,
                "avg_pm25": 14.5,
            },
            "Alpine_Hydro": {
                "region": "Alpine_Hydro",
                "readings": 171900,
                "sensors": 610,
                "avg_temp_c": 1.6,
                "avg_humidity_pct": 74.0,
                "avg_pressure_hpa": 1014.9,
                "avg_pm25": 9.8,
            },
        },
        "tavily_query": "European electricity grid interconnectors merit order Germany France Norway energy transition",
    },
}

SCENARIO_ORDER = ["dunkelflaute", "storm_zeynep", "summer_heatwave", "balanced_spring"]

# Physical Interconnector Capacities (illustrative NTC-style limits, GW)
INTERCONNECTOR_CAPS = {
    "de_fr": 3.5,  # France <-> Germany
    "de_no": 1.4,  # Norway <-> Germany (NordLink HVDC)
    "de_pl": 2.0,  # Poland <-> Germany
    "fr_es": 2.8,  # Spain <-> France
    "fr_it": 3.2,  # France -> Italy (structural Alpine export)
    "de_other": 12.5,  # NL+BE+DK+CZ+AT+CH aggregated (not drawn on the map overlay)
}

# All German borders, roughly realistic import NTCs (GW). Total ~19 GW.
# offer = how the neighbour prices exports into DE: ("gas", k) -> k x scenario gas cost,
# ("gas+", eur) -> gas cost + eur, ("coal+", eur) -> coal cost + eur.
# carbon = typical marginal import carbon intensity (gCO2/kWh).
DE_BORDERS: dict[str, dict[str, Any]] = {
    "NO": {"ntc": 1.4, "offer": ("gas", 0.60), "carbon": 24.0, "flow_id": "de_no"},
    "DK": {"ntc": 2.5, "offer": ("gas", 0.70), "carbon": 150.0, "flow_id": "de_other"},
    "FR": {"ntc": 3.5, "offer": ("gas", 0.80), "carbon": 60.0, "flow_id": "de_fr"},
    "CH": {"ntc": 1.5, "offer": ("gas", 0.85), "carbon": 40.0, "flow_id": "de_other"},
    "AT": {"ntc": 3.0, "offer": ("gas", 0.90), "carbon": 150.0, "flow_id": "de_other"},
    "NL": {"ntc": 3.0, "offer": ("gas+", 8.0), "carbon": 400.0, "flow_id": "de_other"},
    "BE": {"ntc": 1.0, "offer": ("gas+", 8.0), "carbon": 200.0, "flow_id": "de_other"},
    "CZ": {"ntc": 1.5, "offer": ("coal+", 5.0), "carbon": 600.0, "flow_id": "de_other"},
    "PL": {"ntc": 2.0, "offer": ("coal+", 15.0), "carbon": 750.0, "flow_id": "de_pl"},
}
OTHER_NEIGHBOURS = [c for c, b in DE_BORDERS.items() if b["flow_id"] == "de_other"]
OTHER_NEIGHBOURS_LABEL = "Other neighbours"
DE_TOTAL_IMPORT_NTC_GW = round(sum(b["ntc"] for b in DE_BORDERS.values()), 1)

# Station-level (not sea-level) mean pressure of the German sensor network across the
# four scenario days (989-995 hPa). Live sensor pressure is compared to this, never to 1013.
DE_STATION_PRESSURE_REF_HPA = 990.0

# Neighbours absorb German surplus while it is cheaper than their own marginal plant:
# export bid = this fraction of the scenario gas cost (= cheapest import offer level).
EXPORT_BID_GAS_FRACTION = 0.60

# Fleet blocks for the merit order (fraction of the available fleet, cost multiplier)
GAS_BLOCKS = [("ccgt", 0.60, 1.00), ("ocgt", 0.40, 1.35)]
COAL_FLEX_BLOCKS = [("lignite_flex", 10.0, 1.00), ("hard_coal", 9.0, 1.15)]
SCARCITY_BASE_EUR = 400.0
SCARCITY_PER_GW_EUR = 60.0
PRICE_CAP_EUR = 4000.0

# ---------------------------------------------------------------------------
# Power Plant Fleet Metadata (German Domestic Fleet + Auto-Dispatched Coal/Lignite)
# ---------------------------------------------------------------------------

PLANT_SPECS: list[dict[str, Any]] = [
    {
        "id": "solar",
        "name": "German Solar PV",
        "short_name": "Solar",
        "subtitle": "Utility & Rooftop Photovoltaics (DE)",
        "marginal_cost_eur": 4.0,
        "emissions_g_kwh": 45.0,
        "color": "#f59e0b",
        "controllable": True,
        "max_fleet_gw": 58.0,
    },
    {
        "id": "wind",
        "name": "German Wind Fleet",
        "short_name": "Wind",
        "subtitle": "North Sea Offshore & Onshore (DE)",
        "marginal_cost_eur": 5.0,
        "emissions_g_kwh": 12.0,
        "color": "#38bdf8",
        "controllable": True,
        "max_fleet_gw": 58.0,
    },
    {
        "id": "nuclear",
        "name": "Nuclear Baseload (DE)",
        "short_name": "Nuclear",
        "subtitle": "Domestic Baseload Fleet (4.0 GW nom.)",
        "marginal_cost_eur": 28.0,
        "emissions_g_kwh": 12.0,
        "color": "#a78bfa",
        "controllable": True,
        "max_fleet_gw": 6.5,
    },
    {
        "id": "hydro",
        "name": "Hydro & Pumped (DE/Alps)",
        "short_name": "Hydro",
        "subtitle": "Run-of-River & Alpine Pumped Storage",
        "marginal_cost_eur": 34.0,
        "emissions_g_kwh": 24.0,
        "color": "#2dd4bf",
        "controllable": True,
        "max_fleet_gw": 6.0,
    },
    {
        "id": "gas",
        "name": "Natural Gas Peakers",
        "short_name": "Gas",
        "subtitle": "CCGT & Flexible Peaking Turbines (DE)",
        "marginal_cost_eur": 125.0,
        "emissions_g_kwh": 460.0,
        "color": "#fb923c",
        "controllable": True,
        "max_fleet_gw": 26.0,
    },
    {
        "id": "coal",
        "name": "Lignite & Coal Fleet",
        "short_name": "Coal",
        "subtitle": "10 GW Must-Run Baseload + 19 GW Backup",
        "marginal_cost_eur": 155.0,
        "emissions_g_kwh": 960.0,
        "color": "#ef4444",
        "controllable": False,
        "max_fleet_gw": 29.0,
    },
]

PLANT_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PLANT_SPECS}
CONTROLLABLE_PLANTS = ["wind", "solar", "nuclear", "hydro", "gas"]

# ---------------------------------------------------------------------------
# Stackable Quick-Trigger Demo Shock Presets
# ---------------------------------------------------------------------------

SHOCK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "wind_drop_50",
        "label": "German Wind −50%",
        "description": "Cuts German wind output in half across North Sea & onshore corridors.",
        "toggle_plant": "wind",
        "target": {"scale": 50, "online": True},
        "controls": {"wind": {"scale": 50, "online": True}},
    },
    {
        "id": "nuclear_offline",
        "label": "Shut Down Nuclear Fleet",
        "description": "Trips German nuclear baseload offline (4.0 GW lost immediately).",
        "toggle_plant": "nuclear",
        "target": {"scale": 100, "online": False},
        "controls": {"nuclear": {"scale": 100, "online": False}},
    },
    {
        "id": "gas_shock",
        "label": "Gas Supply Shock (Gas Offline)",
        "description": "Removes German natural gas peakers from dispatch, maxing interconnectors & coal.",
        "toggle_plant": "gas",
        "target": {"scale": 100, "online": False},
        "controls": {"gas": {"scale": 100, "online": False}},
    },
    {
        "id": "reset",
        "label": "Reset Baseline",
        "description": "Restores all power plants online at 100% scenario baseline capacity.",
        "controls": {
            "wind": {"scale": 100, "online": True},
            "solar": {"scale": 100, "online": True},
            "nuclear": {"scale": 100, "online": True},
            "hydro": {"scale": 100, "online": True},
            "gas": {"scale": 100, "online": True},
        },
    },
]


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def get_scenario(scenario_id: str) -> dict[str, Any]:
    return SCENARIOS.get(scenario_id, SCENARIOS["dunkelflaute"])


def default_controls() -> dict[str, dict[str, Any]]:
    return {pid: {"scale": 100, "online": True} for pid in CONTROLLABLE_PLANTS}


def normalize_controls(raw_controls: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out = default_controls()
    if not isinstance(raw_controls, dict):
        return out
    for pid in CONTROLLABLE_PLANTS:
        cfg = raw_controls.get(pid)
        if not isinstance(cfg, dict):
            continue
        scale_val = cfg.get("scale", 100)
        try:
            scale_num = int(round(_clamp(float(scale_val), 0.0, 150.0)))
        except (TypeError, ValueError):
            scale_num = 100
        online_val = cfg.get("online", True)
        online = (
            bool(online_val)
            if not isinstance(online_val, str)
            else online_val.lower() not in ("false", "0", "off")
        )
        out[pid] = {"scale": scale_num, "online": online}
    return out


def derive_weather_conditions(
    scenario_id: str,
    weather_regions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Translate ClickHouse `environmental.sensors` regional weather into physical grid baselines."""
    sc = get_scenario(scenario_id)
    regions = {k: dict(v) for k, v in sc["fallback_weather"].items()}
    if isinstance(weather_regions, dict):
        for rname, rdata in weather_regions.items():
            target_key = "Alpine_Hydro" if rname == "Alps_Nordic" else rname
            if target_key in regions and isinstance(rdata, dict) and rdata.get("avg_temp_c") is not None:
                regions[target_key].update(rdata)
                regions[target_key]["region"] = target_key

    de = regions["Germany"]
    fr = regions["France"]
    pl = regions["Poland"]
    alps = regions["Alpine_Hydro"]

    de_temp = float(de.get("avg_temp_c", 5.0))
    de_press = float(de.get("avg_pressure_hpa", 1013.0))
    de_hum = float(de.get("avg_humidity_pct", 72.0))
    de_pm25 = float(de.get("avg_pm25", 10.0))
    fr_temp = float(fr.get("avg_temp_c", 7.0))
    pl_temp = float(pl.get("avg_temp_c", 3.0))
    documented_high = float(sc.get("documented_high_c", de_temp))

    # Daily-high proxy: the sensor network's 90th-percentile temperature when the query
    # returned it; otherwise blend the daily mean with the scenario's documented high.
    def _high(region: dict[str, Any], mean_c: float) -> tuple[float, str]:
        p90 = region.get("p90_temp_c")
        if p90 is not None:
            try:
                return float(p90), "sensor_p90"
            except (TypeError, ValueError):
                pass
        return 0.5 * mean_c + 0.5 * documented_high, "blend_documented"

    de_high, high_source = _high(de, de_temp)
    fr_high, _ = _high(fr, fr_temp)

    # 1. German electricity demand (GW): ~60 GW nominal + heating (daily mean) + cooling (daily high)
    heating_gw = max(0.0, (12.0 - de_temp) * 0.56)
    cooling_gw = max(0.0, (de_high - 24.0) * 0.40)
    demand_gw = round(_clamp(60.0 + heating_gw + cooling_gw, 56.0, 74.0), 1)

    # 2. German wind (GW): scenario base nudged by the pressure anomaly. Live sensors report
    # *station* pressure (967-995 hPa), so compare against the network's own station mean;
    # the sea-level fallback snapshot defines the scenario itself (anomaly 0).
    if de.get("pressure_basis") == "station":
        press_anom = de_press - DE_STATION_PRESSURE_REF_HPA
    else:
        press_anom = 0.0
    wind_press_adj = _clamp(-press_anom * 0.25, -3.0, 3.0)
    stagnation_penalty = _clamp((de_pm25 - 14.0) * 0.14, 0.0, 2.5)
    wind_avail = round(_clamp(sc["wind_base_gw"] + wind_press_adj - stagnation_penalty, 3.0, 52.0), 1)

    # 3. German Solar PV available capacity (GW)
    cloud_factor = _clamp(1.10 - (de_hum - 45.0) * 0.004, 0.78, 1.10)
    solar_avail = round(_clamp(sc["solar_elevation_gw"] * cloud_factor, 1.5, 39.0), 1)

    # 4. German domestic nuclear baseload (Dec 2022 3-reactor fleet ~4.0 GW)
    nuclear_avail = 4.0

    # 5. German/Alpine run-of-river & pumped hydro (~3.8 GW domestic)
    hydro_avail = 3.8 if sc["season"] != "summer" else 3.2

    # 6. German Natural Gas fleet (25.0 GW) & Lignite/Coal fleet (29.0 GW: 10 GW must-run + 19 GW dispatchable)
    gas_avail = 25.0
    coal_avail = 29.0
    coal_must_run_gw = 10.0

    # 7. French nuclear river-cooling derating (driven by the French daily high)
    fr_derate_gw = 0.0
    if fr_high > 26.0:
        fr_derate_gw = round(_clamp((fr_high - 26.0) * 0.25, 0.0, 1.5), 1)

    avail_factor = float(sc.get("import_availability", 1.0))
    import_caps: dict[str, float] = {}
    for code, border in DE_BORDERS.items():
        ntc = border["ntc"] - (fr_derate_gw if code == "FR" else 0.0)
        import_caps[code] = round(max(0.0, ntc) * avail_factor, 2)

    return {
        "scenario_id": sc["id"],
        "demand_gw": demand_gw,
        "gas_price_base_eur": float(sc["gas_price_base_eur"]),
        "coal_price_base_eur": float(sc["coal_price_base_eur"]),
        "coal_must_run_gw": coal_must_run_gw,
        "import_caps_by_border": import_caps,
        "available_gw": {
            "wind": wind_avail,
            "solar": solar_avail,
            "nuclear": nuclear_avail,
            "hydro": hydro_avail,
            "gas": gas_avail,
            "coal": coal_avail,
        },
        "weather_summary": {
            "de_temp_c": round(de_temp, 1),
            "de_high_c": round(de_high, 1),
            "fr_high_c": round(fr_high, 1),
            "high_temp_source": high_source,
            "wind_pressure_adj_gw": round(wind_press_adj, 2),
            "de_pressure_hpa": round(de_press, 1),
            "de_humidity_pct": round(de_hum, 1),
            "de_pm25": round(de_pm25, 1),
            "fr_temp_c": round(fr_temp, 1),
            "pl_temp_c": round(pl_temp, 1),
            "alps_temp_c": round(float(alps.get("avg_temp_c", 2.0)), 1),
            "heating_load_gw": round(heating_gw, 1),
            "cooling_load_gw": round(cooling_gw, 1),
            "nuclear_thermal_derate_gw": fr_derate_gw,
        },
        "regions": regions,
    }


def _offer_price(border: dict[str, Any], gas_base: float, coal_base: float) -> float:
    kind, val = border["offer"]
    if kind == "gas":
        return gas_base * float(val)
    if kind == "gas+":
        return gas_base + float(val)
    return coal_base + float(val)


def build_supply_stack(
    conditions: dict[str, Any], effective_avail: dict[str, float]
) -> tuple[float, list[dict[str, Any]]]:
    """Return (must_run_coal_gw, merit-order stack sorted by marginal cost)."""
    gas_base = float(conditions["gas_price_base_eur"])
    coal_base = float(conditions["coal_price_base_eur"])
    must_run = min(float(conditions["coal_must_run_gw"]), effective_avail["coal"])

    stack: list[dict[str, Any]] = []
    for pid in ("solar", "wind", "nuclear", "hydro"):
        stack.append({"unit": pid, "plant": pid, "cost": float(PLANT_BY_ID[pid]["marginal_cost_eur"]), "cap": effective_avail[pid]})
    for name, frac, mult in GAS_BLOCKS:
        stack.append({"unit": "gas", "block": name, "plant": "gas", "cost": round(gas_base * mult, 1), "cap": effective_avail["gas"] * frac})
    coal_room = max(0.0, effective_avail["coal"] - must_run)
    for name, size, mult in COAL_FLEX_BLOCKS:
        take = min(size, coal_room)
        coal_room -= take
        stack.append({"unit": "coal", "block": name, "plant": "coal", "cost": round(coal_base * mult, 1), "cap": take})
    for code, border in DE_BORDERS.items():
        stack.append({
            "unit": f"import_{code.lower()}",
            "border": code,
            "cost": round(_offer_price(border, gas_base, coal_base), 1),
            "cap": float(conditions["import_caps_by_border"].get(code, 0.0)),
        })
    stack = [u for u in stack if u["cap"] > 1e-6]
    stack.sort(key=lambda u: u["cost"])
    return must_run, stack


def _solve_merit_order(
    conditions: dict[str, Any],
    controls: dict[str, dict[str, Any]],
    baseline_dispatch_gw: dict[str, float] | None = None,
) -> dict[str, Any]:
    demand_gw = float(conditions["demand_gw"])
    base_avail = conditions["available_gw"]
    import_caps = conditions["import_caps_by_border"]
    max_net_import_gw = round(sum(import_caps.values()), 2)
    max_net_export_gw = DE_TOTAL_IMPORT_NTC_GW

    # Effective available domestic capacity per plant after user sliders & breaker toggles
    effective_avail: dict[str, float] = {}
    for pid in ("solar", "wind", "nuclear", "hydro", "gas", "coal"):
        base_cap = float(base_avail[pid])
        if pid in controls:
            ctrl = controls[pid]
            if not ctrl["online"]:
                effective_avail[pid] = 0.0
            else:
                cap_limit = float(PLANT_BY_ID[pid]["max_fleet_gw"])
                effective_avail[pid] = round(_clamp(base_cap * (ctrl["scale"] / 100.0), 0.0, cap_limit), 2)
        else:
            effective_avail[pid] = round(base_cap, 2)

    # -----------------------------------------------------------------------
    # Simplified merit-order dispatch
    #   1. Must-run lignite floor (10 GW) runs regardless of price.
    #   2. Every other unit -- renewables, nuclear, hydro, gas CCGT/OCGT blocks, coal
    #      blocks and 9 border import offers -- is sorted by marginal cost and
    #      dispatched cheapest-first until German demand is met.
    #   3. Neighbours bid for German surplus at `export_bid` (their avoided cost). If
    #      domestic supply cheaper than that bid exceeds demand, it is exported up to
    #      the export NTC; beyond that it is backed off / curtailed.
    #   4. Price = marginal cost of the last unit needed (or the neighbours' bid when
    #      exports are uncongested); scarcity pricing on top when load is unserved.
    # -----------------------------------------------------------------------
    gas_base = float(conditions["gas_price_base_eur"])
    coal_base = float(conditions["coal_price_base_eur"])
    export_bid = round(EXPORT_BID_GAS_FRACTION * gas_base, 1)
    must_run, stack = build_supply_stack(conditions, effective_avail)

    dispatched: dict[str, float] = {pid: 0.0 for pid in ("solar", "wind", "nuclear", "hydro", "gas", "coal")}
    imports: dict[str, float] = {code: 0.0 for code in DE_BORDERS}
    block_max_cost: dict[str, float] = {}
    dispatched["coal"] = must_run

    def _take(unit: dict[str, Any], gw: float) -> None:
        if gw <= 0.0:
            return
        unit["used"] = unit.get("used", 0.0) + gw
        if "border" in unit:
            imports[unit["border"]] += gw
        else:
            dispatched[unit["plant"]] += gw
            block_max_cost[unit["plant"]] = max(block_max_cost.get(unit["plant"], 0.0), unit["cost"])

    remaining = demand_gw - must_run
    marginal_unit = "coal"
    marginal_cost = coal_base
    for unit in stack:
        if remaining <= 1e-9:
            break
        take = min(unit["cap"], remaining)
        _take(unit, take)
        remaining -= take
        marginal_unit = unit["unit"]
        marginal_cost = unit["cost"]
    unserved_load_gw = round(max(0.0, remaining), 2)

    # Export phase: domestic supply cheaper than the neighbours' bid flows out
    exported = max(0.0, -remaining)  # must-run alone above demand (edge case)
    export_congested = False
    if unserved_load_gw <= 0.0:
        for unit in stack:
            if "border" in unit or unit["cost"] >= export_bid:
                continue
            leftover = unit["cap"] - unit.get("used", 0.0)
            if leftover <= 1e-9:
                continue
            room = max_net_export_gw - exported
            if room <= 1e-9:
                export_congested = True
                break
            take = min(leftover, room)
            _take(unit, take)
            exported += take
            marginal_unit = unit["unit"]
            marginal_cost = max(marginal_cost, unit["cost"])
            if take < leftover - 1e-9:
                export_congested = True
                break
        exported = round(exported, 2)

    if unserved_load_gw > 0.0:
        clearing_price = marginal_cost + SCARCITY_BASE_EUR + SCARCITY_PER_GW_EUR * unserved_load_gw
    elif exported > 0.0 and not export_congested:
        # Germany's price couples to its neighbours' bid for its surplus
        clearing_price = export_bid
        marginal_unit = "export_coupling"
    elif exported <= 0.0 and marginal_cost < export_bid:
        # Demand met exactly with cheap supply and spare export room -> neighbours' bid sets price
        clearing_price = export_bid
        marginal_unit = "export_coupling"
    else:
        clearing_price = marginal_cost

    curtailed_gw = round(
        max(0.0, (effective_avail["wind"] + effective_avail["solar"]) - (dispatched["wind"] + dispatched["solar"])),
        2,
    )

    # Exports are shared across borders pro rata to NTC
    exports_by_border = {
        code: (exported * b["ntc"] / max_net_export_gw if max_net_export_gw > 0 else 0.0)
        for code, b in DE_BORDERS.items()
    }
    net_by_flow: dict[str, float] = {"de_fr": 0.0, "de_no": 0.0, "de_pl": 0.0, "de_other": 0.0}
    for code, b in DE_BORDERS.items():
        net_by_flow[b["flow_id"]] += imports[code] - exports_by_border[code]
    fr_to_de = round(net_by_flow["de_fr"], 2)
    no_to_de = round(net_by_flow["de_no"], 2)
    pl_to_de = round(net_by_flow["de_pl"], 2)
    other_to_de = round(net_by_flow["de_other"], 2)

    for pid in dispatched:
        dispatched[pid] = round(dispatched[pid], 2)
    domestic_supply_gw = round(sum(dispatched.values()), 2)
    de_net_import_gw = round(fr_to_de + no_to_de + pl_to_de + other_to_de, 2)

    # Close rounding residue so domestic + net import + unserved == demand exactly
    balance_residual = round(demand_gw - (domestic_supply_gw + de_net_import_gw + unserved_load_gw), 2)
    if abs(balance_residual) > 0.001:
        if unserved_load_gw > 0.0:
            unserved_load_gw = round(max(0.0, unserved_load_gw + balance_residual), 2)
        else:
            other_to_de = round(other_to_de + balance_residual, 2)
            de_net_import_gw = round(fr_to_de + no_to_de + pl_to_de + other_to_de, 2)

    total_served_gw = round(domestic_supply_gw + de_net_import_gw, 2)

    # Reserve margin = online domestic capacity + offered import capacity - demand
    total_domestic_avail_gw = round(sum(effective_avail.values()), 2)
    total_system_capacity_gw = round(total_domestic_avail_gw + max_net_import_gw, 2)
    reserve_margin_gw = round(total_system_capacity_gw - demand_gw, 1)
    reserve_margin_pct = round((reserve_margin_gw / max(demand_gw, 1.0)) * 100.0, 1)

    # Mild scarcity adder as the margin gets thin (monotone in supply removed)
    if unserved_load_gw <= 0.0 and reserve_margin_gw < 5.0:
        clearing_price += (5.0 - reserve_margin_gw) * 20.0
    clearing_price = round(_clamp(clearing_price, 0.0, PRICE_CAP_EUR), 1)

    # -----------------------------------------------------------------------
    # Carbon Intensity (gCO2/kWh) of German generation + imports
    # -----------------------------------------------------------------------
    import_g = sum(imports[c] * float(DE_BORDERS[c]["carbon"]) for c in DE_BORDERS)
    domestic_g = sum(
        dispatched[pid] * float(PLANT_BY_ID[pid]["emissions_g_kwh"])
        for pid in ("solar", "wind", "nuclear", "hydro", "gas", "coal")
    )
    served_for_carbon = max(0.1, domestic_supply_gw + sum(imports.values()))
    carbon_intensity = round((domestic_g + import_g) / served_for_carbon, 1)
    co2_tonnes_per_hour = int(round(total_served_gw * carbon_intensity))

    # -----------------------------------------------------------------------
    # Grid frequency: driven by generation *output* actually lost (what was running
    # in the baseline but can no longer run) and by unmet demand -- not by idle
    # capacity being switched off.
    # -----------------------------------------------------------------------
    lost_gw = 0.0
    if baseline_dispatch_gw is not None:
        lost_gw = sum(
            max(0.0, float(baseline_dispatch_gw.get(pid, 0.0)) - effective_avail[pid]) for pid in CONTROLLABLE_PLANTS
        )
    lost_gw = round(lost_gw, 2)

    if unserved_load_gw > 0.0:
        steady_drop = min(0.65, 0.42 + unserved_load_gw * 0.015)
        nadir_drop = min(0.85, steady_drop + 0.14 + lost_gw * 0.005)
        frequency_hz = round(50.00 - steady_drop, 2)
        frequency_nadir_hz = round(50.00 - nadir_drop, 2)
    elif lost_gw > 0.8:
        # Sudden loss of running output: primary-reserve dip, then settles
        nadir_drop = min(0.38, 0.06 + lost_gw * 0.018 + max(0.0, 10.0 - reserve_margin_gw) * 0.008)
        steady_drop = round(nadir_drop * 0.48, 3)
        frequency_nadir_hz = round(50.00 - nadir_drop, 2)
        frequency_hz = round(50.00 - steady_drop, 2)
    elif reserve_margin_gw < 4.0:
        frequency_hz = round(50.00 - (4.0 - reserve_margin_gw) * 0.025, 2)
        frequency_nadir_hz = round(frequency_hz - 0.05, 2)
    elif de_net_import_gw < -2.5:
        frequency_hz = round(min(50.04, 50.00 + abs(de_net_import_gw) * 0.005), 2)
        frequency_nadir_hz = frequency_hz
    else:
        frequency_hz = 50.00
        frequency_nadir_hz = 50.00

    # -----------------------------------------------------------------------
    # Strictly Consistent Reserve Margin <-> Status Badge Mapping
    # -----------------------------------------------------------------------
    if unserved_load_gw > 0.0 or reserve_margin_gw < 0.0:
        stress_level = "critical"
        stress_label = "Grid Deficit / Blackout Risk"
    elif reserve_margin_gw < 4.0:
        stress_level = "strained"
        stress_label = "High Stress"
    elif reserve_margin_gw < 12.0:
        stress_level = "elevated"
        stress_label = "Tight Margin"
    else:
        stress_level = "balanced"
        stress_label = "Stable"

    # Build per-plant telemetry
    plants_out: dict[str, dict[str, Any]] = {}
    for spec in PLANT_SPECS:
        pid = spec["id"]
        avail = effective_avail[pid]
        disp = dispatched[pid]
        base_cap = round(float(base_avail[pid]), 1)
        util_pct = round((disp / avail) * 100.0, 1) if avail > 0.01 else 0.0
        share_pct = round((disp / max(demand_gw, 0.01)) * 100.0, 1)
        ctrl = controls.get(pid, {"scale": 100, "online": True})
        marg_cost = spec["marginal_cost_eur"]
        if pid == "gas":
            marg_cost = block_max_cost.get("gas", gas_base)
        elif pid == "coal":
            marg_cost = block_max_cost.get("coal", coal_base)
        plants_out[pid] = {
            "id": pid,
            "name": spec["name"],
            "short_name": spec["short_name"],
            "subtitle": spec["subtitle"],
            "color": spec["color"],
            "controllable": spec["controllable"],
            "online": ctrl["online"],
            "scale": ctrl["scale"],
            "base_available_gw": base_cap,
            "available_gw": round(avail, 1),
            "dispatched_gw": round(disp, 1),
            "utilization_pct": util_pct,
            "share_pct": share_pct,
            "marginal_cost_eur": marg_cost,
            "emissions_g_kwh": spec["emissions_g_kwh"],
            "is_marginal": pid == marginal_unit and disp > 0.0,
        }

    # -----------------------------------------------------------------------
    # 5 Physical Cross-Border Interconnector Flows (Realistic ENTSO-E Caps)
    # -----------------------------------------------------------------------
    ws = conditions["weather_summary"]
    flows_raw: list[tuple[str, str, str, float, float]] = []

    # 1. Germany <-> France (max 3.5 GW)
    if fr_to_de >= 0:
        flows_raw.append(("de_fr", "France", "Germany", round(max(0.2, fr_to_de), 1) if fr_to_de > 0.05 else 0.0, INTERCONNECTOR_CAPS["de_fr"]))
    else:
        flows_raw.append(("de_fr", "Germany", "France", round(abs(fr_to_de), 1), INTERCONNECTOR_CAPS["de_fr"]))

    # 2. Germany <-> Norway NordLink (max 1.4 GW)
    if no_to_de >= 0:
        flows_raw.append(("de_no", "Norway", "Germany", round(no_to_de, 1), INTERCONNECTOR_CAPS["de_no"]))
    else:
        flows_raw.append(("de_no", "Germany", "Norway", round(abs(no_to_de), 1), INTERCONNECTOR_CAPS["de_no"]))

    # 3. Germany <-> Poland (max 2.0 GW)
    if pl_to_de >= 0:
        flows_raw.append(("de_pl", "Poland", "Germany", round(pl_to_de, 1), INTERCONNECTOR_CAPS["de_pl"]))
    else:
        flows_raw.append(("de_pl", "Germany", "Poland", round(abs(pl_to_de), 1), INTERCONNECTOR_CAPS["de_pl"]))

    # 4. Spain <-> France (max 2.8 GW): Spain supports France when FR exports heavily to DE or in July heatwave
    if fr_to_de >= 2.2 or ws["nuclear_thermal_derate_gw"] >= 0.8:
        es_fr_gw = round(_clamp(0.8 + fr_to_de * 0.45 + ws["nuclear_thermal_derate_gw"] * 0.4, 0.7, INTERCONNECTOR_CAPS["fr_es"]), 1)
        flows_raw.append(("fr_es", "Spain", "France", es_fr_gw, INTERCONNECTOR_CAPS["fr_es"]))
    else:
        fr_es_gw = round(_clamp(1.1 + max(0.0, -fr_to_de) * 0.35, 0.6, INTERCONNECTOR_CAPS["fr_es"]), 1)
        flows_raw.append(("fr_es", "France", "Spain", fr_es_gw, INTERCONNECTOR_CAPS["fr_es"]))

    # 5. France -> Italy (max 3.2 GW): ALWAYS France -> Italy (structural Alpine corridor!)
    fr_it_gw = round(
        _clamp(2.6 - ws["nuclear_thermal_derate_gw"] * 0.45 - max(0.0, fr_to_de - 2.5) * 0.3 + max(0.0, -fr_to_de) * 0.15, 1.4, INTERCONNECTOR_CAPS["fr_it"]),
        1,
    )
    flows_raw.append(("fr_it", "France", "Italy", fr_it_gw, INTERCONNECTOR_CAPS["fr_it"]))

    # 6. NL+BE+DK+CZ+AT+CH aggregated (shown in Germany's inspector, not drawn on the map)
    if other_to_de >= 0:
        flows_raw.append(("de_other", OTHER_NEIGHBOURS_LABEL, "Germany", round(other_to_de, 1), INTERCONNECTOR_CAPS["de_other"]))
    else:
        flows_raw.append(("de_other", "Germany", OTHER_NEIGHBOURS_LABEL, round(abs(other_to_de), 1), INTERCONNECTOR_CAPS["de_other"]))

    abbr = {
        "Germany": "DE", "France": "FR", "Poland": "PL", "Norway": "NO", "Spain": "ES", "Italy": "IT",
        OTHER_NEIGHBOURS_LABEL: "NL/BE/DK/CZ/AT/CH",
    }
    flows: list[dict[str, Any]] = []
    for fid, src, dst, gw, cap in flows_raw:
        util = round((gw / cap) * 100.0, 1) if cap > 0 else 0.0
        if (unserved_load_gw > 0.0 and dst == "Germany") or util >= 86.0:
            severity = "crimson"
        elif util >= 60.0 or (dst == "Germany" and stress_level in ("elevated", "strained")):
            severity = "amber"
        else:
            severity = "clean"
        flows.append(
            {
                "id": fid,
                "from": src,
                "to": dst,
                "gw": gw,
                "capacity_gw": cap,
                "utilization_pct": util,
                "severity": severity,
                "label": f"{abbr[src]}→{abbr[dst]} {gw:.1f} GW" if gw > 0.0 else f"{abbr[src]}↔{abbr[dst]} 0.0 GW",
            }
        )

    # Net country balances (positive = exporter, negative = importer)
    country_net: dict[str, float] = {c: 0.0 for c in ("Germany", "France", "Poland", "Norway", "Spain", "Italy")}
    for fl in flows:
        if fl["from"] in country_net:
            country_net[fl["from"]] += fl["gw"]
        if fl["to"] in country_net:
            country_net[fl["to"]] -= fl["gw"]
    # Keep Germany's exact conservation balance synced with de_net_import_gw
    country_net["Germany"] = -de_net_import_gw

    country_notes = {
        "Germany": (
            f"Demand {demand_gw:.1f} GW = Domestic {domestic_supply_gw:.1f} GW "
            f"{'+' if de_net_import_gw >= 0 else '-'} {abs(de_net_import_gw):.1f} GW "
            f"{'Import' if de_net_import_gw >= 0 else 'Export'}"
            + (f" + {unserved_load_gw:.1f} GW Unserved" if unserved_load_gw > 0 else "")
        ),
        "France": (
            f"Nuclear river-cooling derate -{ws['nuclear_thermal_derate_gw']:.1f} GW on FR→DE link"
            if ws["nuclear_thermal_derate_gw"] >= 0.5
            else "Nuclear baseload exporting to DE & Italy"
        ),
        "Norway": (
            "NordLink absorbing cheap German wind into hydro reservoirs"
            if no_to_de < -0.1
            else f"NordLink exporting {max(0.0, no_to_de):.1f} / {INTERCONNECTOR_CAPS['de_no']:.1f} GW fjord hydro"
        ),
        "Poland": (
            f"Emergency thermal support {pl_to_de:.1f} GW into DE"
            if pl_to_de > 0.1
            else ("Absorbing German wind surplus" if pl_to_de < -0.1 else "Balanced border interchange")
        ),
        "Spain": (
            "Exporting Iberian solar/CCGT north across Pyrenees"
            if any(f["id"] == "fr_es" and f["from"] == "Spain" for f in flows)
            else "Receiving French nuclear surplus across Pyrenees"
        ),
        "Italy": f"Structural Alpine importer ({fr_it_gw:.1f} GW via FR→IT)",
    }

    countries: dict[str, dict[str, Any]] = {}
    for cname, net_gw in country_net.items():
        net_r = round(net_gw, 1)
        if cname == "Germany" and stress_level in ("critical", "strained"):
            c_status = "stressed"
        elif net_r >= 0.4:
            c_status = "exporter"
        elif net_r <= -0.4:
            c_status = "importer"
        else:
            c_status = "balanced"
        countries[cname] = {
            "name": cname,
            "net_balance_gw": net_r,
            "status": c_status,
            "note": country_notes[cname],
        }

    return {
        "demand_gw": demand_gw,
        "domestic_supply_gw": domestic_supply_gw,
        "total_supply_gw": total_served_gw,
        "total_available_gw": total_system_capacity_gw,
        "total_domestic_available_gw": total_domestic_avail_gw,
        "unserved_load_gw": unserved_load_gw,
        "curtailed_gw": curtailed_gw,
        "lost_output_gw": lost_gw,
        "exported_gw": exported,
        "export_bid_eur_mwh": export_bid,
        "imports_by_border_gw": {c: round(v, 2) for c, v in imports.items()},
        "import_caps_by_border_gw": dict(import_caps),
        "reserve_margin_gw": reserve_margin_gw,
        "reserve_margin_pct": reserve_margin_pct,
        "clearing_price_eur_mwh": clearing_price,
        "marginal_unit": marginal_unit,
        "carbon_intensity_g_kwh": carbon_intensity,
        "co2_tonnes_per_hour": co2_tonnes_per_hour,
        "frequency_hz": frequency_hz,
        "frequency_nadir_hz": frequency_nadir_hz,
        "stress_level": stress_level,
        "stress_label": stress_label,
        "de_net_import_gw": de_net_import_gw,
        "max_net_import_gw": max_net_import_gw,
        "max_net_export_gw": max_net_export_gw,
        "plants": plants_out,
        "flows": flows,
        "countries": countries,
    }


def simulate_grid(
    scenario_id: str,
    raw_controls: dict[str, Any] | None = None,
    weather_regions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Run deterministic conservation-of-energy European Merit-Order simulation for
    both Scenario Baseline and User What-If controls in < 1 ms.
    """
    sc = get_scenario(scenario_id)
    conditions = derive_weather_conditions(sc["id"], weather_regions=weather_regions)
    base_ctrls = default_controls()
    sim_ctrls = normalize_controls(raw_controls)

    baseline = _solve_merit_order(conditions, base_ctrls, baseline_dispatch_gw=None)
    simulated = _solve_merit_order(
        conditions,
        sim_ctrls,
        baseline_dispatch_gw={pid: baseline["plants"][pid]["dispatched_gw"] for pid in CONTROLLABLE_PLANTS},
    )

    price_delta = round(simulated["clearing_price_eur_mwh"] - baseline["clearing_price_eur_mwh"], 1)
    carbon_delta = round(simulated["carbon_intensity_g_kwh"] - baseline["carbon_intensity_g_kwh"], 1)
    freq_delta = round(simulated["frequency_hz"] - baseline["frequency_hz"], 2)
    reserve_delta = round(simulated["reserve_margin_gw"] - baseline["reserve_margin_gw"], 1)
    coal_delta = round(
        simulated["plants"]["coal"]["dispatched_gw"] - baseline["plants"]["coal"]["dispatched_gw"], 1
    )
    import_delta = round(simulated["de_net_import_gw"] - baseline["de_net_import_gw"], 1)

    offline_list = [PLANT_BY_ID[pid]["short_name"] for pid, c in sim_ctrls.items() if not c["online"]]
    scaled_list = [
        f"{PLANT_BY_ID[pid]['short_name']} {c['scale']}%"
        for pid, c in sim_ctrls.items()
        if c["online"] and c["scale"] != 100
    ]
    if not offline_list and not scaled_list:
        headline = f"{sc['name']} baseline — click any power plant to shut it down or stack shocks below."
    else:
        causes = []
        if offline_list:
            causes.append(f"{', '.join(offline_list)} OFFLINE")
        if scaled_list:
            causes.append(", ".join(scaled_list))
        cause_str = " · ".join(causes)
        if simulated["unserved_load_gw"] > 0:
            headline = (
                f"DEFICIT ({cause_str}): {simulated['unserved_load_gw']:.1f} GW unserved load, "
                f"nadir {simulated['frequency_nadir_hz']:.2f} Hz → {simulated['frequency_hz']:.2f} Hz, "
                f"price {price_delta:+.0f} €/MWh."
            )
        else:
            headline = (
                f"What-If ({cause_str}): Price {price_delta:+.1f} €/MWh, "
                f"Carbon {carbon_delta:+.0f} gCO₂/kWh, DE net imports {import_delta:+.1f} GW."
            )

    return {
        "scenario_id": sc["id"],
        "scenario_name": sc["name"],
        "date": sc["date"],
        "controls": sim_ctrls,
        "weather_summary": conditions["weather_summary"],
        "baseline": baseline,
        "simulated": simulated,
        "deltas": {
            "price_eur_mwh": price_delta,
            "carbon_g_kwh": carbon_delta,
            "frequency_hz": freq_delta,
            "reserve_gw": reserve_delta,
            "coal_gw": coal_delta,
            "de_net_import_gw": import_delta,
            "headline": headline,
        },
        "mix_summary": {
            "baseline_gw": {
                pid: round(baseline["plants"][pid]["dispatched_gw"], 1)
                for pid in ("wind", "solar", "nuclear", "hydro", "gas", "coal")
            },
            "simulated_gw": {
                pid: round(simulated["plants"][pid]["dispatched_gw"], 1)
                for pid in ("wind", "solar", "nuclear", "hydro", "gas", "coal")
            },
        },
    }

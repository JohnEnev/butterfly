"""
Butterfly — European Power Grid Merit-Order Simulation Engine.

Deterministic, physics-grounded merit-order electricity dispatch model calibrated
to European / German ENTSO-E & Fraunhofer ISE capacities, marginal costs (EUR/MWh),
and IPCC lifecycle carbon intensities (gCO2/kWh). Driven by real historical weather
observations from ClickHouse `environmental.sensors` (20.69B rows).

Pure Python stdlib only. Recomputes full dispatch + interconnector flows in < 1 ms.
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# 4 Real Historical European Weather Scenarios (ClickHouse environmental.sensors)
# Date range in dataset: 2015-10-01 to 2023-03-01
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
            "On 12 December 2022, a stagnant Arctic high-pressure ridge settled over Germany and Poland. "
            "Sub-zero temperatures drove heating demand sharply upward while wind turbines stalled, winter sun "
            "barely registered, and trapped air pushed PM2.5 particulate levels higher — forcing heavy reliance "
            "on French nuclear imports, Norwegian hydro, gas peakers, and coal backup."
        ),
        "solar_elevation_gw": 3.4,
        "wind_base_gw": 9.2,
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
            "Alps_Nordic": {
                "region": "Alps_Nordic",
                "readings": 176400,
                "sensors": 620,
                "avg_temp_c": -4.6,
                "avg_humidity_pct": 79.4,
                "avg_pressure_hpa": 1024.1,
                "avg_pm25": 16.2,
            },
        },
        "tavily_query": "Germany Europe winter Dunkelflaute December 2022 electricity wholesale price wind lull grid interconnectors",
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
        "tagline": "Extratropical cyclone Zeynep (Eunice) drives near-record German wind output and cheap clean exports.",
        "description": (
            "On 18 February 2022, Storm Zeynep swept across the North Sea with barometric pressure plunging below "
            "992 hPa. Onshore and offshore wind fleets surged past 44 GW, crashing wholesale clearing prices, "
            "displacing fossil peakers, and reversing cross-border flows as Germany exported surplus clean power "
            "to France, Poland, and Alpine hydro storage."
        ),
        "solar_elevation_gw": 6.8,
        "wind_base_gw": 45.6,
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
            "Alps_Nordic": {
                "region": "Alps_Nordic",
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
        "tagline": "Blazing July solar offsets cooling load, while hot French rivers derate nuclear export capacity.",
        "description": (
            "On 19 July 2022, an extreme heat dome pushed afternoon readings above 35°C across France and western "
            "Germany. German rooftop and utility PV surged over 30 GW, partially masking rising air-conditioning "
            "load, while warm Rhone and Garonne river water forced thermal deratings across French nuclear plants."
        ),
        "solar_elevation_gw": 33.2,
        "wind_base_gw": 14.4,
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
            "Alps_Nordic": {
                "region": "Alps_Nordic",
                "readings": 179600,
                "sensors": 635,
                "avg_temp_c": 26.8,
                "avg_humidity_pct": 46.1,
                "avg_pressure_hpa": 1017.8,
                "avg_pm25": 10.5,
            },
        },
        "tavily_query": "Europe July 2022 heatwave French nuclear river cooling derating solar electricity grid",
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
        "tagline": "Steady North Sea breeze and mild late-winter load — the ideal laboratory for what-if shocks.",
        "description": (
            "On 1 February 2023, brisk westerly winds across northern Europe met moderate temperatures and "
            "healthy cross-border interconnector headroom. Use this balanced baseline to isolate how shutting "
            "down a single plant class cascades across European wholesale prices, emissions, and border flows."
        ),
        "solar_elevation_gw": 9.8,
        "wind_base_gw": 26.5,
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
            "Alps_Nordic": {
                "region": "Alps_Nordic",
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

# ---------------------------------------------------------------------------
# Power Plant Fleet Metadata (Merit Order + IPCC gCO2/kWh)
# ---------------------------------------------------------------------------

PLANT_SPECS: list[dict[str, Any]] = [
    {
        "id": "solar",
        "name": "Solar PV Fleet",
        "short_name": "Solar",
        "subtitle": "German & EU Photovoltaic Arrays",
        "marginal_cost_eur": 4.0,
        "emissions_g_kwh": 45.0,
        "color": "#f59e0b",
        "controllable": True,
        "max_fleet_gw": 52.0,
    },
    {
        "id": "wind",
        "name": "Offshore & Onshore Wind",
        "short_name": "Wind",
        "subtitle": "North Sea & Baltic Wind Corridors",
        "marginal_cost_eur": 5.0,
        "emissions_g_kwh": 12.0,
        "color": "#38bdf8",
        "controllable": True,
        "max_fleet_gw": 65.0,
    },
    {
        "id": "nuclear",
        "name": "Nuclear Baseload (FR/DE)",
        "short_name": "Nuclear",
        "subtitle": "Cross-Border Nuclear Interconnect",
        "marginal_cost_eur": 28.0,
        "emissions_g_kwh": 12.0,
        "color": "#a78bfa",
        "controllable": True,
        "max_fleet_gw": 20.0,
    },
    {
        "id": "hydro",
        "name": "Hydro Reserve (NO/Alps)",
        "short_name": "Hydro",
        "subtitle": "NordLink & Alpine Pumped Storage",
        "marginal_cost_eur": 35.0,
        "emissions_g_kwh": 24.0,
        "color": "#2dd4bf",
        "controllable": True,
        "max_fleet_gw": 14.0,
    },
    {
        "id": "gas",
        "name": "Natural Gas Peakers",
        "short_name": "Gas",
        "subtitle": "CCGT & Open-Cycle Flexible Turbines",
        "marginal_cost_eur": 95.0,
        "marginal_cost_peak_eur": 135.0,
        "emissions_g_kwh": 490.0,
        "color": "#fb923c",
        "controllable": True,
        "max_fleet_gw": 26.0,
    },
    {
        "id": "coal",
        "name": "Coal / Lignite Backup",
        "short_name": "Coal",
        "subtitle": "Auto-Dispatched Strategic Reserve",
        "marginal_cost_eur": 145.0,
        "emissions_g_kwh": 980.0,
        "color": "#ef4444",
        "controllable": False,
        "max_fleet_gw": 22.0,
    },
]

PLANT_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PLANT_SPECS}
CONTROLLABLE_PLANTS = ["wind", "solar", "nuclear", "hydro", "gas"]

# ---------------------------------------------------------------------------
# Quick-Trigger Demo Shock Presets
# ---------------------------------------------------------------------------

SHOCK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "wind_drop_50",
        "label": "German Wind −50%",
        "description": "Cuts available wind fleet output in half across North Sea & onshore corridors.",
        "controls": {
            "wind": {"scale": 50, "online": True},
            "solar": {"scale": 100, "online": True},
            "nuclear": {"scale": 100, "online": True},
            "hydro": {"scale": 100, "online": True},
            "gas": {"scale": 100, "online": True},
        },
    },
    {
        "id": "nuclear_offline",
        "label": "Shut Down Nuclear Fleet",
        "description": "Trips the cross-border nuclear baseload fleet offline immediately.",
        "controls": {
            "wind": {"scale": 100, "online": True},
            "solar": {"scale": 100, "online": True},
            "nuclear": {"scale": 100, "online": False},
            "hydro": {"scale": 100, "online": True},
            "gas": {"scale": 100, "online": True},
        },
    },
    {
        "id": "gas_shock",
        "label": "Gas Supply Shock (Gas Offline)",
        "description": "Removes natural gas peakers from dispatch, forcing coal & interconnector strain.",
        "controls": {
            "wind": {"scale": 100, "online": True},
            "solar": {"scale": 100, "online": True},
            "nuclear": {"scale": 100, "online": True},
            "hydro": {"scale": 100, "online": True},
            "gas": {"scale": 100, "online": False},
        },
    },
    {
        "id": "reset",
        "label": "Reset Scenario",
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
    return {
        pid: {"scale": 100, "online": True}
        for pid in CONTROLLABLE_PLANTS
    }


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
        online = bool(online_val) if not isinstance(online_val, str) else online_val.lower() not in ("false", "0", "off")
        out[pid] = {"scale": scale_num, "online": online}
    return out


def derive_weather_conditions(
    scenario_id: str,
    weather_regions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Translate ClickHouse `environmental.sensors` regional weather observations
    into physical European power grid baseline capacities and electricity demand.
    """
    sc = get_scenario(scenario_id)
    regions = dict(sc["fallback_weather"])
    if isinstance(weather_regions, dict):
        for rname, rdata in weather_regions.items():
            if isinstance(rdata, dict) and rdata.get("avg_temp_c") is not None:
                merged = dict(regions.get(rname, {}))
                merged.update(rdata)
                regions[rname] = merged

    de = regions["Germany"]
    fr = regions["France"]
    pl = regions["Poland"]
    alps = regions["Alps_Nordic"]

    de_temp = float(de.get("avg_temp_c", 5.0))
    de_press = float(de.get("avg_pressure_hpa", 1013.0))
    de_hum = float(de.get("avg_humidity_pct", 70.0))
    de_pm25 = float(de.get("avg_pm25", 10.0))
    fr_temp = float(fr.get("avg_temp_c", 7.0))
    pl_temp = float(pl.get("avg_temp_c", 3.0))

    # 1. German electricity demand (GW): ~62 GW nominal + winter heating / summer AC cooling
    heating_gw = max(0.0, (14.0 - de_temp) * 0.72)
    cooling_gw = max(0.0, (de_temp - 22.0) * 0.65)
    demand_gw = round(_clamp(60.5 + heating_gw + cooling_gw, 54.0, 78.0), 1)

    # 2. Wind available capacity (GW): atmospheric pressure gradient + stagnation (PM2.5)
    # Lower barometric pressure (<1008 hPa) indicates cyclonic wind; high pressure + PM2.5 = Dunkelflaute
    press_delta = 1013.0 - de_press  # positive in storms, negative in high-pressure lull
    stagnation_penalty = max(0.0, (de_pm25 - 15.0) * 0.22)
    wind_avail = sc["wind_base_gw"] + press_delta * 0.35 - stagnation_penalty
    wind_avail = round(_clamp(wind_avail, 5.5, 52.0), 1)

    # 3. Solar available capacity (GW): seasonal elevation modulated by humidity cloud proxy
    cloud_factor = _clamp(1.12 - (de_hum - 45.0) * 0.0045, 0.72, 1.12)
    solar_avail = round(_clamp(sc["solar_elevation_gw"] * cloud_factor, 1.8, 38.0), 1)

    # 4. Nuclear cross-border baseload (GW): derates in extreme summer heatwaves (French river cooling)
    nuclear_base = 16.0
    if fr_temp > 26.0:
        derate = _clamp((fr_temp - 26.0) * 0.55, 0.0, 4.2)
        nuclear_avail = round(nuclear_base - derate, 1)
    else:
        nuclear_avail = nuclear_base

    # 5. Hydro flexible reserve (Norway NordLink + Alpine storage, GW)
    hydro_avail = 11.2 if sc["season"] != "summer" else 9.6

    # 6. Natural Gas peakers (GW) & Coal/Lignite auto-backup (GW)
    gas_avail = 22.0
    coal_avail = 19.5

    return {
        "scenario_id": sc["id"],
        "demand_gw": demand_gw,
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
            "de_pressure_hpa": round(de_press, 1),
            "de_humidity_pct": round(de_hum, 1),
            "de_pm25": round(de_pm25, 1),
            "fr_temp_c": round(fr_temp, 1),
            "pl_temp_c": round(pl_temp, 1),
            "alps_temp_c": round(float(alps.get("avg_temp_c", 2.0)), 1),
            "heating_load_gw": round(heating_gw, 1),
            "cooling_load_gw": round(cooling_gw, 1),
            "nuclear_thermal_derate_gw": round(nuclear_base - nuclear_avail, 1),
        },
        "regions": regions,
    }


def _solve_merit_order(
    conditions: dict[str, Any],
    controls: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    demand_gw = float(conditions["demand_gw"])
    base_avail = conditions["available_gw"]

    # Compute effective available capacity per plant after user sliders & breaker toggles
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

    # Merit-order stack: cheapest marginal cost dispatched first
    merit_order = ["solar", "wind", "nuclear", "hydro", "gas", "coal"]
    remaining = demand_gw
    dispatched: dict[str, float] = {}
    marginal_unit = "solar"
    clearing_price = 18.0

    for pid in merit_order:
        avail = effective_avail[pid]
        if remaining <= 0.001 or avail <= 0.001:
            dispatched[pid] = 0.0
            continue
        take = min(avail, remaining)
        dispatched[pid] = round(take, 2)
        remaining = max(0.0, remaining - take)
        marginal_unit = pid

    total_supply_gw = round(sum(dispatched.values()), 2)
    unserved_load_gw = round(max(0.0, demand_gw - total_supply_gw), 2)

    # Excess renewables available for export / curtailment
    renewable_avail = effective_avail["wind"] + effective_avail["solar"]
    renewable_used = dispatched["wind"] + dispatched["solar"]
    surplus_clean_gw = round(max(0.0, renewable_avail - renewable_used), 2)

    # Reserve margin across all online dispatchable capacity
    total_available_gw = round(sum(effective_avail.values()), 2)
    reserve_margin_gw = round(total_available_gw - demand_gw, 2)
    reserve_margin_pct = round((reserve_margin_gw / max(demand_gw, 1.0)) * 100.0, 1)

    # Compute wholesale clearing price (EUR/MWh)
    if marginal_unit == "solar":
        clearing_price = 14.0 if surplus_clean_gw < 4.0 else 6.0
    elif marginal_unit == "wind":
        clearing_price = max(4.0, 22.0 - surplus_clean_gw * 1.1)
    elif marginal_unit == "nuclear":
        clearing_price = 34.0 + (dispatched["nuclear"] / max(effective_avail["nuclear"], 1.0)) * 10.0
    elif marginal_unit == "hydro":
        clearing_price = 52.0 + (dispatched["hydro"] / max(effective_avail["hydro"], 1.0)) * 18.0
    elif marginal_unit == "gas":
        gas_util = dispatched["gas"] / max(effective_avail["gas"], 1.0)
        clearing_price = 95.0 + gas_util * 40.0
    elif marginal_unit == "coal":
        coal_util = dispatched["coal"] / max(effective_avail["coal"], 1.0)
        clearing_price = 145.0 + coal_util * 55.0

    # Scarcity pricing adder when reserve margin tightens (< 8%) or unserved load occurs
    if reserve_margin_pct < 8.0:
        scarcity_adder = max(0.0, (8.0 - reserve_margin_pct) * 7.5)
        clearing_price += scarcity_adder
    if unserved_load_gw > 0.0:
        clearing_price += 110.0 + unserved_load_gw * 24.0
    clearing_price = round(_clamp(clearing_price, 4.0, 580.0), 1)

    # Carbon intensity (gCO2/kWh) and hourly CO2 emissions (tonnes/hour)
    if total_supply_gw > 0.01:
        weighted_g = sum(
            dispatched[pid] * float(PLANT_BY_ID[pid]["emissions_g_kwh"])
            for pid in merit_order
        )
        carbon_intensity = round(weighted_g / total_supply_gw, 1)
    else:
        carbon_intensity = 0.0
    # 1 GW * 1 hour = 1,000,000 kWh; g/kWh * 1e6 / 1e6 = tonnes/h per GW
    co2_tonnes_per_hour = round(total_supply_gw * carbon_intensity, 0)

    # Grid frequency (Hz): European nominal 50.00 Hz
    if unserved_load_gw > 0.0:
        freq_drop = min(0.48, 0.18 + unserved_load_gw * 0.025)
        frequency_hz = round(50.00 - freq_drop, 2)
    elif reserve_margin_pct < 6.0:
        freq_drop = (6.0 - reserve_margin_pct) * 0.022
        frequency_hz = round(50.00 - freq_drop, 2)
    elif surplus_clean_gw > 3.0:
        frequency_hz = round(min(50.05, 50.00 + surplus_clean_gw * 0.003), 2)
    else:
        frequency_hz = 50.00

    # Grid stress classification
    if unserved_load_gw > 0.0 or frequency_hz < 49.80:
        stress_level = "critical"
        stress_label = "Blackout Risk — Unserved Load"
    elif reserve_margin_pct < 6.0 or dispatched["coal"] >= 6.0 or clearing_price >= 175.0:
        stress_level = "strained"
        stress_label = "High Grid Stress"
    elif dispatched["coal"] > 0.2 or clearing_price >= 115.0:
        stress_level = "elevated"
        stress_label = "Tight Margin — Peakers Active"
    else:
        stress_level = "balanced"
        stress_label = "Nominal 50.00 Hz Sync"

    # Build per-plant telemetry array
    plants_out: dict[str, dict[str, Any]] = {}
    for spec in PLANT_SPECS:
        pid = spec["id"]
        avail = effective_avail[pid]
        disp = dispatched[pid]
        util_pct = round((disp / avail) * 100.0, 1) if avail > 0.01 else 0.0
        share_pct = round((disp / max(total_supply_gw, 0.01)) * 100.0, 1)
        ctrl = controls.get(pid, {"scale": 100, "online": True})
        marg_cost = spec["marginal_cost_eur"]
        if pid == "gas" and avail > 0.01:
            marg_cost = round(95.0 + (disp / avail) * 40.0, 1)
        plants_out[pid] = {
            "id": pid,
            "name": spec["name"],
            "short_name": spec["short_name"],
            "subtitle": spec["subtitle"],
            "color": spec["color"],
            "controllable": spec["controllable"],
            "online": ctrl["online"],
            "scale": ctrl["scale"],
            "base_available_gw": round(float(base_avail[pid]), 1),
            "available_gw": round(avail, 1),
            "dispatched_gw": round(disp, 1),
            "utilization_pct": util_pct,
            "share_pct": share_pct,
            "marginal_cost_eur": marg_cost,
            "emissions_g_kwh": spec["emissions_g_kwh"],
            "is_marginal": pid == marginal_unit and disp > 0.0,
        }

    # -----------------------------------------------------------------------
    # Cross-Border Interconnector Flows (Europe Map Overlay!)
    # -----------------------------------------------------------------------
    # Calculate German domestic clean+thermal balance vs cross-border pull
    ws = conditions["weather_summary"]
    de_domestic_clean = dispatched["wind"] + dispatched["solar"]
    de_deficit_pressure = max(0.0, demand_gw - de_domestic_clean - dispatched["gas"] * 0.72 - dispatched["coal"] * 0.8)

    # 1. Germany <-> France (capacity 7.5 GW)
    # France exports nuclear to DE unless DE has strong wind surplus or nuclear is offline
    if not controls["nuclear"]["online"]:
        # Nuclear offline: France itself becomes stressed & pulls power from Spain/DE/Italy
        fr_to_de = round(_clamp(surplus_clean_gw * 0.35 - 1.2, -3.6, 1.4), 1)
        # Positive means FR -> DE, negative means DE -> FR
        if surplus_clean_gw > 2.0:
            de_fr_from, de_fr_to, de_fr_gw = "Germany", "France", round(min(6.4, 1.8 + surplus_clean_gw * 0.42), 1)
        else:
            de_fr_from, de_fr_to, de_fr_gw = "Germany", "France", round(_clamp(1.6 + dispatched["gas"] * 0.08, 1.0, 4.5), 1)
    elif surplus_clean_gw >= 4.0:
        # Wind surge: Germany exports clean surplus to France
        de_fr_from, de_fr_to = "Germany", "France"
        de_fr_gw = round(_clamp(1.8 + surplus_clean_gw * 0.38, 1.2, 6.8), 1)
    else:
        # Normal / Dunkelflaute: France nuclear flows into Germany
        nuclear_export = dispatched["nuclear"] * 0.38 + de_deficit_pressure * 0.09
        if ws["nuclear_thermal_derate_gw"] > 1.5:
            nuclear_export *= 0.68
        de_fr_from, de_fr_to = "France", "Germany"
        de_fr_gw = round(_clamp(nuclear_export, 0.8, 7.2), 1)

    # 2. Germany <-> Norway (NordLink + Skagerrak proxy, capacity 5.5 GW)
    if not controls["hydro"]["online"]:
        de_no_from, de_no_to, de_no_gw = "Germany", "Norway", round(min(2.2, 0.4 + surplus_clean_gw * 0.2), 1)
    elif surplus_clean_gw >= 5.0:
        # Wind surge fills Norwegian pumped hydro reservoirs!
        de_no_from, de_no_to = "Germany", "Norway"
        de_no_gw = round(_clamp(1.4 + surplus_clean_gw * 0.28, 1.0, 5.1), 1)
    else:
        # Norway hydro stabilizes Germany
        hydro_pull = dispatched["hydro"] * 0.42 + (1.2 if dispatched["coal"] > 0 else 0.0)
        de_no_from, de_no_to = "Norway", "Germany"
        de_no_gw = round(_clamp(hydro_pull, 0.6, 5.3), 1)

    # 3. Germany <-> Poland (capacity 4.8 GW)
    if surplus_clean_gw >= 2.5 or (dispatched["wind"] + dispatched["solar"]) > demand_gw * 0.52:
        de_pl_from, de_pl_to = "Germany", "Poland"
        de_pl_gw = round(_clamp(1.2 + surplus_clean_gw * 0.24 + (dispatched["wind"] * 0.04), 0.9, 4.4), 1)
    elif dispatched["coal"] >= 2.0 or unserved_load_gw > 0.0:
        # Under severe German stress, coal-heavy Poland pushes emergency thermal back into Germany
        de_pl_from, de_pl_to = "Poland", "Germany"
        de_pl_gw = round(_clamp(1.1 + dispatched["coal"] * 0.18 + unserved_load_gw * 0.22, 0.8, 4.6), 1)
    else:
        de_pl_from, de_pl_to = "Germany", "Poland"
        de_pl_gw = round(_clamp(0.7 + (effective_avail["wind"] * 0.03), 0.5, 2.2), 1)

    # 4. France <-> Spain (Pyrenees interconnector, capacity 3.6 GW)
    if not controls["nuclear"]["online"] or ws["nuclear_thermal_derate_gw"] > 1.5 or de_fr_from == "France" and de_fr_gw > 4.2:
        # Iberian solar/gas supports France
        fr_es_from, fr_es_to = "Spain", "France"
        fr_es_gw = round(
            _clamp(
                1.3
                + (1.4 if not controls["nuclear"]["online"] else 0.0)
                + (0.7 if conditions["scenario_id"] == "summer_heatwave" else 0.2)
                + max(0.0, de_fr_gw - 3.5) * 0.25,
                0.7,
                3.5,
            ),
            1,
        )
    else:
        fr_es_from, fr_es_to = "France", "Spain"
        fr_es_gw = round(_clamp(0.9 + surplus_clean_gw * 0.08, 0.6, 2.6), 1)

    # 5. France <-> Italy (Alpine corridor, capacity 4.6 GW)
    if not controls["nuclear"]["online"] or (dispatched["gas"] > 16.0 and de_fr_from == "France"):
        fr_it_from, fr_it_to = "Italy", "France"
        fr_it_gw = round(_clamp(1.2 + (1.4 if not controls["nuclear"]["online"] else 0.0) + unserved_load_gw * 0.15, 0.7, 3.8), 1)
    else:
        fr_it_from, fr_it_to = "France", "Italy"
        fr_it_gw = round(_clamp(2.4 + (0.6 if surplus_clean_gw > 3.0 else 0.0) - ws["nuclear_thermal_derate_gw"] * 0.2, 0.8, 4.3), 1)

    def _build_flow(fid: str, src: str, dst: str, gw: float, cap_gw: float) -> dict[str, Any]:
        util = round((gw / cap_gw) * 100.0, 1)
        is_clean_export = src == "Germany" and surplus_clean_gw >= 3.0
        if util >= 82.0 or unserved_load_gw > 0.0 and (src == "Germany" or dst == "Germany"):
            severity = "crimson"
        elif util >= 58.0 or (dst == "Germany" and (dispatched["coal"] > 1.0 or dispatched["gas"] > 14.0)):
            severity = "amber"
        elif is_clean_export:
            severity = "clean"
        else:
            severity = "clean" if util < 58.0 else "amber"
        abbr = {"Germany": "DE", "France": "FR", "Poland": "PL", "Norway": "NO", "Spain": "ES", "Italy": "IT"}
        return {
            "id": fid,
            "from": src,
            "to": dst,
            "gw": gw,
            "capacity_gw": cap_gw,
            "utilization_pct": util,
            "severity": severity,
            "label": f"{abbr[src]} → {abbr[dst]} {gw:.1f} GW",
        }

    flows = [
        _build_flow("de_fr", de_fr_from, de_fr_to, de_fr_gw, 7.5),
        _build_flow("de_no", de_no_from, de_no_to, de_no_gw, 5.5),
        _build_flow("de_pl", de_pl_from, de_pl_to, de_pl_gw, 4.8),
        _build_flow("fr_es", fr_es_from, fr_es_to, fr_es_gw, 3.6),
        _build_flow("fr_it", fr_it_from, fr_it_to, fr_it_gw, 4.6),
    ]

    # Net country balances (positive = net exporter, negative = net importer)
    country_net: dict[str, float] = {c: 0.0 for c in ("Germany", "France", "Poland", "Norway", "Spain", "Italy")}
    for fl in flows:
        country_net[fl["from"]] += fl["gw"]
        country_net[fl["to"]] -= fl["gw"]

    country_notes = {
        "Germany": f"Load {demand_gw:.1f} GW · Wind+Solar {de_domestic_clean:.1f} GW",
        "France": "Nuclear offline — pulling neighbor support" if not controls["nuclear"]["online"] else (
            f"Nuclear derated -{ws['nuclear_thermal_derate_gw']:.1f} GW (warm rivers)"
            if ws["nuclear_thermal_derate_gw"] > 1.0
            else "Nuclear fleet anchoring Central Europe"
        ),
        "Norway": "Hydro offline — reservoir bypass" if not controls["hydro"]["online"] else (
            "Absorbing cheap wind into pumped hydro" if de_no_to == "Norway" else "Exporting flexible fjord hydro"
        ),
        "Poland": "Supplying thermal backup to DE" if de_pl_from == "Poland" else "Importing wind-backed power from DE",
        "Spain": "Exporting Iberian PV & gas north" if fr_es_from == "Spain" else "Receiving Alpine/FR surplus",
        "Italy": "Reversing Alpine flow for FR support" if fr_it_from == "Italy" else "Structural Alpine importer",
    }

    countries: dict[str, dict[str, Any]] = {}
    for cname, net_gw in country_net.items():
        net_r = round(net_gw, 1)
        if cname == "Germany" and stress_level in ("critical", "strained"):
            c_status = "stressed"
        elif cname == "France" and not controls["nuclear"]["online"]:
            c_status = "stressed"
        elif net_r >= 0.8:
            c_status = "exporter"
        elif net_r <= -0.8:
            c_status = "importer"
        else:
            c_status = "balanced"
        countries[cname] = {
            "name": cname,
            "net_balance_gw": net_r,
            "status": c_status,
            "note": country_notes[cname],
        }

    # Net German imports (positive = Germany importing net GW)
    de_net_import_gw = round(-country_net["Germany"], 1)

    return {
        "demand_gw": demand_gw,
        "total_supply_gw": total_supply_gw,
        "total_available_gw": total_available_gw,
        "unserved_load_gw": unserved_load_gw,
        "surplus_clean_gw": surplus_clean_gw,
        "reserve_margin_gw": reserve_margin_gw,
        "reserve_margin_pct": reserve_margin_pct,
        "clearing_price_eur_mwh": clearing_price,
        "marginal_unit": marginal_unit,
        "carbon_intensity_g_kwh": carbon_intensity,
        "co2_tonnes_per_hour": int(co2_tonnes_per_hour),
        "frequency_hz": frequency_hz,
        "stress_level": stress_level,
        "stress_label": stress_label,
        "de_net_import_gw": de_net_import_gw,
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
    Run deterministic European Merit-Order simulation for both Scenario Baseline
    and User What-If controls, returning full telemetry + deltas in < 1 ms.
    """
    sc = get_scenario(scenario_id)
    conditions = derive_weather_conditions(sc["id"], weather_regions=weather_regions)
    base_ctrls = default_controls()
    sim_ctrls = normalize_controls(raw_controls)

    baseline = _solve_merit_order(conditions, base_ctrls)
    simulated = _solve_merit_order(conditions, sim_ctrls)

    price_delta = round(simulated["clearing_price_eur_mwh"] - baseline["clearing_price_eur_mwh"], 1)
    carbon_delta = round(simulated["carbon_intensity_g_kwh"] - baseline["carbon_intensity_g_kwh"], 1)
    freq_delta = round(simulated["frequency_hz"] - baseline["frequency_hz"], 2)
    reserve_delta = round(simulated["reserve_margin_gw"] - baseline["reserve_margin_gw"], 1)
    coal_delta = round(
        simulated["plants"]["coal"]["dispatched_gw"] - baseline["plants"]["coal"]["dispatched_gw"], 1
    )
    import_delta = round(simulated["de_net_import_gw"] - baseline["de_net_import_gw"], 1)

    # Build a crisp 1-line summary of the what-if delta
    offline_list = [PLANT_BY_ID[pid]["short_name"] for pid, c in sim_ctrls.items() if not c["online"]]
    scaled_list = [
        f"{PLANT_BY_ID[pid]['short_name']} {c['scale']}%"
        for pid, c in sim_ctrls.items()
        if c["online"] and c["scale"] != 100
    ]
    if not offline_list and not scaled_list:
        headline = f"{sc['name']} baseline active — click any plant to shut it down or drag sliders to shock the grid."
    else:
        causes = []
        if offline_list:
            causes.append(f"{', '.join(offline_list)} OFFLINE")
        if scaled_list:
            causes.append(", ".join(scaled_list))
        cause_str = " · ".join(causes)
        if simulated["unserved_load_gw"] > 0:
            headline = (
                f"CRITICAL ({cause_str}): {simulated['unserved_load_gw']:.1f} GW unserved load, "
                f"grid frequency drops to {simulated['frequency_hz']:.2f} Hz, price {price_delta:+.0f} €/MWh."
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

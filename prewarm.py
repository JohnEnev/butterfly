"""
Butterfly Prewarm Script — populates local disk cache & Espresso SVG/PNG assets
for instant, rock-solid hackathon demos.

Prewarms (paced 1.5s apart):
  1. All 4 ClickHouse `environmental.sensors` weather scenarios
  2. All 6 core F13 Espresso SVGs (Europe map + 5 `photo: true` power plants)
  3. 1 sample Espresso stacked-bar Energy Mix chart (Dunkelflaute Baseline vs Wind -50%)
  4. Tavily real-world grid context for all 4 scenarios

Usage:
  python3 prewarm.py [--force] [--skip-espresso] [--skip-clickhouse] [--skip-tavily]
"""

from __future__ import annotations

import argparse
import sys
import time

from clickhouse_client import ClickHouseClient, LocalCache, load_dotenv
from espresso_client import CORE_ASSET_ORDER, EspressoClient
from simulation import SCENARIO_ORDER, simulate_grid
from tavily_client import TavilyClient


def main() -> int:
    parser = argparse.ArgumentParser(description="Prewarm Butterfly ClickHouse, Espresso, and Tavily caches.")
    parser.add_argument("--force", action="store_true", help="Force re-fetch even if already cached.")
    parser.add_argument("--skip-clickhouse", action="store_true", help="Skip ClickHouse weather queries.")
    parser.add_argument("--skip-espresso", action="store_true", help="Skip Espresso SVG/PNG generation.")
    parser.add_argument("--skip-tavily", action="store_true", help="Skip Tavily context lookups.")
    parser.add_argument("--pace", type=float, default=1.5, help="Seconds to pause between external API calls.")
    args = parser.parse_args()

    load_dotenv()
    cache = LocalCache()
    ch = ClickHouseClient(cache=cache, allow_network=True)
    esp = EspressoClient(cache=cache, allow_network=True, min_interval_s=args.pace)
    tav = TavilyClient(cache=cache, allow_network=True)

    failures = 0

    print("=== Butterfly Prewarm Pipeline ===")

    # 1. ClickHouse 20.69B-row environmental.sensors scenarios
    if not args.skip_clickhouse:
        print("\n[1/4] Prewarming ClickHouse `environmental.sensors` (4 European weather scenarios)...")
        for sid in SCENARIO_ORDER:
            res = ch.get_scenario_weather(sid, force_refresh=args.force)
            de = res["regions"].get("Germany", {})
            src = res["source"]
            if src in ("clickhouse", "cache"):
                print(
                    f"  OK  {sid:16s} | source={src:10s} | engine={res['server_ms']:6.1f} ms | "
                    f"rows={res['rows_read']:>10,d} | DE={de.get('avg_temp_c')}°C {de.get('avg_pressure_hpa')}hPa PM2.5={de.get('avg_pm25')}"
                )
            else:
                failures += 1
                print(f"  ERR {sid:16s} | fallback snapshot | {res.get('error')}")
            time.sleep(0.4)

    # 2. Espresso 6 core assets (Europe map + 5 photo=True power plants)
    if not args.skip_espresso:
        print("\n[2/4] Prewarming F13 Espresso core vector assets (Europe map + 5 photo=True plants)...")
        for aid in CORE_ASSET_ORDER:
            try:
                asset = esp.get_core_asset(aid, generate_if_missing=True, force_refresh=args.force)
                sem = asset["semantic"]
                print(
                    f"  OK  {aid:12s} | source={asset['source']:14s} | latency={asset['latency_ms']:7.1f} ms | "
                    f"paths={sem['path_count']:4d} | parts={sem['component_count']:3d} | photo={asset['has_photo']}"
                )
            except Exception as exc:
                failures += 1
                print(f"  ERR {aid:12s} | {exc}")
            time.sleep(args.pace)

        # 3. Sample Espresso stacked bar mix chart (Dunkelflaute Baseline vs Wind -50%)
        print("\n[3/4] Prewarming 1 sample Espresso stacked-bar Energy Mix chart...")
        weather = ch.get_scenario_weather("dunkelflaute", force_refresh=False)
        sim = simulate_grid(
            "dunkelflaute",
            raw_controls={"wind": {"scale": 50, "online": True}},
            weather_regions=weather["regions"],
        )
        chart = esp.generate_mix_chart(
            baseline_gw=sim["mix_summary"]["baseline_gw"],
            simulated_gw=sim["mix_summary"]["simulated_gw"],
            scenario_name="Winter Dunkelflaute",
            force_refresh=args.force,
        )
        if not chart["is_fallback"]:
            print(
                f"  OK  mix_chart    | source={chart['source']:14s} | latency={chart['latency_ms']:7.1f} ms | "
                f"paths={chart['path_count']:4d}"
            )
        else:
            failures += 1
            print(f"  ERR mix_chart    | fallback | {chart.get('error')}")
        time.sleep(args.pace)

    # 4. Tavily live web context
    if not args.skip_tavily:
        print("\n[4/4] Prewarming Tavily live European grid context (4 scenarios)...")
        for sid in SCENARIO_ORDER:
            ctx = tav.get_grid_context(sid, force_refresh=args.force)
            print(
                f"  OK  {sid:16s} | source={ctx['source']:8s} | bullets={len(ctx['bullets'])} | "
                f"sources={len(ctx['sources'])} | latency={ctx['elapsed_ms']:6.1f} ms"
            )
            time.sleep(args.pace)

    print("\n=== Prewarm Summary ===")
    print(f"  ClickHouse: {ch.status()['cached_scenarios']}/{ch.status()['total_scenarios']} scenarios cached")
    es_st = esp.status()
    print(
        f"  Espresso:   {es_st['core_cached']}/{es_st['core_total']} core SVGs cached "
        f"({es_st['plants_with_photo']}/{es_st['plants_total']} plants with 3D photo)"
    )
    print(f"  Failures:   {failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

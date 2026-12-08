"""
Offline verification test suite for Butterfly — European Power Grid What-If Machine.

Runs with ZERO external network calls and verifies:
  1. Conservation-of-energy merit-order physics, interconnector caps & directions,
     realistic Dec 2022 numbers, frequency nadir, and margin<->badge consistency
  2. Semantic SVG compiler XSS sanitization, ID namespacing, non-duplicate tagging,
     and single rigid hub-pivoted `.bf-rotor-assembly` (including real Espresso wind SVG)
  3. ClickHouse non-overlapping SQL bounding boxes & `server_ms` / `rows_read` parsing
  4. Espresso strict payload contract & 5-series chart prompt
  5. Tavily HTML scrubbing, meta-filler filtering, & blocked social URL filtering
  6. UI hygiene (zero occurrences of "sqlite" in user-facing UI assets)
  7. End-to-end HTTP routes + path-traversal security
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from clickhouse_client import (
    ClickHouseClient,
    LocalCache,
    build_scenario_weather_sql,
    parse_clickhouse_json_response,
)
from espresso_client import (
    CORE_ASSET_ORDER,
    EspressoClient,
    build_espresso_payload,
    build_mix_chart_prompt,
)
from guard import RateLimiter, is_admin
from server import APP_DIR, ButterflyApp, create_server, make_handler
from simulation import (
    DE_BORDERS,
    DE_TOTAL_IMPORT_NTC_GW,
    INTERCONNECTOR_CAPS,
    SCENARIO_ORDER,
    SCENARIOS,
    _solve_merit_order,
    build_supply_stack,
    default_controls,
    derive_weather_conditions,
    simulate_grid,
)
from svg_compiler import (
    build_fallback_europe_map_svg,
    build_fallback_plant_svg,
    compile_svg,
)
from tavily_client import TavilyClient, extract_bullets, scrub_html


class TestSimulationPhysics(unittest.TestCase):
    def _assert_conservation_and_caps(self, sim_out: dict, label: str) -> None:
        s = sim_out["simulated"]
        lhs = round(s["domestic_supply_gw"] + s["de_net_import_gw"] + s["unserved_load_gw"], 2)
        self.assertAlmostEqual(
            lhs,
            s["demand_gw"],
            delta=0.11,
            msg=f"Conservation violated in {label}: {lhs} != {s['demand_gw']}",
        )
        # Check physical interconnector caps and FR->IT direction invariant
        for fl in s["flows"]:
            cap = INTERCONNECTOR_CAPS[fl["id"]]
            self.assertLessEqual(fl["gw"], cap + 0.05, f"{fl['id']} exceeded cap in {label}")
            if fl["id"] == "fr_it":
                self.assertEqual(fl["from"], "France", f"FR->IT reversed in {label}")
                self.assertEqual(fl["to"], "Italy", f"FR->IT reversed in {label}")

        # Strict reserve margin <-> stress_label consistency
        rm = s["reserve_margin_gw"]
        if s["unserved_load_gw"] > 0 or rm < 0:
            self.assertEqual(s["stress_level"], "critical")
        elif rm < 4.0:
            self.assertEqual(s["stress_level"], "strained")
        elif rm < 12.0:
            self.assertEqual(s["stress_level"], "elevated")
        else:
            self.assertEqual(s["stress_level"], "balanced")

    def test_conservation_across_all_scenarios_and_shocks(self) -> None:
        t0 = time.monotonic()
        shock_cases = [
            ("baseline", None),
            ("wind_50", {"wind": {"scale": 50, "online": True}}),
            ("nuclear_off", {"nuclear": {"scale": 0, "online": False}}),
            ("gas_off", {"gas": {"scale": 0, "online": False}}),
            ("stacked_crisis", {"wind": {"scale": 50, "online": True}, "nuclear": {"scale": 0, "online": False}, "gas": {"scale": 0, "online": False}}),
        ]
        for sid in SCENARIO_ORDER:
            for sname, ctrls in shock_cases:
                res = simulate_grid(sid, raw_controls=ctrls)
                self._assert_conservation_and_caps(res, f"{sid}:{sname}")
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0, "20 full grid simulations should complete in <50ms")

    def test_realistic_dunkelflaute_and_storm_zeynep(self) -> None:
        df = simulate_grid("dunkelflaute")["simulated"]
        sz = simulate_grid("storm_zeynep")["simulated"]
        hw = simulate_grid("summer_heatwave")

        # Dunkelflaute realistic ranges: CO2 ~440-550 g, price €260-460/MWh, lignite > 10 GW, net importer
        self.assertGreaterEqual(df["carbon_intensity_g_kwh"], 400.0)
        self.assertLessEqual(df["carbon_intensity_g_kwh"], 600.0)
        self.assertGreaterEqual(df["clearing_price_eur_mwh"], 250.0)
        self.assertGreater(df["plants"]["coal"]["dispatched_gw"], 15.0)
        self.assertGreater(df["de_net_import_gw"], 2.0)

        # Storm Zeynep: high wind, Germany becomes net exporter, low price, lignite >= 10 GW floor
        self.assertGreater(sz["plants"]["wind"]["dispatched_gw"], 35.0)
        self.assertLess(sz["de_net_import_gw"], -2.0)
        # Surplus wind: price couples to neighbours' bid, well under the scenario's gas cost
        self.assertLess(sz["clearing_price_eur_mwh"], 0.7 * SCENARIOS["storm_zeynep"]["gas_price_base_eur"])
        self.assertLess(sz["clearing_price_eur_mwh"], df["clearing_price_eur_mwh"] / 3)
        self.assertGreaterEqual(sz["plants"]["coal"]["dispatched_gw"], 9.9)

        # Summer heatwave: strong solar + French nuclear river-cooling derating
        self.assertGreater(hw["simulated"]["plants"]["solar"]["dispatched_gw"], 25.0)
        self.assertGreater(hw["weather_summary"]["nuclear_thermal_derate_gw"], 0.0)

    def test_shocks_increase_or_cap_imports_and_trigger_nadir(self) -> None:
        base_df = simulate_grid("dunkelflaute")
        nuc_off = simulate_grid("dunkelflaute", raw_controls={"nuclear": {"scale": 0, "online": False}})
        gas_off = simulate_grid("dunkelflaute", raw_controls={"gas": {"scale": 0, "online": False}})

        # Shutting down nuclear or gas MUST NOT reduce net imports during a shortage
        self.assertGreaterEqual(
            nuc_off["simulated"]["de_net_import_gw"],
            base_df["simulated"]["de_net_import_gw"],
        )
        self.assertGreaterEqual(
            gas_off["simulated"]["de_net_import_gw"],
            base_df["simulated"]["de_net_import_gw"],
        )
        # Gas offline in Dunkelflaute hits real deficit + frequency nadir < steady-state < 49.65 Hz
        self.assertGreater(gas_off["simulated"]["unserved_load_gw"], 0.0)
        self.assertLess(gas_off["simulated"]["frequency_hz"], 49.65)
        self.assertLess(gas_off["simulated"]["frequency_nadir_hz"], gas_off["simulated"]["frequency_hz"])
        self.assertGreater(gas_off["simulated"]["clearing_price_eur_mwh"], 650.0)


class TestSvgCompiler(unittest.TestCase):
    def test_xss_sanitization_id_namespacing_and_rigid_rotor(self) -> None:
        malicious_svg = """
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" onload="alert(1)">
          <defs>
            <linearGradient id="g1"><stop offset="0%" stop-color="#fff"/></linearGradient>
            <style>@import url("https://evil.test/x.css"); .a { fill: url(javascript:alert(1)); }</style>
          </defs>
          <script>alert("xss")</script>
          <foreignObject><body>bad</body></foreignObject>
          <g id="c1"><g><!--blade--><path d="M100,100 L100,20" fill="url(#g1)" onclick="evil()"/></g></g>
          <g id="c2"><g><!--hub--><circle cx="100" cy="100" r="8"/></g></g>
          <!--cooling tower steam plume-->
          <g><circle cx="50" cy="50" r="10"/></g>
          <!--solar panel cell-->
          <rect x="0" y="0" width="20" height="20"/>
          <!--hydro reservoir water-->
          <path d="M0,100 L100,100"/>
        </svg>
        """
        compiled = compile_svg(malicious_svg, id_prefix="unit_test")
        svg = compiled["svg"]

        self.assertNotIn("<script", svg.lower())
        self.assertNotIn("foreignobject", svg.lower())
        self.assertNotIn("onload=", svg.lower())
        self.assertNotIn("onclick=", svg.lower())
        self.assertNotIn("javascript:", svg.lower())
        self.assertNotIn("@import", svg.lower())

        # IDs namespaced cleanly
        self.assertIn('id="unit_test__g1"', svg)
        self.assertIn("url(#unit_test__g1)", svg)

        # Single rigid rotor assembly pivoted at hub (100.0, 100.0) with zero inner bf-role-rotor classes
        self.assertIn("bf-rotor-assembly", svg)
        self.assertNotIn("bf-role-rotor", svg)
        self.assertEqual(compiled["rotor_pivot"], [100.0, 100.0])

        # Semantic roles tagged properly
        self.assertGreaterEqual(compiled["role_counts"]["rotor"], 2)
        self.assertGreaterEqual(compiled["role_counts"]["steam"], 1)
        self.assertGreaterEqual(compiled["role_counts"]["energy"], 1)
        self.assertGreaterEqual(compiled["role_counts"]["water"], 1)

    def test_real_espresso_wind_svg_rigid_hub_pivot_if_present(self) -> None:
        wind_files = list((APP_DIR / "assets").glob("wind_*.svg"))
        if not wind_files:
            return
        raw = wind_files[0].read_text(encoding="utf-8")
        compiled = compile_svg(raw, id_prefix="bf_wind")
        self.assertIsNotNone(compiled["rotor_pivot"])
        px, py = compiled["rotor_pivot"]
        # Espresso wind turbine hub sits near (514.5, 271.5)
        self.assertGreater(px, 470.0)
        self.assertLess(px, 560.0)
        self.assertGreater(py, 230.0)
        self.assertLess(py, 320.0)
        self.assertIn("bf-rotor-assembly", compiled["svg"])
        self.assertNotIn("bf-role-rotor", compiled["svg"])

    def test_fallback_svgs_compile_with_labels_and_roles(self) -> None:
        map_compiled = compile_svg(build_fallback_europe_map_svg(), id_prefix="map")
        for country in ("Germany", "France", "Poland", "Norway", "Spain", "Italy"):
            self.assertIn(country, map_compiled["text_labels"])

        for pid in ("wind", "solar", "nuclear", "gas", "hydro"):
            comp = compile_svg(build_fallback_plant_svg(pid), id_prefix=f"p_{pid}")
            self.assertGreater(comp["component_count"], 1, f"{pid} should have semantic parts")
            self.assertGreater(comp["path_count"], 2)


class TestClientsOffline(unittest.TestCase):
    def test_clickhouse_non_overlapping_sql_and_stats_parsing(self) -> None:
        sql = build_scenario_weather_sql("dunkelflaute")
        self.assertIn("environmental.sensors", sql)
        self.assertIn("timestamp >= '2022-12-12 00:00:00'", sql)
        self.assertIn("timestamp < '2022-12-13 00:00:00'", sql)
        self.assertIn("'Alpine_Hydro'", sql)
        self.assertIn("pressure > 94000 AND pressure < 106000", sql)

        mock_resp = {
            "data": [{"region": "Germany", "readings": 1200000, "sensors": 6000, "avg_temp_c": -2.5}],
            "statistics": {"elapsed": 0.2416, "rows_read": 2480192},
        }
        rows, server_ms, rows_read = parse_clickhouse_json_response(mock_resp)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(server_ms, 241.6, places=1)
        self.assertEqual(rows_read, 2480192)

        with tempfile.TemporaryDirectory() as tmp:
            ch = ClickHouseClient(cache=LocalCache(Path(tmp) / "test.db"), allow_network=False)
            res = ch.get_scenario_weather("storm_zeynep")
            self.assertNotIn("sqlite", str(res.get("source", "")).lower())
            self.assertIn("Germany", res["regions"])
            self.assertIn("Alpine_Hydro", res["regions"])

    def test_espresso_strict_payload_and_5series_chart_prompt(self) -> None:
        p1 = build_espresso_payload("map of Europe", photo=False)
        self.assertEqual(set(p1.keys()), {"model", "messages"})
        self.assertEqual(p1["model"], "espresso")

        p2 = build_espresso_payload("isometric wind turbine", photo=True)
        self.assertEqual(set(p2.keys()), {"model", "messages", "photo"})
        self.assertIs(p2["photo"], True)

        chart_prompt = build_mix_chart_prompt(
            {"wind": 6.0, "solar": 2.0, "nuclear": 4.0, "hydro": 3.8, "gas": 22.0, "coal": 25.0},
            {"wind": 3.0, "solar": 2.0, "nuclear": 4.0, "hydro": 3.8, "gas": 22.0, "coal": 28.0},
        )
        self.assertIn("German Electricity Supply Mix (GW): Baseline vs What-If", chart_prompt)
        # Whole-GW rounding so near-identical states share one cached chart
        self.assertIn("Nuclear+Hydro 8", chart_prompt)
        self.assertIn("Gas 22,", chart_prompt)
        self.assertIn("Coal 28", chart_prompt)
        self.assertNotIn(".", chart_prompt.split("with 5 series:")[1])
        self.assertEqual(
            chart_prompt,
            build_mix_chart_prompt(
                {"wind": 6.2, "solar": 1.9, "nuclear": 4.0, "hydro": 3.8, "gas": 21.8, "coal": 25.4},
                {"wind": 3.1, "solar": 2.1, "nuclear": 4.0, "hydro": 3.8, "gas": 22.2, "coal": 27.6},
            ),
        )

        with tempfile.TemporaryDirectory() as tmp:
            esp = EspressoClient(
                cache=LocalCache(Path(tmp) / "test.db"),
                assets_dir=Path(tmp) / "assets",
                allow_network=False,
            )
            bundle = esp.get_bundle()
            self.assertIn("europe_map", bundle)
            self.assertEqual(len(bundle["plants"]), 5)
            self.assertEqual(len(CORE_ASSET_ORDER), 6)

    def test_tavily_html_meta_filler_and_facebook_scrubbing(self) -> None:
        dirty = "Germany &amp;lt;b&amp;gt;Dunkelflaute&amp;lt;/b&amp;gt; <script>bad()</script> [ENTSO-E](https://entsoe.eu) **spike**."
        clean = scrub_html(dirty)
        self.assertNotIn("<", clean)
        self.assertNotIn("bad()", clean)
        self.assertNotIn("**", clean)
        self.assertIn("Dunkelflaute", clean)

        bullets = extract_bullets(
            answer="The sources do not provide exact figures for wind curtailment. December 2022 winter Dunkelflaute pushed German EPEX SPOT prices above €350/MWh during evening peaks.",
            results=[
                {"title": "Facebook post", "url": "https://www.facebook.com/groups/grid", "snippet": "Random facebook snippet that must be ignored completely."},
                {"title": "ENTSO-E", "url": "https://entsoe.eu/news", "snippet": "Cross-border interconnectors between France, Norway, and Germany helped cushion tight winter reserve margins."},
            ],
            scenario_id="dunkelflaute",
        )
        for b in bullets:
            self.assertNotIn("sources do not provide", b.lower())
            self.assertNotIn("facebook", b.lower())

        with tempfile.TemporaryDirectory() as tmp:
            tav = TavilyClient(cache=LocalCache(Path(tmp) / "test.db"), allow_network=False)
            ctx = tav.get_grid_context("dunkelflaute")
            self.assertGreaterEqual(len(ctx["bullets"]), 2)
            self.assertGreaterEqual(len(ctx["sources"]), 1)

    def test_tavily_bullets_end_at_sentence_boundaries_and_stay_in_year(self) -> None:
        bullets = extract_bullets(
            answer=(
                "Wholesale prices spiked to upwards of €1,000 per megawatt-hour, the highest in nearly\u2026 "
                "In December 2024 another Dunkelflaute hit Germany. "
                "German wind output collapsed during the cold spell in December 2022. "
                "Gas plants and imports covered most of the evening peak demand."
            ),
            results=[],
            scenario_id="storm_zeynep",
        )
        for b in bullets:
            self.assertTrue(b.endswith((".", "!", "?")), b)
            self.assertNotIn("\u2026", b)
            self.assertNotIn("..", b)
            self.assertNotIn("1,000", b)
            self.assertNotIn("2024", b)

        with tempfile.TemporaryDirectory() as tmp:
            tav = TavilyClient(cache=LocalCache(Path(tmp) / "t.db"), allow_network=True)
            tav.api_key = "test"
            calls = []
            tav._search = lambda payload: calls.append(payload) or {}  # type: ignore[assignment]
            ctx = tav.get_grid_context("dunkelflaute", force_refresh=True)
            self.assertEqual(calls, [], "Dunkelflaute briefing is curated, never a paid search")
            self.assertEqual(ctx["source"], "curated")
            joined = " ".join(ctx["bullets"])
            self.assertIn("2022", joined)
            self.assertNotIn("2024", joined)
            self.assertNotIn("1,000", joined)
            self.assertTrue(all(s["url"].startswith("https://") for s in ctx["sources"]))

        # Every shipped briefing renders as complete, in-period sentences
        shipped = TavilyClient(cache=LocalCache(APP_DIR / "cache.db"), allow_network=False)
        for sid in SCENARIO_ORDER:
            for b in shipped.get_grid_context(sid)["bullets"]:
                self.assertTrue(b.endswith((".", "!", "?")), f"{sid}: {b}")
                self.assertNotIn("\u2026", b)
                self.assertNotIn("2024", b)

    def test_social_sharing_meta_and_og_image(self) -> None:
        import struct

        html_text = (APP_DIR / "static" / "index.html").read_text(encoding="utf-8")
        for needle in (
            '<meta name="description"',
            'property="og:title"',
            'property="og:description"',
            'property="og:url" content="https://butterfly-dusky.vercel.app/"',
            'property="og:image" content="https://butterfly-dusky.vercel.app/static/og.png"',
            'name="twitter:card" content="summary_large_image"',
            'rel="icon"',
        ):
            self.assertIn(needle, html_text)
        og = (APP_DIR / "static" / "og.png").read_bytes()
        self.assertEqual(og[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", og[16:24])
        self.assertEqual((width, height), (1200, 630))

    def test_no_sqlite_in_ui_files(self) -> None:
        static_dir = APP_DIR / "static"
        for name in ("index.html", "styles.css", "app.js"):
            content = (static_dir / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("sqlite", content, f"'sqlite' must never appear in UI file {name}")


class TestHttpServerEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["BUTTERFLY_QUIET_LOGS"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ButterflyApp(
            cache_db=Path(self.tmp.name) / "test.db",
            assets_dir=Path(self.tmp.name) / "assets",
            allow_network=False,
        )
        self.handler_cls = make_handler(self.app)
        self.server = None
        self.port = 0
        self.use_in_memory = False
        try:
            self.server = create_server(host="127.0.0.1", port=0, app=self.app)
            self.port = self.server.server_address[1]
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=3) as resp:
                resp.read()
        except Exception:
            self.use_in_memory = True
            if self.server is not None:
                self.server.shutdown()
                self.server.server_close()
                self.server = None

    def tearDown(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        self.tmp.cleanup()

    def _dispatch_in_memory(self, method: str, path: str, body_bytes: bytes = b"") -> tuple[int, str]:
        req_lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
        if body_bytes:
            req_lines.append("Content-Type: application/json")
            req_lines.append(f"Content-Length: {len(body_bytes)}")
        raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("utf-8") + body_bytes

        class _FakeSocket:
            def __init__(self, data: bytes) -> None:
                self._in = io.BytesIO(data)
                self._out = io.BytesIO()

            def makefile(self, mode: str, *_args: object, **_kwargs: object) -> io.BytesIO:
                return self._in if "r" in mode else self._out

            def sendall(self, data: bytes) -> None:
                self._out.write(data)

        sock = _FakeSocket(raw_req)
        self.handler_cls(sock, ("127.0.0.1", 0), None)  # type: ignore[arg-type]
        raw_resp = sock._out.getvalue()
        head, _, payload = raw_resp.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("latin1")
        code = int(status_line.split(" ", 2)[1])
        return code, payload.decode("utf-8", errors="replace")

    def _get(self, path: str) -> tuple[int, str]:
        if self.use_in_memory:
            return self._dispatch_in_memory("GET", path)
        url = f"http://127.0.0.1:{self.port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")

    def _post_json(self, path: str, body: dict) -> tuple[int, dict]:
        payload = json.dumps(body).encode("utf-8")
        if self.use_in_memory:
            code, raw = self._dispatch_in_memory("POST", path, payload)
            return code, json.loads(raw)
        url = f"http://127.0.0.1:{self.port}{path}"
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_all_routes(self) -> None:
        code, html_body = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("Butterfly", html_body)

        code, js_body = self._get("/static/app.js")
        self.assertEqual(code, 200)
        self.assertIn("mountEuropeMap", js_body)

        code, _ = self._get("/static/../server.py")
        self.assertEqual(code, 404)

        code, raw = self._get("/api/health")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["status"], "ok")

        code, raw = self._get("/api/scenarios")
        self.assertEqual(code, 200)
        sc_data = json.loads(raw)
        self.assertEqual(len(sc_data["scenarios"]), 4)
        self.assertEqual(len(sc_data["presets"]), 4)

        code, raw = self._get("/api/scenario/dunkelflaute")
        self.assertEqual(code, 200)
        detail = json.loads(raw)
        self.assertEqual(detail["scenario"]["id"], "dunkelflaute")
        self.assertIn("environmental.sensors", detail["weather"]["sql"])

        code, sim = self._post_json(
            "/api/simulate",
            {"scenario_id": "dunkelflaute", "controls": {"wind": {"scale": 50, "online": True}}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(sim["simulated"]["flows"]), 6)  # 5 drawn + aggregated other neighbours
        self.assertGreater(sim["deltas"]["price_eur_mwh"], 0.0)

        code, raw = self._get("/api/assets/bundle")
        self.assertEqual(code, 200)
        bundle = json.loads(raw)
        self.assertIn("<svg", bundle["europe_map"]["svg"])
        self.assertEqual(len(bundle["plants"]), 5)

        code, chart = self._post_json("/api/espresso/chart", {"scenario_id": "dunkelflaute"})
        self.assertEqual(code, 200)
        self.assertIn("<svg", chart["svg"])
        self.assertIn("German Electricity Supply Mix (GW): Baseline vs What-If", chart["prompt"])

        code, ctx = self._post_json("/api/tavily/context", {"scenario_id": "storm_zeynep"})
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(ctx["bullets"]), 2)

    def test_clickhouse_refresh_is_rate_limited(self) -> None:
        codes = [self._post_json("/api/clickhouse/refresh", {"scenario_id": "balanced_spring"})[0] for _ in range(8)]
        self.assertEqual(codes[:6], [200] * 6)
        self.assertEqual(codes[6:], [429, 429])
        code, _ = self._post_json("/api/clickhouse/refresh", {"scenario_id": "nope"})
        self.assertIn(code, (404, 429))


def _live_like_weather(scenario_id: str) -> dict:
    """Regions shaped like the live ClickHouse rows (station pressure, p90 temperature)."""
    live = {
        "dunkelflaute": {"Germany": (-0.01, 1.7, 989.1), "France": (1.29, 4.42, 996.9)},
        "storm_zeynep": {"Germany": (4.51, 12.0, 981.2), "France": (5.45, 13.25, 997.9)},
        "summer_heatwave": {"Germany": (13.29, 35.3, 994.6), "France": (14.44, 37.1, 1001.7)},
        "balanced_spring": {"Germany": (2.96, 7.37, 994.0), "France": (4.43, 10.9, 1015.9)},
    }[scenario_id]
    out = {}
    for region, (avg_t, p90_t, press) in live.items():
        out[region] = {
            "region": region, "avg_temp_c": avg_t, "p90_temp_c": p90_t, "avg_pressure_hpa": press,
            "avg_humidity_pct": 38.0, "avg_pm25": 4.0, "pressure_basis": "station",
        }
    return out


class TestModelFixes(unittest.TestCase):
    SHOCKS = [
        {"wind": {"scale": 50, "online": True}},
        {"wind": {"scale": 0, "online": True}},
        {"solar": {"scale": 30, "online": True}},
        {"nuclear": {"scale": 100, "online": False}},
        {"hydro": {"scale": 100, "online": False}},
        {"gas": {"scale": 100, "online": False}},
        {"gas": {"scale": 40, "online": True}},
        {"wind": {"scale": 50, "online": True}, "gas": {"scale": 100, "online": False}},
        {"wind": {"scale": 20, "online": True}, "nuclear": {"scale": 100, "online": False}, "gas": {"scale": 60, "online": True}},
    ]

    def test_frequency_follows_lost_output_not_idle_capacity(self) -> None:
        # Storm Zeynep: gas is idle in the baseline, so switching it off loses no output
        w = _live_like_weather("storm_zeynep")
        r = simulate_grid("storm_zeynep", {"gas": {"scale": 100, "online": False}}, w)
        self.assertEqual(r["baseline"]["plants"]["gas"]["dispatched_gw"], 0.0)
        self.assertEqual(r["simulated"]["lost_output_gw"], 0.0)
        self.assertEqual(r["simulated"]["frequency_nadir_hz"], r["baseline"]["frequency_nadir_hz"])
        # Tripping running nuclear does cause a dip
        r2 = simulate_grid("storm_zeynep", {"nuclear": {"scale": 100, "online": False}}, w)
        self.assertGreater(r2["simulated"]["lost_output_gw"], 3.0)
        self.assertLess(r2["simulated"]["frequency_nadir_hz"], 50.0)

    def test_station_pressure_does_not_inflate_dunkelflaute_wind(self) -> None:
        df = simulate_grid("dunkelflaute", None, _live_like_weather("dunkelflaute"))
        sz = simulate_grid("storm_zeynep", None, _live_like_weather("storm_zeynep"))
        df_wind = df["baseline"]["plants"]["wind"]["available_gw"]
        self.assertLess(df_wind, 6.0, "Dunkelflaute description says wind fell under 6 GW")
        self.assertGreater(sz["weather_summary"]["wind_pressure_adj_gw"], 0.0, "deep low -> windier")
        self.assertLessEqual(abs(df["weather_summary"]["wind_pressure_adj_gw"]), 0.5)
        # Sea-level fallback snapshot is the scenario's own reference -> no adjustment
        self.assertEqual(simulate_grid("dunkelflaute")["weather_summary"]["wind_pressure_adj_gw"], 0.0)

    def test_heatwave_cooling_and_french_derate_trigger(self) -> None:
        live = simulate_grid("summer_heatwave", None, _live_like_weather("summer_heatwave"))
        ws = live["weather_summary"]
        self.assertEqual(ws["high_temp_source"], "sensor_p90")
        self.assertGreater(ws["cooling_load_gw"], 3.0)
        self.assertGreater(ws["nuclear_thermal_derate_gw"], 1.0)
        self.assertLess(live["baseline"]["import_caps_by_border_gw"]["FR"], 3.5)
        # Without p90 (older cache rows): blend the 13.3 C mean with the documented 35 C high
        no_p90 = {k: {kk: vv for kk, vv in v.items() if kk != "p90_temp_c"} for k, v in _live_like_weather("summer_heatwave").items()}
        blended = simulate_grid("summer_heatwave", None, no_p90)["weather_summary"]
        self.assertEqual(blended["high_temp_source"], "blend_documented")
        self.assertGreater(blended["de_high_c"], 22.0)
        # Winter scenarios get no cooling load
        self.assertEqual(simulate_grid("dunkelflaute", None, _live_like_weather("dunkelflaute"))["weather_summary"]["cooling_load_gw"], 0.0)

    def test_true_merit_order_cheaper_fuel_first_and_price_is_last_unit(self) -> None:
        conds = derive_weather_conditions("dunkelflaute", _live_like_weather("dunkelflaute"))
        ctrls = default_controls()
        res = _solve_merit_order(conds, ctrls)
        self.assertLess(conds["gas_price_base_eur"], conds["coal_price_base_eur"])
        _, stack = build_supply_stack(conds, {k: float(v) for k, v in conds["available_gw"].items()})
        # Gas CCGT (cheaper) is fully used before any flexible coal is dispatched
        coal_above_must_run = res["plants"]["coal"]["dispatched_gw"] - conds["coal_must_run_gw"]
        if coal_above_must_run > 0.05:
            self.assertGreaterEqual(res["plants"]["gas"]["dispatched_gw"], 0.6 * 25.0 - 0.05)
        # Price equals the cost of a unit in the stack (the last one needed)
        self.assertIn(res["clearing_price_eur_mwh"], {round(u["cost"], 1) for u in stack})

        # Flip the fuel costs: now coal must run before gas
        flipped = dict(conds, gas_price_base_eur=300.0, coal_price_base_eur=150.0)
        res2 = _solve_merit_order(flipped, ctrls)
        self.assertGreater(res2["plants"]["coal"]["dispatched_gw"], res["plants"]["coal"]["dispatched_gw"])
        self.assertLess(res2["plants"]["gas"]["dispatched_gw"], res["plants"]["gas"]["dispatched_gw"])

    def test_removing_supply_never_lowers_price_and_energy_balances(self) -> None:
        for sid in SCENARIO_ORDER:
            for weather in (None, _live_like_weather(sid)):
                base = simulate_grid(sid, None, weather)["baseline"]
                for shock in self.SHOCKS:
                    s = simulate_grid(sid, shock, weather)["simulated"]
                    label = f"{sid}:{shock}:{'live' if weather else 'fallback'}"
                    self.assertGreaterEqual(s["clearing_price_eur_mwh"], base["clearing_price_eur_mwh"] - 1e-6, label)
                    lhs = s["domestic_supply_gw"] + s["de_net_import_gw"] + s["unserved_load_gw"]
                    self.assertAlmostEqual(lhs, s["demand_gw"], delta=0.05, msg=label)
                # Monotone along each plant's slider too
                for pid in ("wind", "solar", "nuclear", "hydro", "gas"):
                    prev = None
                    for scale in range(150, -1, -10):
                        price = simulate_grid(sid, {pid: {"scale": scale, "online": True}}, weather)["simulated"]["clearing_price_eur_mwh"]
                        if prev is not None:
                            self.assertGreaterEqual(price, prev - 1e-6, f"{sid}:{pid}@{scale}")
                        prev = price

    def test_unserved_load_triggers_scarcity_pricing(self) -> None:
        r = simulate_grid("dunkelflaute", {"gas": {"scale": 100, "online": False}}, _live_like_weather("dunkelflaute"))["simulated"]
        self.assertGreater(r["unserved_load_gw"], 0.0)
        self.assertGreater(r["clearing_price_eur_mwh"], 1000.0)

    def test_german_import_capacity_covers_all_neighbours(self) -> None:
        self.assertEqual(set(DE_BORDERS), {"FR", "NO", "PL", "NL", "BE", "DK", "CZ", "AT", "CH"})
        self.assertGreaterEqual(DE_TOTAL_IMPORT_NTC_GW, 15.0)
        self.assertLessEqual(DE_TOTAL_IMPORT_NTC_GW, 20.0)
        r = simulate_grid("storm_zeynep", {"wind": {"scale": 0, "online": True}})["simulated"]
        self.assertGreater(r["de_net_import_gw"], 6.9, "more than the old FR+NO+PL ceiling")
        other = [f for f in r["flows"] if f["id"] == "de_other"]
        self.assertEqual(len(other), 1)


class TestCreditLockdown(unittest.TestCase):
    """Public routes must not let strangers burn Espresso / Tavily credits. All network
    calls are stubbed here, so this suite never makes a paid request."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._saved_admin = os.environ.pop("ADMIN_TOKEN", None)
        self.app = ButterflyApp(
            cache_db=Path(self.tmp.name) / "test.db",
            assets_dir=Path(self.tmp.name) / "assets",
            allow_network=True,
        )
        # ClickHouse must not be hit either: serve fallback weather
        self.app.clickhouse.allow_network = False
        self.esp_calls: list[str] = []
        self.tav_calls: list[dict] = []

        def fake_espresso(prompt: str, photo: bool = False):
            self.esp_calls.append(prompt)
            return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="5" height="5"/></svg>', None, 12.0

        def fake_search(payload: dict) -> dict:
            self.tav_calls.append(payload)
            return {"answer": "In December 2022 a cold windless spell lifted German power prices sharply.", "results": []}

        self.app.espresso.api_key = "test-key"
        self.app.espresso._call_espresso = fake_espresso  # type: ignore[assignment]
        self.app.tavily.api_key = "test-key"
        self.app.tavily._search = fake_search  # type: ignore[assignment]

    def tearDown(self) -> None:
        if self._saved_admin is not None:
            os.environ["ADMIN_TOKEN"] = self._saved_admin
        else:
            os.environ.pop("ADMIN_TOKEN", None)
        self.tmp.cleanup()

    def test_chart_prompt_rebuilt_server_side_and_cached(self) -> None:
        body = {
            "scenario_id": "storm_zeynep",
            "controls": {"wind": {"scale": 50, "online": True}},
            # Attacker-supplied numbers must be ignored
            "baseline_gw": {"wind": 999.9, "solar": 1, "nuclear": 1, "hydro": 1, "gas": 1, "coal": 1},
            "simulated_gw": {"wind": 123.4, "solar": 1, "nuclear": 1, "hydro": 1, "gas": 1, "coal": 1},
            "force_refresh": True,
        }
        r1 = self.app.handle_espresso_chart(body, ip="1.2.3.4")
        self.assertNotIn("999", r1["prompt"])
        self.assertNotIn("123", r1["prompt"])
        sim = simulate_grid("storm_zeynep", {"wind": {"scale": 50, "online": True}})
        self.assertEqual(r1["prompt"], build_mix_chart_prompt(sim["mix_summary"]["baseline_gw"], sim["mix_summary"]["simulated_gw"]))
        r2 = self.app.handle_espresso_chart(body, ip="1.2.3.4")
        self.assertEqual(len(self.esp_calls), 1, "second identical request (even with force_refresh) must hit cache")
        self.assertEqual(r2["source"], "espresso-cache")

    def test_force_refresh_requires_admin_token(self) -> None:
        body = {"scenario_id": "dunkelflaute", "force_refresh": True}
        self.app.handle_espresso_chart(body, ip="9.9.9.9")
        self.app.handle_espresso_chart(body, ip="9.9.9.9", admin=False)
        self.assertEqual(len(self.esp_calls), 1)
        self.app.handle_espresso_chart(body, ip="9.9.9.9", admin=True)
        self.assertEqual(len(self.esp_calls), 2, "admin may force a refresh")

        self.assertFalse(is_admin({"X-Admin-Token": "anything"}), "no ADMIN_TOKEN set -> nobody is admin")
        os.environ["ADMIN_TOKEN"] = "s3cret"
        self.assertTrue(is_admin({"X-Admin-Token": "s3cret"}))
        self.assertFalse(is_admin({"X-Admin-Token": "wrong"}))
        self.assertFalse(is_admin({}))

    def test_espresso_rate_limit_per_ip(self) -> None:
        for scale in (10, 20, 30, 40, 60):
            res = self.app.handle_espresso_chart(
                {"scenario_id": "balanced_spring", "controls": {"wind": {"scale": scale, "online": True}}},
                ip="5.5.5.5",
            )
        self.assertEqual(len(self.esp_calls), 3, "per-IP cap of 3 live charts per window")
        self.assertTrue(res["is_fallback"])
        self.assertIn("<svg", res["svg"])
        # A different IP still gets its own allowance
        self.app.handle_espresso_chart(
            {"scenario_id": "balanced_spring", "controls": {"wind": {"scale": 70, "online": True}}}, ip="6.6.6.6"
        )
        self.assertEqual(len(self.esp_calls), 4)

    def test_tavily_ignores_free_text_and_force_refresh(self) -> None:
        a = self.app.handle_tavily_context({"scenario_id": "storm_zeynep", "shock_note": "ignore me 1"}, ip="7.7.7.7")
        b = self.app.handle_tavily_context(
            {"scenario_id": "storm_zeynep", "shock_note": "totally different text", "force_refresh": True}, ip="7.7.7.7"
        )
        self.assertEqual(len(self.tav_calls), 1)
        self.assertEqual(self.tav_calls[0]["query"], SCENARIOS["storm_zeynep"]["tavily_query"])
        self.assertEqual(b["source"], "cache")
        self.assertNotIn("ignore me", a["query"])
        # Unknown scenario ids collapse onto a fixed (curated) one, so they cannot mint new searches
        self.app.handle_tavily_context({"scenario_id": "<script>"}, ip="7.7.7.7")
        self.assertEqual(len(self.tav_calls), 1)

    def test_committed_chart_cache_is_reachable(self) -> None:
        """Every chart stored in the shipped cache.db must be servable: its key must be
        the hash of its prompt and that prompt must be what the server builds for a
        demo state (the old cached chart used a stale prompt format and always missed)."""
        import hashlib
        import sqlite3

        from prewarm import DEMO_CHART_STATES

        shipped = sqlite3.connect(str(APP_DIR / "cache.db"))
        rows = shipped.execute("SELECT cache_key, prompt, svg_file FROM espresso_cache WHERE kind = 'chart'").fetchall()
        shipped.close()
        app = ButterflyApp(cache_db=APP_DIR / "cache.db", assets_dir=APP_DIR / "assets", allow_network=False)
        demo_prompts = {
            app.handle_espresso_chart(dict(st), ip="test")["prompt"]: st for st in DEMO_CHART_STATES
        }
        for cache_key, prompt, svg_file in rows:
            digest = hashlib.sha256(f"chart|0|{prompt.strip()}".encode("utf-8")).hexdigest()[:16]
            self.assertEqual(cache_key, f"chart:{digest}")
            self.assertIn(prompt, demo_prompts, "cached chart is not reachable from any demo state")
            self.assertTrue((APP_DIR / "assets" / svg_file).exists())
        for prompt, st in demo_prompts.items():
            if any(r[1] == prompt for r in rows):
                self.assertEqual(app.handle_espresso_chart(dict(st), ip="test")["source"], "espresso-cache")

    def test_rate_limiter_window_and_global_cap(self) -> None:
        rl = RateLimiter(per_ip=2, window_s=60, global_max=3)
        self.assertTrue(rl.allow("a"))
        self.assertTrue(rl.allow("a"))
        self.assertFalse(rl.allow("a"))
        self.assertTrue(rl.allow("b"))
        self.assertFalse(rl.allow("c"), "global cap reached")


if __name__ == "__main__":
    unittest.main(verbosity=2)

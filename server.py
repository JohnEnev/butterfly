"""
Butterfly — European Power Grid What-If Machine HTTP Server.

Pure Python 3.13 stdlib (`http.server.ThreadingHTTPServer`), default port 8003
(configurable via `PORT` environment variable). Zero external packages required.

Routes:
  GET  /                           -> static/index.html
  GET  /static/<file>              -> static assets (CSS, JS)
  GET  /assets/<file>              -> Espresso generated SVG & PNG assets
  GET  /api/health                 -> service, ClickHouse, Espresso, Tavily status
  GET  /api/scenarios              -> 4 historical European weather episodes + shock presets
  GET  /api/scenario/<id>          -> ClickHouse weather telemetry + baseline simulation
  POST /api/simulate               -> instant (<1ms) merit-order what-if simulation
  GET  /api/assets/bundle          -> compiled Europe map + 5 semantic plant SVGs/PNGs
  POST /api/espresso/chart         -> live on-demand Espresso stacked-bar energy mix SVG
  POST /api/tavily/context         -> clean 2-3 bullet real-world grid context
  POST /api/clickhouse/refresh     -> force live ClickHouse re-query for a scenario
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from clickhouse_client import APP_DIR, ClickHouseClient, LocalCache, load_dotenv
from espresso_client import DEFAULT_ASSETS_DIR, EspressoClient
from simulation import (
    PLANT_SPECS,
    SCENARIOS,
    SCENARIO_ORDER,
    SHOCK_PRESETS,
    default_controls,
    get_scenario,
    simulate_grid,
)
from tavily_client import TavilyClient

STATIC_DIR = APP_DIR / "static"


class ButterflyApp:
    """Dependency container shared across HTTP request threads."""

    def __init__(
        self,
        cache_db: Path | str | None = None,
        assets_dir: Path | str | None = None,
        allow_network: bool = True,
    ) -> None:
        load_dotenv()
        self.cache = LocalCache(cache_db) if cache_db else LocalCache()
        self.assets_dir = Path(assets_dir) if assets_dir else DEFAULT_ASSETS_DIR
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.clickhouse = ClickHouseClient(cache=self.cache, allow_network=allow_network)
        self.espresso = EspressoClient(
            cache=self.cache, assets_dir=self.assets_dir, allow_network=allow_network
        )
        self.tavily = TavilyClient(cache=self.cache, allow_network=allow_network)

    def handle_health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "Butterfly — European Power Grid What-If Machine",
            "version": "1.0.0",
            "clickhouse": self.clickhouse.status(),
            "espresso": self.espresso.status(),
            "tavily": {"configured": bool(self.tavily.api_key)},
        }

    def handle_scenarios(self) -> dict[str, Any]:
        items = []
        for sid in SCENARIO_ORDER:
            sc = SCENARIOS[sid]
            items.append(
                {
                    "id": sc["id"],
                    "name": sc["name"],
                    "short_name": sc["short_name"],
                    "date": sc["date"],
                    "season": sc["season"],
                    "badge": sc["badge"],
                    "tagline": sc["tagline"],
                    "description": sc["description"],
                }
            )
        return {
            "scenarios": items,
            "presets": SHOCK_PRESETS,
            "plants": PLANT_SPECS,
        }

    def handle_scenario_detail(self, scenario_id: str, force_refresh: bool = False) -> dict[str, Any]:
        if scenario_id not in SCENARIOS:
            raise KeyError(f"Unknown scenario_id: {scenario_id}")
        sc = get_scenario(scenario_id)
        weather = self.clickhouse.get_scenario_weather(scenario_id, force_refresh=force_refresh)
        sim = simulate_grid(
            scenario_id=scenario_id,
            raw_controls=default_controls(),
            weather_regions=weather["regions"],
        )
        return {
            "scenario": {
                "id": sc["id"],
                "name": sc["name"],
                "short_name": sc["short_name"],
                "date": sc["date"],
                "badge": sc["badge"],
                "tagline": sc["tagline"],
                "description": sc["description"],
            },
            "weather": weather,
            "simulation": sim,
        }

    def handle_simulate(self, body: dict[str, Any]) -> dict[str, Any]:
        scenario_id = str(body.get("scenario_id") or "dunkelflaute")
        if scenario_id not in SCENARIOS:
            scenario_id = "dunkelflaute"
        controls = body.get("controls")
        weather_regions = body.get("weather_regions")
        if not isinstance(weather_regions, dict):
            # Use cached/snapshot ClickHouse weather so simulation stays sub-millisecond
            ch_res = self.clickhouse.get_scenario_weather(scenario_id, force_refresh=False)
            weather_regions = ch_res["regions"]
        return simulate_grid(
            scenario_id=scenario_id,
            raw_controls=controls,
            weather_regions=weather_regions,
        )

    def handle_assets_bundle(self) -> dict[str, Any]:
        return self.espresso.get_bundle()

    def handle_espresso_chart(self, body: dict[str, Any]) -> dict[str, Any]:
        scenario_id = str(body.get("scenario_id") or "dunkelflaute")
        sc = get_scenario(scenario_id)
        baseline_gw = body.get("baseline_gw")
        simulated_gw = body.get("simulated_gw")
        if not isinstance(baseline_gw, dict) or not isinstance(simulated_gw, dict):
            sim = self.handle_simulate(
                {"scenario_id": scenario_id, "controls": body.get("controls")}
            )
            baseline_gw = sim["mix_summary"]["baseline_gw"]
            simulated_gw = sim["mix_summary"]["simulated_gw"]
        force_refresh = bool(body.get("force_refresh", False))
        return self.espresso.generate_mix_chart(
            baseline_gw=baseline_gw,
            simulated_gw=simulated_gw,
            scenario_name=sc["name"],
            force_refresh=force_refresh,
        )

    def handle_tavily_context(self, body: dict[str, Any]) -> dict[str, Any]:
        scenario_id = str(body.get("scenario_id") or "dunkelflaute")
        if scenario_id not in SCENARIOS:
            scenario_id = "dunkelflaute"
        shock_note = str(body.get("shock_note") or "").strip()[:120]
        force_refresh = bool(body.get("force_refresh", False))
        return self.tavily.get_grid_context(
            scenario_id=scenario_id,
            shock_note=shock_note,
            force_refresh=force_refresh,
        )


def _safe_resolve(base_dir: Path, rel_path: str) -> Path | None:
    """Resolve rel_path strictly beneath base_dir, rejecting path traversal."""
    cleaned = urllib.parse.unquote(rel_path).lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None
    candidate = (base_dir / cleaned).resolve()
    base_resolved = base_dir.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def make_handler(app: ButterflyApp) -> type[BaseHTTPRequestHandler]:
    class ButterflyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            if os.environ.get("BUTTERFLY_QUIET_LOGS") == "1":
                return
            sys.stderr.write(f"[butterfly] {self.address_string()} - {fmt % args}\n")

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path, cache_control: str = "no-cache") -> None:
            data = path.read_bytes()
            ctype, _ = mimetypes.guess_type(str(path))
            if path.suffix == ".svg":
                ctype = "image/svg+xml; charset=utf-8"
            elif path.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif path.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif path.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            elif not ctype:
                ctype = "application/octet-stream"

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                return {}
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            try:
                if path in ("/", "/index.html"):
                    index_file = STATIC_DIR / "index.html"
                    if index_file.exists():
                        self._send_file(index_file, cache_control="no-cache")
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html not found"})
                    return

                if path.startswith("/static/"):
                    target = _safe_resolve(STATIC_DIR, path[len("/static/") :])
                    if target:
                        self._send_file(target, cache_control="no-cache")
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static asset not found"})
                    return

                if path.startswith("/assets/"):
                    target = _safe_resolve(app.assets_dir, path[len("/assets/") :])
                    if target:
                        self._send_file(target, cache_control="public, max-age=3600")
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"})
                    return

                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, app.handle_health())
                    return

                if path == "/api/scenarios":
                    self._send_json(HTTPStatus.OK, app.handle_scenarios())
                    return

                if path.startswith("/api/scenario/"):
                    scenario_id = path[len("/api/scenario/") :].strip("/")
                    qs = urllib.parse.parse_qs(parsed.query)
                    force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
                    self._send_json(
                        HTTPStatus.OK,
                        app.handle_scenario_detail(scenario_id, force_refresh=force),
                    )
                    return

                if path == "/api/assets/bundle":
                    self._send_json(HTTPStatus.OK, app.handle_assets_bundle())
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body = self._read_json_body()

            try:
                if path == "/api/simulate":
                    self._send_json(HTTPStatus.OK, app.handle_simulate(body))
                    return

                if path == "/api/espresso/chart":
                    self._send_json(HTTPStatus.OK, app.handle_espresso_chart(body))
                    return

                if path == "/api/tavily/context":
                    self._send_json(HTTPStatus.OK, app.handle_tavily_context(body))
                    return

                if path == "/api/clickhouse/refresh":
                    scenario_id = str(body.get("scenario_id") or "dunkelflaute")
                    self._send_json(
                        HTTPStatus.OK,
                        app.handle_scenario_detail(scenario_id, force_refresh=True),
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown POST route: {path}"})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return ButterflyHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8003,
    app: ButterflyApp | None = None,
) -> ThreadingHTTPServer:
    instance = app or ButterflyApp(allow_network=True)
    server = ThreadingHTTPServer((host, port), make_handler(instance))
    server.daemon_threads = True
    return server


def main() -> None:
    load_dotenv()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8003"))
    server = create_server(host=host, port=port)
    print(f"Butterfly — European Power Grid What-If Machine running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Butterfly server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

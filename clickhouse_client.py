"""
ClickHouse Client for Butterfly — queries 20.69B-row `environmental.sensors`
using tight 24-hour primary-key (`timestamp, sensor_id`) windows across European
bounding boxes (Germany, France, Poland, Alps/Nordic).

Pure Python stdlib only. Uses a local disk cache (`cache.db`) internally so
repeated scenario switches are instant while preserving true ClickHouse Engine
server execution metrics (`server_ms`, `rows_read`).
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from simulation import SCENARIOS, get_scenario

APP_DIR = Path(__file__).resolve().parent
HACKATHON_ROOT = APP_DIR.parent
DEFAULT_CACHE_DB = APP_DIR / "cache.db"
DATASET_TABLE = "environmental.sensors"
DATASET_TOTAL_ROWS = 20_690_000_000


def load_dotenv(env_path: Path | None = None) -> None:
    """Load key=value pairs from the hackathon .env file without overriding existing env vars."""
    candidates = [env_path] if env_path else [APP_DIR / ".env", HACKATHON_ROOT / ".env"]
    for path in candidates:
        if not path or not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


class LocalCache:
    """Thread-safe local disk cache for ClickHouse, Espresso, and Tavily payloads."""

    def __init__(self, db_path: Path | str = DEFAULT_CACHE_DB) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS clickhouse_cache (
                    cache_key TEXT PRIMARY KEY,
                    scenario_id TEXT NOT NULL,
                    sql_text TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    server_ms REAL NOT NULL,
                    roundtrip_ms REAL NOT NULL,
                    rows_read INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS espresso_cache (
                    cache_key TEXT PRIMARY KEY,
                    asset_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    photo INTEGER NOT NULL,
                    svg_file TEXT NOT NULL,
                    png_file TEXT,
                    semantic_json TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tavily_cache (
                    cache_key TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    def get_clickhouse(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM clickhouse_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            return {
                "scenario_id": row["scenario_id"],
                "sql": row["sql_text"],
                "regions": json.loads(row["data_json"]),
                "server_ms": float(row["server_ms"]),
                "roundtrip_ms": float(row["roundtrip_ms"]),
                "rows_read": int(row["rows_read"]),
                "updated_at": float(row["updated_at"]),
            }

    def set_clickhouse(
        self,
        cache_key: str,
        scenario_id: str,
        sql_text: str,
        regions: dict[str, Any],
        server_ms: float,
        roundtrip_ms: float,
        rows_read: int,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO clickhouse_cache
                    (cache_key, scenario_id, sql_text, data_json, server_ms, roundtrip_ms, rows_read, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    sql_text=excluded.sql_text,
                    data_json=excluded.data_json,
                    server_ms=excluded.server_ms,
                    roundtrip_ms=excluded.roundtrip_ms,
                    rows_read=excluded.rows_read,
                    updated_at=excluded.updated_at
                """,
                (
                    cache_key,
                    scenario_id,
                    sql_text,
                    json.dumps(regions),
                    float(server_ms),
                    float(roundtrip_ms),
                    int(rows_read),
                    time.time(),
                ),
            )

    def get_espresso(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM espresso_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            return {
                "asset_id": row["asset_id"],
                "kind": row["kind"],
                "prompt": row["prompt"],
                "photo": bool(row["photo"]),
                "svg_file": row["svg_file"],
                "png_file": row["png_file"],
                "semantic": json.loads(row["semantic_json"]),
                "latency_ms": float(row["latency_ms"]),
                "updated_at": float(row["updated_at"]),
            }

    def set_espresso(
        self,
        cache_key: str,
        asset_id: str,
        kind: str,
        prompt: str,
        photo: bool,
        svg_file: str,
        png_file: str | None,
        semantic: dict[str, Any],
        latency_ms: float,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO espresso_cache
                    (cache_key, asset_id, kind, prompt, photo, svg_file, png_file, semantic_json, latency_ms, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    svg_file=excluded.svg_file,
                    png_file=excluded.png_file,
                    semantic_json=excluded.semantic_json,
                    latency_ms=excluded.latency_ms,
                    updated_at=excluded.updated_at
                """,
                (
                    cache_key,
                    asset_id,
                    kind,
                    prompt,
                    1 if photo else 0,
                    svg_file,
                    png_file,
                    json.dumps(semantic),
                    float(latency_ms),
                    time.time(),
                ),
            )

    def get_tavily(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM tavily_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def set_tavily(self, cache_key: str, query: str, payload: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tavily_cache (cache_key, query, payload_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    query=excluded.query,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (cache_key, query, json.dumps(payload), time.time()),
            )

    def list_cached_scenarios(self) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT DISTINCT scenario_id FROM clickhouse_cache").fetchall()
            return [str(r["scenario_id"]) for r in rows]


def build_scenario_weather_sql(scenario_id: str) -> str:
    """
    Build primary-index-optimized 24-hour SQL query against ClickHouse
    `environmental.sensors` (sorting_key = (timestamp, sensor_id)) using
    strictly non-overlapping European regional bounding boxes.
    """
    sc = get_scenario(scenario_id)
    ts_start = sc["timestamp_start"]
    ts_end = sc["timestamp_end"]
    return (
        "SELECT\n"
        "    multiIf(\n"
        "        lat BETWEEN 47.4 AND 55.0 AND lon BETWEEN 6.0 AND 15.0, 'Germany',\n"
        "        lat BETWEEN 42.3 AND 51.0 AND lon BETWEEN -4.8 AND 6.0, 'France',\n"
        "        lat BETWEEN 49.0 AND 54.9 AND lon BETWEEN 15.0 AND 24.1, 'Poland',\n"
        "        lat BETWEEN 45.8 AND 47.4 AND lon BETWEEN 6.0 AND 16.5, 'Alpine_Hydro',\n"
        "        'Other'\n"
        "    ) AS region,\n"
        "    count() AS readings,\n"
        "    uniq(sensor_id) AS sensors,\n"
        "    round(avgIf(temperature, temperature > -40 AND temperature < 55), 2) AS avg_temp_c,\n"
        "    round(quantileIf(0.9)(temperature, temperature > -40 AND temperature < 55), 2) AS p90_temp_c,\n"
        "    round(avgIf(humidity, humidity >= 0 AND humidity <= 100), 1) AS avg_humidity_pct,\n"
        "    round(avgIf(pressure / 100.0, pressure > 94000 AND pressure < 106000), 1) AS avg_pressure_hpa,\n"
        "    round(avgIf(P2, P2 >= 0 AND P2 < 500), 1) AS avg_pm25\n"
        f"FROM {DATASET_TABLE}\n"
        f"WHERE timestamp >= '{ts_start}'\n"
        f"  AND timestamp < '{ts_end}'\n"
        "  AND lat BETWEEN 42.0 AND 56.0\n"
        "  AND lon BETWEEN -5.0 AND 24.5\n"
        "GROUP BY region\n"
        "HAVING region != 'Other'\n"
        "ORDER BY readings DESC"
    )


def parse_clickhouse_json_response(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], float, int]:
    """Extract (rows, server_ms, rows_read) from a ClickHouse HTTP JSON response."""
    stats = payload.get("statistics") or {}
    elapsed_sec = float(stats.get("elapsed", 0.0) or 0.0)
    server_ms = round(elapsed_sec * 1000.0, 1)
    rows_read = int(stats.get("rows_read", 0) or 0)
    rows = payload.get("data") or []
    return rows, server_ms, rows_read


class ClickHouseClient:
    def __init__(self, cache: LocalCache | None = None, allow_network: bool = True) -> None:
        load_dotenv()
        self.url = os.environ.get("CLICKHOUSE_URL", "").strip() or "https://sql-clickhouse.clickhouse.com"
        self.user = os.environ.get("CLICKHOUSE_USER", "").strip() or "demo"
        self.password = os.environ.get("CLICKHOUSE_PASSWORD", "").strip()
        self.database = os.environ.get("CLICKHOUSE_DATABASE", "").strip() or "default"
        self.cache = cache or LocalCache()
        self.allow_network = allow_network

    def _execute(self, sql: str, timeout: int = 35) -> tuple[list[dict[str, Any]], float, float, int]:
        if not self.allow_network:
            raise RuntimeError("Network queries disabled for ClickHouseClient")
        params = urllib.parse.urlencode({"database": self.database, "default_format": "JSON"})
        full_url = f"{self.url.rstrip('/')}/?{params}"
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        if self.user:
            token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"

        req = urllib.request.Request(full_url, data=sql.encode("utf-8"), headers=headers, method="POST")
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        roundtrip_ms = round((time.monotonic() - t0) * 1000.0, 1)
        rows, server_ms, rows_read = parse_clickhouse_json_response(payload)
        return rows, server_ms, roundtrip_ms, rows_read

    def _normalize_region_rows(
        self, scenario_id: str, rows: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        sc = get_scenario(scenario_id)
        out: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in sc["fallback_weather"].items()
        }
        for row in rows:
            raw_rname = str(row.get("region", ""))
            rname = "Alpine_Hydro" if raw_rname == "Alps_Nordic" else raw_rname
            if rname not in out:
                continue
            fallback_r = sc["fallback_weather"][rname]

            def _safe_float(val: Any, fb: float) -> float:
                try:
                    num = float(val)
                    if num != num:  # NaN check
                        return fb
                    return round(num, 2)
                except (TypeError, ValueError):
                    return fb

            out[rname] = {
                "region": rname,
                "readings": int(row.get("readings") or fallback_r["readings"]),
                "sensors": int(row.get("sensors") or fallback_r["sensors"]),
                "avg_temp_c": _safe_float(row.get("avg_temp_c"), fallback_r["avg_temp_c"]),
                # 90th-percentile reading = daily-high proxy (daily means hide afternoon heat)
                "p90_temp_c": _safe_float(row.get("p90_temp_c"), None) if row.get("p90_temp_c") is not None else None,
                "avg_humidity_pct": _safe_float(row.get("avg_humidity_pct"), fallback_r["avg_humidity_pct"]),
                "avg_pressure_hpa": _safe_float(row.get("avg_pressure_hpa"), fallback_r["avg_pressure_hpa"]),
                "avg_pm25": _safe_float(row.get("avg_pm25"), fallback_r["avg_pm25"]),
                # Sensors report station pressure (not reduced to sea level)
                "pressure_basis": "station",
            }
        return out

    def get_scenario_weather(self, scenario_id: str, force_refresh: bool = False) -> dict[str, Any]:
        sc = get_scenario(scenario_id)
        sql = build_scenario_weather_sql(sc["id"])
        digest = hashlib.sha256(f"{sc['id']}|{sc['timestamp_start']}".encode("utf-8")).hexdigest()[:16]
        cache_key = f"ch_v3:{digest}"
        legacy_key = f"ch_v2:{digest}"

        if not force_refresh:
            t0 = time.monotonic()
            cached = self.cache.get_clickhouse(cache_key)
            if not cached and not self.allow_network:
                cached = self.cache.get_clickhouse(legacy_key)
            if cached:
                cache_ms = round((time.monotonic() - t0) * 1000.0, 2)
                regions = dict(cached["regions"])
                if "Alps_Nordic" in regions and "Alpine_Hydro" not in regions:
                    moved = dict(regions.pop("Alps_Nordic"))
                    moved["region"] = "Alpine_Hydro"
                    regions["Alpine_Hydro"] = moved
                for rdata in regions.values():
                    # Every cached row came from live sensors -> station pressure
                    if isinstance(rdata, dict):
                        rdata.setdefault("pressure_basis", "station")
                return {
                    "scenario_id": sc["id"],
                    "table": DATASET_TABLE,
                    "table_total_rows": DATASET_TOTAL_ROWS,
                    "regions": regions,
                    "sql": sql,
                    "server_ms": cached["server_ms"],
                    "roundtrip_ms": cached["roundtrip_ms"],
                    "cache_ms": cache_ms,
                    "rows_read": cached["rows_read"],
                    "source": "cache",
                }

        try:
            rows, server_ms, roundtrip_ms, rows_read = self._execute(sql)
            regions = self._normalize_region_rows(sc["id"], rows)
            self.cache.set_clickhouse(
                cache_key=cache_key,
                scenario_id=sc["id"],
                sql_text=sql,
                regions=regions,
                server_ms=server_ms,
                roundtrip_ms=roundtrip_ms,
                rows_read=rows_read,
            )
            return {
                "scenario_id": sc["id"],
                "table": DATASET_TABLE,
                "table_total_rows": DATASET_TOTAL_ROWS,
                "regions": regions,
                "sql": sql,
                "server_ms": server_ms,
                "roundtrip_ms": roundtrip_ms,
                "cache_ms": None,
                "rows_read": rows_read,
                "source": "clickhouse",
            }
        except Exception as exc:
            return {
                "scenario_id": sc["id"],
                "table": DATASET_TABLE,
                "table_total_rows": DATASET_TOTAL_ROWS,
                "regions": {k: dict(v) for k, v in sc["fallback_weather"].items()},
                "sql": sql,
                "server_ms": 0.0,
                "roundtrip_ms": 0.0,
                "cache_ms": None,
                "rows_read": sum(int(v["readings"]) for v in sc["fallback_weather"].values()),
                "source": "snapshot",
                "error": str(exc),
            }

    def status(self) -> dict[str, Any]:
        cached_ids = self.cache.list_cached_scenarios()
        return {
            "endpoint": self.url,
            "table": DATASET_TABLE,
            "table_total_rows": DATASET_TOTAL_ROWS,
            "total_scenarios": len(SCENARIOS),
            "cached_scenarios": len(cached_ids),
            "cached_ids": cached_ids,
        }

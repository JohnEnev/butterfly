"""
F13 Espresso API Client for Butterfly — European Power Grid What-If Machine.

Generates & caches:
  1. Real vector Map of Europe (`europe_map`, photo=False) with country <text> labels
  2. 5 single-object isometric power plants (`wind`, `solar`, `nuclear`, `gas`, `hydro`)
     with `photo: True` for pixel-aligned 2D Vector <-> 3D Realistic X-Ray blending
  3. Live on-demand stacked-bar Energy Mix Charts (`POST /api/espresso/chart`)

Strictly uses only supported Espresso payload fields (`model`, `messages`, optional `photo`),
paces requests with rate-limit protection and HTTP 429 exponential retry, and compiles
every SVG through `svg_compiler.py`. Pure Python stdlib only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from clickhouse_client import APP_DIR, LocalCache, load_dotenv
from svg_compiler import (
    build_fallback_europe_map_svg,
    build_fallback_mix_chart_svg,
    build_fallback_plant_svg,
    compile_svg,
)

ESPRESSO_ENDPOINT = "https://ls-espresso-openai-yezmxbhcwq-ew.a.run.app/v1/chat/completions"
DEFAULT_ASSETS_DIR = APP_DIR / "assets"

CORE_ASSETS: dict[str, dict[str, Any]] = {
    "europe_map": {
        "id": "europe_map",
        "kind": "map",
        "title": "European Grid Map",
        "photo": False,
        "prompt": "map of Europe with Germany, France, Poland, Norway, Spain and Italy highlighted",
    },
    "wind": {
        "id": "wind",
        "kind": "plant",
        "title": "Offshore Wind Turbine",
        "photo": True,
        "prompt": "an isometric white offshore wind turbine with three blades",
    },
    "solar": {
        "id": "solar",
        "kind": "plant",
        "title": "Solar PV Array",
        "photo": True,
        "prompt": "an isometric solar panel array farm gleaming in sunlight",
    },
    "nuclear": {
        "id": "nuclear",
        "kind": "plant",
        "title": "Nuclear Cooling Tower",
        "photo": True,
        "prompt": "an isometric nuclear power plant cooling tower with subtle steam",
    },
    "gas": {
        "id": "gas",
        "kind": "plant",
        "title": "Natural Gas Turbine Plant",
        "photo": True,
        "prompt": "an isometric modern natural gas turbine power plant",
    },
    "hydro": {
        "id": "hydro",
        "kind": "plant",
        "title": "Hydroelectric Dam",
        "photo": True,
        "prompt": "an isometric hydroelectric concrete dam with blue reservoir water",
    },
}

CORE_ASSET_ORDER = ["europe_map", "wind", "solar", "nuclear", "gas", "hydro"]


def build_espresso_payload(prompt: str, photo: bool = False) -> dict[str, Any]:
    """Strictly construct Espresso OpenAI-compatible payload with zero unsupported params."""
    payload: dict[str, Any] = {
        "model": "espresso",
        "messages": [{"role": "user", "content": prompt}],
    }
    if photo:
        payload["photo"] = True
    return payload


def _gw_int(d: dict[str, float], key: str) -> int:
    try:
        return int(round(float(d.get(key, 0.0) or 0.0)))
    except (TypeError, ValueError):
        return 0


def build_mix_chart_prompt(
    baseline_gw: dict[str, float],
    simulated_gw: dict[str, float],
) -> str:
    """
    Build exact data-grounded stacked bar chart prompt for Espresso using 5 crisp
    series (Wind, Solar, Nuclear+Hydro, Gas, Coal) so Gas & Coal are never collapsed
    into an 'Other' legend bucket.

    Values are rounded to whole GW so near-identical what-if states share one cached
    chart (and one paid Espresso call) instead of each 0.1 GW wobble missing the cache.
    """
    def _nh(d: dict[str, float]) -> int:
        try:
            return int(round(float(d.get("nuclear", 0.0) or 0.0) + float(d.get("hydro", 0.0) or 0.0)))
        except (TypeError, ValueError):
            return 0

    def _series(d: dict[str, float]) -> str:
        return (
            f"Wind {_gw_int(d, 'wind')}, Solar {_gw_int(d, 'solar')}, Nuclear+Hydro {_nh(d)}, "
            f"Gas {_gw_int(d, 'gas')}, Coal {_gw_int(d, 'coal')}"
        )

    return (
        "stacked bar chart titled 'German Electricity Supply Mix (GW): Baseline vs What-If' "
        f"with 5 series: Baseline {_series(baseline_gw)}; What-If {_series(simulated_gw)}"
    )


def _prompt_hash(kind: str, prompt: str, photo: bool) -> str:
    raw = f"{kind}|{int(photo)}|{prompt.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class EspressoClient:
    def __init__(
        self,
        cache: LocalCache | None = None,
        assets_dir: Path | str = DEFAULT_ASSETS_DIR,
        allow_network: bool = True,
        min_interval_s: float = 1.5,
    ) -> None:
        load_dotenv()
        self.api_key = os.environ.get("ESPRESSO_API_KEY", "").strip()
        self.cache = cache or LocalCache()
        self.assets_dir = Path(assets_dir)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.allow_network = allow_network
        self.min_interval_s = min_interval_s
        self._rate_lock = threading.Lock()
        self._last_call_ts = 0.0

    def _pace(self) -> None:
        with self._rate_lock:
            now = time.monotonic()
            wait = self.min_interval_s - (now - self._last_call_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_call_ts = time.monotonic()

    def _call_espresso(self, prompt: str, photo: bool = False) -> tuple[str, bytes | None, float]:
        if not self.allow_network:
            raise RuntimeError("Network calls disabled for EspressoClient")
        if not self.api_key:
            raise RuntimeError("ESPRESSO_API_KEY is not configured in .env")

        payload = build_espresso_payload(prompt, photo=photo)
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_err: Exception | None = None
        for attempt in range(4):
            self._pace()
            req = urllib.request.Request(
                ESPRESSO_ENDPOINT, data=body_bytes, headers=headers, method="POST"
            )
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=300) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
                svg = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                if not svg or "<svg" not in svg:
                    raise RuntimeError("Espresso returned an empty or non-SVG response")

                png_bytes: bytes | None = None
                gen_img = data.get("generated_image")
                if isinstance(gen_img, dict):
                    img_obj = gen_img.get("image")
                    if isinstance(img_obj, dict) and img_obj.get("b64_json"):
                        png_bytes = base64.b64decode(img_obj["b64_json"])
                    elif isinstance(gen_img.get("b64_json"), str):
                        png_bytes = base64.b64decode(gen_img["b64_json"])
                return svg, png_bytes, latency_ms
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                if exc.code == 429 and attempt < 3:
                    retry_after = exc.headers.get("Retry-After")
                    try:
                        delay = max(1.5, float(retry_after)) if retry_after else 2.5 * (attempt + 1)
                    except ValueError:
                        delay = 2.5 * (attempt + 1)
                    time.sleep(delay)
                    last_err = RuntimeError(f"HTTP 429 rate-limited: {raw[:200]}")
                    continue
                raise RuntimeError(f"Espresso HTTP {exc.code}: {raw[:300]}") from exc
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(2.0)
                    continue
                raise
        raise RuntimeError(f"Espresso call failed after retries: {last_err}")

    def get_core_asset(
        self,
        asset_id: str,
        generate_if_missing: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if asset_id not in CORE_ASSETS:
            raise ValueError(f"Unknown core asset: {asset_id}")
        spec = CORE_ASSETS[asset_id]
        p_hash = _prompt_hash(spec["kind"], spec["prompt"], spec["photo"])
        cache_key = f"core:{asset_id}:{p_hash}"
        root_cls = "bf-europe-map-svg" if asset_id == "europe_map" else f"bf-plant-svg bf-plant-{asset_id}"

        cached = None if force_refresh else self.cache.get_espresso(cache_key)
        if cached:
            svg_path = self.assets_dir / cached["svg_file"]
            if svg_path.exists():
                raw_svg = svg_path.read_text(encoding="utf-8")
                compiled = compile_svg(
                    raw_svg,
                    id_prefix=f"bf_{asset_id}",
                    preserve_style=True,
                    root_class=root_cls,
                )
                png_file = cached.get("png_file")
                png_url = f"/assets/{png_file}" if png_file and (self.assets_dir / png_file).exists() else None
                return {
                    "asset_id": asset_id,
                    "kind": spec["kind"],
                    "title": spec["title"],
                    "prompt": spec["prompt"],
                    "svg": compiled["svg"],
                    "png_url": png_url,
                    "has_photo": bool(png_url),
                    "is_fallback": False,
                    "source": "espresso-cache",
                    "latency_ms": cached["latency_ms"],
                    "semantic": {
                        "part_counts": compiled["part_counts"],
                        "role_counts": compiled["role_counts"],
                        "component_count": compiled["component_count"],
                        "path_count": compiled["path_count"],
                        "text_labels": compiled["text_labels"],
                        "viewBox": compiled["viewBox"],
                    },
                }

        if generate_if_missing:
            raw_svg, png_bytes, latency_ms = self._call_espresso(spec["prompt"], photo=spec["photo"])
            svg_file = f"{asset_id}_{p_hash}.svg"
            (self.assets_dir / svg_file).write_text(raw_svg, encoding="utf-8")
            png_file: str | None = None
            if png_bytes:
                png_file = f"{asset_id}_{p_hash}.png"
                (self.assets_dir / png_file).write_bytes(png_bytes)

            compiled = compile_svg(
                raw_svg,
                id_prefix=f"bf_{asset_id}",
                preserve_style=True,
                root_class=root_cls,
            )
            semantic = {
                "part_counts": compiled["part_counts"],
                "role_counts": compiled["role_counts"],
                "component_count": compiled["component_count"],
                "path_count": compiled["path_count"],
                "text_labels": compiled["text_labels"],
                "viewBox": compiled["viewBox"],
            }
            self.cache.set_espresso(
                cache_key=cache_key,
                asset_id=asset_id,
                kind=spec["kind"],
                prompt=spec["prompt"],
                photo=spec["photo"],
                svg_file=svg_file,
                png_file=png_file,
                semantic=semantic,
                latency_ms=latency_ms,
            )
            return {
                "asset_id": asset_id,
                "kind": spec["kind"],
                "title": spec["title"],
                "prompt": spec["prompt"],
                "svg": compiled["svg"],
                "png_url": f"/assets/{png_file}" if png_file else None,
                "has_photo": bool(png_file),
                "is_fallback": False,
                "source": "espresso-live",
                "latency_ms": latency_ms,
                "semantic": semantic,
            }

        # Clean offline fallback SVG (works seamlessly before prewarm.py runs)
        fb_raw = (
            build_fallback_europe_map_svg()
            if asset_id == "europe_map"
            else build_fallback_plant_svg(asset_id)
        )
        compiled = compile_svg(
            fb_raw,
            id_prefix=f"bf_{asset_id}",
            preserve_style=True,
            root_class=root_cls,
        )
        return {
            "asset_id": asset_id,
            "kind": spec["kind"],
            "title": spec["title"],
            "prompt": spec["prompt"],
            "svg": compiled["svg"],
            "png_url": None,
            "has_photo": False,
            "is_fallback": True,
            "source": "fallback-vector",
            "latency_ms": 0.0,
            "semantic": {
                "part_counts": compiled["part_counts"],
                "role_counts": compiled["role_counts"],
                "component_count": compiled["component_count"],
                "path_count": compiled["path_count"],
                "text_labels": compiled["text_labels"],
                "viewBox": compiled["viewBox"],
            },
        }

    def get_bundle(self) -> dict[str, Any]:
        europe_map = self.get_core_asset("europe_map", generate_if_missing=False)
        plants = {
            pid: self.get_core_asset(pid, generate_if_missing=False)
            for pid in ("wind", "solar", "nuclear", "gas", "hydro")
        }
        return {
            "europe_map": europe_map,
            "plants": plants,
            "status": self.status(),
        }

    def generate_mix_chart(
        self,
        baseline_gw: dict[str, float],
        simulated_gw: dict[str, float],
        scenario_name: str = "European Grid Mix",
        force_refresh: bool = False,
        live_gate: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Return a cached chart if one exists for this exact prompt; otherwise make one
        live Espresso call, but only if `live_gate()` (rate limiter) allows it."""
        prompt = build_mix_chart_prompt(baseline_gw, simulated_gw)
        p_hash = _prompt_hash("chart", prompt, photo=False)
        cache_key = f"chart:{p_hash}"

        if not force_refresh:
            cached = self.cache.get_espresso(cache_key)
            if cached:
                svg_path = self.assets_dir / cached["svg_file"]
                if svg_path.exists():
                    raw_svg = svg_path.read_text(encoding="utf-8")
                    compiled = compile_svg(
                        raw_svg,
                        id_prefix=f"bf_chart_{p_hash[:6]}",
                        preserve_style=True,
                        root_class="bf-chart-svg",
                    )
                    return {
                        "prompt": prompt,
                        "svg": compiled["svg"],
                        "source": "espresso-cache",
                        "is_fallback": False,
                        "latency_ms": cached["latency_ms"],
                        "path_count": compiled["path_count"],
                        "viewBox": compiled["viewBox"],
                    }

        if self.allow_network and self.api_key and live_gate is not None and not live_gate():
            err_msg = "Live chart rate limit reached; showing the instant vector chart instead"
        elif self.allow_network and self.api_key:
            try:
                raw_svg, _, latency_ms = self._call_espresso(prompt, photo=False)
                svg_file = f"chart_{p_hash}.svg"
                (self.assets_dir / svg_file).write_text(raw_svg, encoding="utf-8")
                compiled = compile_svg(
                    raw_svg,
                    id_prefix=f"bf_chart_{p_hash[:6]}",
                    preserve_style=True,
                    root_class="bf-chart-svg",
                )
                semantic = {
                    "path_count": compiled["path_count"],
                    "viewBox": compiled["viewBox"],
                    "text_labels": compiled["text_labels"],
                }
                self.cache.set_espresso(
                    cache_key=cache_key,
                    asset_id="mix_chart",
                    kind="chart",
                    prompt=prompt,
                    photo=False,
                    svg_file=svg_file,
                    png_file=None,
                    semantic=semantic,
                    latency_ms=latency_ms,
                )
                return {
                    "prompt": prompt,
                    "svg": compiled["svg"],
                    "source": "espresso-live",
                    "is_fallback": False,
                    "latency_ms": latency_ms,
                    "path_count": compiled["path_count"],
                    "viewBox": compiled["viewBox"],
                }
            except Exception as exc:
                err_msg = str(exc)
        else:
            err_msg = "Offline mode or ESPRESSO_API_KEY not configured"

        fb_raw = build_fallback_mix_chart_svg(baseline_gw, simulated_gw, scenario_name=scenario_name)
        compiled = compile_svg(
            fb_raw,
            id_prefix=f"bf_chart_fb_{p_hash[:6]}",
            preserve_style=True,
            root_class="bf-chart-svg",
        )
        return {
            "prompt": prompt,
            "svg": compiled["svg"],
            "source": "fallback-vector",
            "is_fallback": True,
            "latency_ms": 0.0,
            "path_count": compiled["path_count"],
            "viewBox": compiled["viewBox"],
            "error": err_msg,
        }

    def status(self) -> dict[str, Any]:
        cached_core = 0
        photo_count = 0
        for aid in CORE_ASSET_ORDER:
            spec = CORE_ASSETS[aid]
            p_hash = _prompt_hash(spec["kind"], spec["prompt"], spec["photo"])
            rec = self.cache.get_espresso(f"core:{aid}:{p_hash}")
            if rec and (self.assets_dir / rec["svg_file"]).exists():
                cached_core += 1
                if rec.get("png_file") and (self.assets_dir / rec["png_file"]).exists():
                    photo_count += 1
        return {
            "configured": bool(self.api_key),
            "core_total": len(CORE_ASSET_ORDER),
            "core_cached": cached_core,
            "plants_with_photo": photo_count,
            "plants_total": 5,
        }

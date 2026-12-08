"""
Tavily Live Web Context Client for Butterfly — European Power Grid What-If Machine.

Fetches concise, HTML-scrubbed 2-3 bullet real-world context on European grid
resilience, Dunkelflaute episodes, Storm Zeynep wind records, summer nuclear
thermal derating, and cross-border interconnectors. Pure Python stdlib only.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import urllib.request
from typing import Any, Callable

from clickhouse_client import LocalCache, load_dotenv
from simulation import get_scenario

TAVILY_ENDPOINT = "https://api.tavily.com/search"

_TAG_RE = re.compile(r"<[^>]+>")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WS_RE = re.compile(r"\s+")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_META_FILLER_RE = re.compile(
    r"\b(?:sources?\s+do\s+not|does\s+not\s+provide|provided\s+sources?|not\s+mentioned\s+in|"
    r"no\s+information\s+(?:about|on)|cannot\s+be\s+determined|search\s+results?\s+do\s+not|"
    r"i\s+(?:could\s+not|cannot)\s+find)\b",
    re.IGNORECASE,
)
_BLOCKED_DOMAINS = (
    "facebook.com",
    "m.facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "pinterest.com",
)

SCENARIO_FALLBACK_BULLETS: dict[str, list[str]] = {
    "dunkelflaute": [
        "From 10 to 18 December 2022 Germany sat under calm, cloudy and extremely cold conditions linked to a Greenland Blocking weather regime, with wind and solar output particularly low from 9 to 18 December.",
        "On 13 December 2022 the German day-ahead price peaked at €665.01/MWh between 5pm and 6pm, the highest hourly price of the fourth quarter.",
        "Even in that peak hour Germany exported 4.7 GWh more electricity than it imported, according to the Bundesnetzagentur's SMARD platform.",
    ],
    "storm_zeynep": [
        "Storm Zeynep (Eunice) in February 2022 propelled German wind generation past 45 GW, supplying over 60% of national electricity demand for consecutive days.",
        "Abundant zero-marginal-cost wind drove wholesale power prices sharply lower and flipped Germany into a major clean exporter toward France, Poland, and Alpine storage.",
        "Strong North Sea interconnectors like NordLink enable surplus wind to conserve Norwegian hydro reservoirs for subsequent calm winter periods.",
    ],
    "summer_heatwave": [
        "The July 2022 European heatwave pushed temperatures past 35°C, lifting midday cooling loads while German solar PV output peaked above 30 GW.",
        "Elevated river temperatures along the Rhone and Garonne forced EDF to thermally derate several French nuclear reactors, tightening Central European baseload margins.",
        "Cross-border transmission lines between Spain, France, Germany, and Italy cushioned evening ramps once solar output faded after sunset.",
    ],
    "balanced_spring": [
        "Europe's synchronous Continental grid operates around 50.00 Hz across 24+ countries, sharing primary frequency reserves and cross-border balancing capacity.",
        "Under the EU merit-order market, zero-marginal-cost wind and solar dispatch first, while the last required generator (typically gas or coal) sets the clearing price.",
        "Expanding high-voltage interconnectors (Germany–Norway, Germany–France, France–Spain) reduces curtailment during wind surges and lowers peak backup needs.",
    ],
}

SCENARIO_FALLBACK_SOURCES: dict[str, list[dict[str, str]]] = {
    "dunkelflaute": [
        {"title": "SMARD (Bundesnetzagentur) — Electricity market in the fourth quarter of 2022", "url": "https://www.smard.de/page/en/topic-article/5892/210024"},
        {"title": "KIT IMK-TRO — Using weather regimes to better predict Dunkelflauten in Germany?", "url": "https://www.imktro.kit.edu/english/12085.php"},
    ],
    "storm_zeynep": [
        {"title": "ENTSO-E Transparency Platform — Wind Generation & Exports", "url": "https://transparency.entsoe.eu/"},
        {"title": "Fraunhofer ISE Energy-Charts — Wind Surges", "url": "https://energy-charts.info/"},
    ],
    "summer_heatwave": [
        {"title": "ENTSO-E Summer Outlook — Thermal Cooling & Solar Peaks", "url": "https://www.entsoe.eu/"},
        {"title": "Fraunhofer ISE — Solar Generation Telemetry", "url": "https://energy-charts.info/"},
    ],
    "balanced_spring": [
        {"title": "ENTSO-E — Continental Europe Synchronous Area", "url": "https://www.entsoe.eu/"},
        {"title": "EU Agency for the Cooperation of Energy Regulators (ACER)", "url": "https://www.acer.europa.eu/"},
    ],
}


# Scenarios whose briefing is hand-written from verified sources instead of a live search
# (date-filtered Tavily results for Dec 2022 were generic, and undated ones pulled in the
# Dec 2024 episode). These never trigger a paid call.
CURATED_ONLY_SCENARIOS = {"dunkelflaute"}


def scrub_html(raw: str) -> str:
    """Decode HTML entities (even double-encoded), strip HTML tags & markdown links, normalize spaces."""
    if not raw:
        return ""
    text = html.unescape(html.unescape(str(raw)))
    # Strip <script>...</script> or <style>...</style> blocks completely first
    text = re.sub(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = _TAG_RE.sub(" ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = _WS_RE.sub(" ", text).strip()
    return text


def _is_blocked_url(url: str) -> bool:
    low = (url or "").lower()
    return any(dom in low for dom in _BLOCKED_DOMAINS)


_ELLIPSIS_RE = re.compile(r"(?:\u2026|\.\.\.)")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_LEADIN_RE = re.compile(r"^(?:according to (?:the )?sources?,?\s*|the sources (?:say|indicate) that\s*)", re.IGNORECASE)


def _split_sentences(text: str) -> list[str]:
    """Split into sentences, dropping fragments that were truncated with an ellipsis."""
    out: list[str] = []
    for chunk in _ELLIPSIS_RE.split(text):
        # Whatever precedes an ellipsis is cut off; keep only its complete sentences
        parts = _SENT_SPLIT_RE.split(chunk.strip())
        for part in parts:
            part = part.strip()
            if part and part[-1] in ".!?":
                out.append(part)
    return out


def _trim_bullet(text: str, max_len: int = 240) -> str:
    """Return a complete sentence (or run of sentences) <= max_len, or "" if impossible.
    Never cuts mid-sentence and never emits a truncated '…' fragment."""
    cleaned = scrub_html(text).lstrip("-•*0123456789.) ").strip()
    cleaned = _LEADIN_RE.sub("", cleaned).strip()
    if cleaned:
        cleaned = cleaned[0].upper() + cleaned[1:]
    if not cleaned or _ELLIPSIS_RE.search(cleaned):
        return ""
    if cleaned[-1] not in ".!?":
        return ""
    if len(cleaned) <= max_len:
        return cleaned
    window = cleaned[:max_len]
    for sep in (". ", "! ", "? "):
        idx = window.rfind(sep)
        if idx >= 60:
            return window[: idx + 1].strip()
    return ""


def _mentions_other_year(text: str, allowed_years: set[str]) -> bool:
    years = set(_YEAR_RE.findall(text))
    return bool(years) and not years <= allowed_years


def extract_bullets(answer: str, results: list[dict[str, Any]], scenario_id: str) -> list[str]:
    sc = get_scenario(scenario_id)
    allowed_years = {str(y) for y in sc.get("tavily_years", [sc["date"][:4]])}
    candidates: list[str] = []
    clean_ans = scrub_html(answer)
    if clean_ans:
        for s in _split_sentences(clean_ans):
            if len(s) >= 28 and not _META_FILLER_RE.search(s):
                candidates.append(s)

    for item in results:
        if _is_blocked_url(str(item.get("url", ""))):
            continue
        snip = scrub_html(item.get("snippet", ""))
        if not snip:
            continue
        for s in _split_sentences(snip):
            if len(s) >= 34 and not _META_FILLER_RE.search(s):
                candidates.append(s)
                break

    bullets: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        b = _trim_bullet(c)
        key = b[:40].lower()
        if len(b) < 28 or key in seen or _META_FILLER_RE.search(b):
            continue
        if _mentions_other_year(b, allowed_years):
            continue
        seen.add(key)
        bullets.append(b)
        if len(bullets) >= 3:
            break

    if len(bullets) < 2:
        fallbacks = list(SCENARIO_FALLBACK_BULLETS.get(scenario_id, SCENARIO_FALLBACK_BULLETS["balanced_spring"]))
        for fb in fallbacks:
            key = fb[:40].lower()
            if key not in seen:
                bullets.append(fb)
                seen.add(key)
            if len(bullets) >= 3:
                break
    return bullets[:3]


class TavilyClient:
    def __init__(self, cache: LocalCache | None = None, allow_network: bool = True) -> None:
        load_dotenv()
        self.api_key = os.environ.get("TAVILY_API_KEY", "").strip()
        self.cache = cache or LocalCache()
        self.allow_network = allow_network

    def _search(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The single paid network call (isolated so tests can stub it)."""
        req = urllib.request.Request(
            TAVILY_ENDPOINT,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _clean_cached_payload(self, cached: dict[str, Any], scenario_id: str) -> dict[str, Any]:
        cleaned_sources = [
            s for s in (cached.get("sources") or []) if not _is_blocked_url(str(s.get("url", "")))
        ]
        raw_bullets = [
            b for b in (cached.get("bullets") or []) if b and not _META_FILLER_RE.search(str(b))
        ]
        bullets = extract_bullets(" ".join(str(b) for b in raw_bullets), [], scenario_id)
        return {
            **cached,
            "bullets": bullets,
            "sources": cleaned_sources or list(SCENARIO_FALLBACK_SOURCES.get(scenario_id, [])),
            "source": "cache",
        }

    def get_grid_context(
        self,
        scenario_id: str,
        force_refresh: bool = False,
        live_gate: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """One fixed, server-defined query per scenario (no client free text reaches Tavily),
        so at most 4 distinct searches can ever be made and all are served from cache."""
        sc = get_scenario(scenario_id)
        query = sc["tavily_query"]
        if sc["id"] in CURATED_ONLY_SCENARIOS:
            return {
                "scenario_id": sc["id"],
                "scenario_name": sc["name"],
                "query": query,
                "bullets": list(SCENARIO_FALLBACK_BULLETS[sc["id"]]),
                "sources": list(SCENARIO_FALLBACK_SOURCES[sc["id"]]),
                "elapsed_ms": 0.0,
                "source": "curated",
            }
        start_date = sc.get("tavily_start_date")
        end_date = sc.get("tavily_end_date")
        digest = hashlib.sha256(f"{sc['id']}|{query}|{start_date}|{end_date}".encode("utf-8")).hexdigest()[:16]
        cache_key = f"tavily_v3:{digest}"
        legacy_digest = hashlib.sha256(f"{sc['id']}|".encode("utf-8")).hexdigest()[:16]
        legacy_keys = [f"tavily_v2:{legacy_digest}", f"tavily_v1:{legacy_digest}"]

        if not force_refresh:
            cached = self.cache.get_tavily(cache_key)
            for lk in legacy_keys:
                cached = cached or self.cache.get_tavily(lk)
            if cached:
                return self._clean_cached_payload(cached, sc["id"])

        if self.allow_network and self.api_key and live_gate is not None and not live_gate():
            err_msg = "Live search rate limit reached"
        elif self.allow_network and self.api_key:
            payload = {
                "api_key": self.api_key,
                "query": query,
                "search_depth": "basic",
                "include_answer": True,
                "max_results": 5,
            }
            # Restrict to coverage published around the event (keeps later episodes out)
            if start_date:
                payload["start_date"] = start_date
            if end_date:
                payload["end_date"] = end_date
            t0 = time.monotonic()
            try:
                body = self._search(payload)
                elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
                results = [
                    {
                        "title": scrub_html(item.get("title", "")) or str(item.get("url", "")),
                        "url": str(item.get("url", "")),
                        "snippet": scrub_html(item.get("content", ""))[:320],
                    }
                    for item in (body.get("results") or [])
                    if not _is_blocked_url(str(item.get("url", "")))
                ][:4]
                bullets = extract_bullets(body.get("answer") or "", results, sc["id"])
                out = {
                    "scenario_id": sc["id"],
                    "scenario_name": sc["name"],
                    "query": query,
                    "date_range": [start_date, end_date],
                    "bullets": bullets,
                    "sources": [{"title": r["title"], "url": r["url"]} for r in results if r.get("url")][:3],
                    "elapsed_ms": elapsed_ms,
                    "source": "tavily",
                }
                self.cache.set_tavily(cache_key, query, out)
                return out
            except Exception as exc:
                err_msg = str(exc)
        else:
            err_msg = "Offline mode or TAVILY_API_KEY not configured"

        return {
            "scenario_id": sc["id"],
            "scenario_name": sc["name"],
            "query": query,
            "bullets": list(SCENARIO_FALLBACK_BULLETS.get(sc["id"], SCENARIO_FALLBACK_BULLETS["balanced_spring"])),
            "sources": list(SCENARIO_FALLBACK_SOURCES.get(sc["id"], SCENARIO_FALLBACK_SOURCES["balanced_spring"])),
            "elapsed_ms": 0.0,
            "source": "curated",
            "note": err_msg,
        }

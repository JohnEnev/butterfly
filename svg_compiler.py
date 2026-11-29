"""
Butterfly Semantic SVG Compiler & Offline Vector Fallbacks.

Parses F13 Espresso SVGs while preserving XML comments (e.g. <!--blade-->,
<!--hub-->, <!--rotor-->, <!--panel-->, <!--steam-->, <!--tower-->, <!--water-->),
sanitizes unsafe tags/attributes/URLs/CSS against XSS, namespaces IDs so multiple
SVGs coexist cleanly inline, avoids duplicate nested role tagging, and groups
disconnected wind rotor blades + hub into ONE rigid `.bf-rotor-assembly` pivoted
precisely at the hub center `(cx, cy)` so blades never detach while rotating!

Pure Python stdlib only.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

FORBIDDEN_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "applet",
    "audio",
    "video",
    "meta",
    "link",
    "base",
}

ROLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "rotor",
        (
            "blade",
            "rotor",
            "propeller",
            "spinner",
            "hub",
            "vane",
            "fan",
            "windmill",
            "impeller",
        ),
    ),
    (
        "steam",
        (
            "steam",
            "plume",
            "smoke",
            "vapor",
            "cloud",
            "exhaust",
            "mist",
            "fume",
            "puff",
        ),
    ),
    (
        "energy",
        (
            "panel",
            "solar",
            "photovoltaic",
            "cell",
            "glow",
            "light",
            "lamp",
            "window",
            "flame",
            "fire",
            "spark",
            "core",
            "coil",
            "beam",
            "led",
            "screen",
            "turbine",
            "generator",
            "grid",
        ),
    ),
    (
        "water",
        (
            "water",
            "reservoir",
            "river",
            "spillway",
            "sluice",
            "wave",
            "stream",
            "waterfall",
            "lake",
            "pool",
            "foam",
            "cascade",
            "intake",
        ),
    ),
    (
        "structure",
        (
            "tower",
            "cooling",
            "dam",
            "wall",
            "concrete",
            "chimney",
            "stack",
            "nacelle",
            "mast",
            "pole",
            "building",
            "hall",
            "roof",
            "pipe",
            "duct",
            "frame",
            "support",
            "strut",
            "body",
            "pillar",
            "facade",
        ),
    ),
    (
        "base",
        (
            "base",
            "plinth",
            "foundation",
            "ground",
            "terrain",
            "hill",
            "rock",
            "cliff",
            "grass",
            "tree",
            "shadow",
            "platform",
            "sea",
            "ocean",
            "pad",
        ),
    ),
]

_DANGEROUS_URL_RE = re.compile(
    r"^\s*(?:javascript:|vbscript:|data:(?!image/(?:png|jpeg|webp);base64,)|https?://|//)",
    re.IGNORECASE,
)
_STYLE_DANGEROUS_RE = re.compile(
    r"(?:javascript\s*:|expression\s*\(|@import|url\s*\(\s*['\"]?\s*(?:https?:|//|javascript:|data:text))",
    re.IGNORECASE,
)
_URL_ID_REF_RE = re.compile(r"url\(\s*#([A-Za-z0-9_.:-]+)\s*\)")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _local_tag(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def classify_semantic_part(comment_text: str) -> tuple[str, str]:
    """Return (normalized_part_name, semantic_role) for an Espresso XML comment."""
    normalized = " ".join(comment_text.strip().lower().split())
    if not normalized:
        return "", "detail"
    for role, keywords in ROLE_KEYWORDS:
        for kw in keywords:
            if kw in normalized:
                return normalized, role
    return normalized, "detail"


def _add_classes(elem: ET.Element, new_classes: list[str]) -> None:
    existing = elem.attrib.get("class", "").split()
    for cls in new_classes:
        if cls and cls not in existing:
            existing.append(cls)
    if existing:
        elem.attrib["class"] = " ".join(existing)


def _remove_classes(elem: ET.Element, drop_classes: set[str]) -> None:
    existing = [c for c in elem.attrib.get("class", "").split() if c not in drop_classes]
    if existing:
        elem.attrib["class"] = " ".join(existing)
    elif "class" in elem.attrib:
        del elem.attrib["class"]


def _extract_svg_fragment(raw_text: str) -> str:
    text = raw_text.strip()
    if "<svg" in text and "</svg>" in text:
        start = text.index("<svg")
        end = text.rindex("</svg>") + len("</svg>")
        return text[start:end]
    return text


def _sanitize_style_text(css_text: str) -> str:
    cleaned = re.sub(r"@import[^;]*;?", "", css_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"expression\s*\([^)]*\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"javascript\s*:[^;\"')]*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"url\s*\(\s*['\"]?\s*(?:https?:|//|javascript:|data:text)[^)]*\)",
        "none",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _bbox_center_of_element(elem: ET.Element) -> tuple[float, float] | None:
    """Compute approximate (cx, cy) from geometric coordinates inside elem."""
    xs: list[float] = []
    ys: list[float] = []
    for node in elem.iter():
        tag = _local_tag(node.tag)
        if tag == "circle":
            try:
                cx = float(node.attrib.get("cx", "0"))
                cy = float(node.attrib.get("cy", "0"))
                r = float(node.attrib.get("r", "0"))
                xs.extend([cx - r, cx + r])
                ys.extend([cy - r, cy + r])
            except ValueError:
                pass
        elif tag == "path":
            nums = [float(n) for n in _NUM_RE.findall(node.attrib.get("d", ""))]
            for i in range(0, len(nums) - 1, 2):
                xs.append(nums[i])
                ys.append(nums[i + 1])
        elif tag in ("polygon", "polyline"):
            nums = [float(n) for n in _NUM_RE.findall(node.attrib.get("points", ""))]
            for i in range(0, len(nums) - 1, 2):
                xs.append(nums[i])
                ys.append(nums[i + 1])
    if not xs or not ys:
        return None
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def _assemble_rigid_rotor(root: ET.Element) -> tuple[float, float] | None:
    """
    Wrap all top-level wind rotor components (blades + hub) into a single rigid
    <g class="bf-rotor-assembly"> pivoted around the exact hub center (cx, cy),
    and strip per-blade `bf-role-rotor` animation classes so blades never detach!
    """
    rotor_top_children: list[ET.Element] = []
    hub_candidates: list[ET.Element] = []

    for child in list(root):
        has_rotor = False
        for desc in child.iter():
            if desc.attrib.get("data-role") == "rotor":
                has_rotor = True
                part = (desc.attrib.get("data-part") or "").lower()
                if "hub" in part or "spinner" in part:
                    hub_candidates.append(desc)
        if has_rotor:
            rotor_top_children.append(child)

    if not rotor_top_children:
        return None

    # Determine exact hub pivot (prefer explicit <!--hub--> part; else circle inside rotor; else rotor centroid)
    pivot: tuple[float, float] | None = None
    for hc in hub_candidates:
        pivot = _bbox_center_of_element(hc)
        if pivot:
            break
    if not pivot:
        for ch in rotor_top_children:
            for desc in ch.iter():
                if _local_tag(desc.tag) == "circle":
                    pivot = _bbox_center_of_element(desc)
                    if pivot:
                        break
            if pivot:
                break
    if not pivot:
        pts: list[tuple[float, float]] = []
        for ch in rotor_top_children:
            c = _bbox_center_of_element(ch)
            if c:
                pts.append(c)
        if pts:
            pivot = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    if not pivot:
        return None

    cx, cy = round(pivot[0], 1), round(pivot[1], 1)

    # Strip individual `bf-role-rotor` classes from inner elements to prevent double/detached spinning
    for ch in rotor_top_children:
        for desc in ch.iter():
            _remove_classes(desc, {"bf-role-rotor"})

    # Insert one rigid `<g class="bf-rotor-assembly">` at the position of the first rotor component
    first_idx = list(root).index(rotor_top_children[0])
    assembly = ET.Element(
        f"{{{SVG_NS}}}g",
        {
            "class": "bf-part bf-rotor-assembly",
            "data-role": "rotor",
            "data-part": "rotor assembly",
            "data-pivot-x": f"{cx}",
            "data-pivot-y": f"{cy}",
            "style": f"transform-box: view-box; transform-origin: {cx}px {cy}px;",
        },
    )
    for ch in rotor_top_children:
        root.remove(ch)
        assembly.append(ch)
    root.insert(first_idx, assembly)
    return (cx, cy)


def compile_svg(
    raw_svg: str,
    id_prefix: str = "bf",
    preserve_style: bool = True,
    root_class: str = "bf-espresso-svg",
) -> dict[str, Any]:
    """
    Sanitize and semantically compile an Espresso SVG string.

    Returns:
      - svg: sanitized, ID-namespaced SVG markup
      - viewBox, width, height
      - part_counts, role_counts, component_count, path_count, text_labels
      - rotor_pivot: [cx, cy] if a rigid rotor assembly was built, else None
      - sanitized_removed: count of stripped XSS vectors / unsafe attributes
    """
    fragment = _extract_svg_fragment(raw_svg)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(fragment, parser=parser)

    if _local_tag(root.tag) != "svg":
        raise ValueError("Root element is not <svg>")

    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "_", id_prefix).strip("_") or "bf"
    sanitized_removed = 0
    part_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {
        "rotor": 0,
        "steam": 0,
        "energy": 0,
        "water": 0,
        "structure": 0,
        "base": 0,
        "detail": 0,
    }
    text_labels: list[str] = []

    def walk(elem: ET.Element) -> None:
        nonlocal sanitized_removed

        # Sanitize attributes
        for attr_key in list(elem.attrib.keys()):
            attr_local = _local_tag(attr_key)
            attr_val = elem.attrib[attr_key]

            if attr_local.startswith("on"):
                del elem.attrib[attr_key]
                sanitized_removed += 1
                continue

            if attr_local in ("href", "src", "action", "formaction"):
                if _DANGEROUS_URL_RE.match(attr_val):
                    del elem.attrib[attr_key]
                    sanitized_removed += 1
                    continue

            if attr_local == "style":
                if _STYLE_DANGEROUS_RE.search(attr_val):
                    elem.attrib[attr_key] = _sanitize_style_text(attr_val)
                    sanitized_removed += 1

        # Collect text labels (for Europe map & charts)
        if _local_tag(elem.tag) == "text":
            txt = "".join(elem.itertext()).strip()
            if txt:
                text_labels.append(txt)

        # Inspect children: stamp each comment ONCE on the immediately following element
        pending_comment: str | None = None
        own_comment: str | None = None
        stamped_any_child = False

        for child in list(elem):
            if child.tag is ET.Comment:
                comment_txt = (child.text or "").strip()
                if comment_txt:
                    pending_comment = comment_txt
                    if not own_comment:
                        own_comment = comment_txt
                elem.remove(child)
                continue

            child_local = _local_tag(child.tag)
            if child_local in FORBIDDEN_TAGS:
                elem.remove(child)
                sanitized_removed += 1
                pending_comment = None
                continue

            if child_local == "style":
                if preserve_style:
                    orig = child.text or ""
                    cleaned = _sanitize_style_text(orig)
                    if cleaned != orig:
                        sanitized_removed += 1
                    child.text = cleaned
                else:
                    elem.remove(child)
                    sanitized_removed += 1
                pending_comment = None
                continue

            if pending_comment and child_local in ("g", "path", "polygon", "rect", "circle", "ellipse", "polyline"):
                part_name, role = classify_semantic_part(pending_comment)
                if part_name:
                    child.attrib["data-part"] = part_name
                    child.attrib["data-role"] = role
                    _add_classes(child, ["bf-part", f"bf-role-{role}"])
                    part_counts[part_name] = part_counts.get(part_name, 0) + 1
                    role_counts[role] = role_counts.get(role, 0) + 1
                    stamped_any_child = True
                pending_comment = None

            walk(child)

        # Only tag the enclosing <g> if NO child already received the comment
        if own_comment and not stamped_any_child and _local_tag(elem.tag) == "g" and "data-role" not in elem.attrib:
            part_name, role = classify_semantic_part(own_comment)
            if part_name:
                elem.attrib["data-part"] = part_name
                elem.attrib["data-role"] = role
                _add_classes(elem, ["bf-part", f"bf-role-{role}"])
                part_counts[part_name] = part_counts.get(part_name, 0) + 1
                role_counts[role] = role_counts.get(role, 0) + 1

    walk(root)

    # Assemble wind rotor components into one rigid hub-pivoted group (zero detachment!)
    rotor_pivot = _assemble_rigid_rotor(root)

    # Namespace IDs and rewrite internal url(#...) and #id references
    id_map: dict[str, str] = {}
    for elem in root.iter():
        if "id" in elem.attrib:
            old_id = elem.attrib["id"]
            if old_id:
                new_id = f"{safe_prefix}__{old_id}"
                id_map[old_id] = new_id
                elem.attrib["id"] = new_id

    if id_map:
        def _replace_url(match: re.Match[str]) -> str:
            ref = match.group(1)
            return f"url(#{id_map.get(ref, ref)})"

        for elem in root.iter():
            for attr_key, attr_val in list(elem.attrib.items()):
                if "url(#" in attr_val:
                    elem.attrib[attr_key] = _URL_ID_REF_RE.sub(_replace_url, attr_val)
                elif _local_tag(attr_key) == "href" and attr_val.startswith("#"):
                    ref = attr_val[1:]
                    if ref in id_map:
                        elem.attrib[attr_key] = f"#{id_map[ref]}"

    # Ensure viewBox exists and root carries semantic class
    view_box = root.attrib.get("viewBox")
    width = root.attrib.get("width", "")
    height = root.attrib.get("height", "")
    if not view_box:
        w_num = re.sub(r"[^0-9.]", "", width) or "1024"
        h_num = re.sub(r"[^0-9.]", "", height) or "1024"
        view_box = f"0 0 {w_num} {h_num}"
        root.attrib["viewBox"] = view_box

    _add_classes(root, [root_class])

    path_count = sum(
        1
        for el in root.iter()
        if _local_tag(el.tag) in ("path", "polygon", "rect", "circle", "ellipse", "polyline", "line")
    )
    component_count = sum(part_counts.values())

    svg_out = ET.tostring(root, encoding="unicode")
    return {
        "svg": svg_out,
        "viewBox": view_box,
        "width": width,
        "height": height,
        "part_counts": part_counts,
        "role_counts": role_counts,
        "component_count": component_count,
        "path_count": path_count,
        "text_labels": text_labels,
        "rotor_pivot": list(rotor_pivot) if rotor_pivot else None,
        "sanitized_removed": sanitized_removed,
    }


# ---------------------------------------------------------------------------
# Crisp Procedural Fallback SVGs (Used Offline Before `prewarm.py` Runs)
# ---------------------------------------------------------------------------

def build_fallback_europe_map_svg() -> str:
    """Clean stylized vector Map of Europe with real <text> labels for all 6 grid nodes."""
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 680">
  <defs>
    <radialGradient id="seaGrad" cx="50%" cy="45%" r="65%">
      <stop offset="0%" stop-color="#112238"/>
      <stop offset="100%" stop-color="#09121e"/>
    </radialGradient>
  </defs>
  <!--sea background-->
  <rect x="0" y="0" width="920" height="680" fill="url(#seaGrad)" rx="16"/>
  <!--uk neighbor context-->
  <path d="M180,235 L218,212 L242,265 L252,326 L210,348 L175,320 Z" fill="#18273c" stroke="#293d59" stroke-width="1.5"/>
  <!--sweden finland context-->
  <path d="M476,82 L532,74 L558,158 L536,246 L486,254 L468,186 Z" fill="#18273c" stroke="#293d59" stroke-width="1.5"/>
  <!--balkans context-->
  <path d="M542,418 L665,425 L690,518 L610,552 L548,492 Z" fill="#18273c" stroke="#293d59" stroke-width="1.5"/>
  <!--norway-->
  <g>
    <path d="M398,176 L435,96 L485,68 L494,108 L466,184 L448,236 L402,238 L382,208 Z" fill="#1a4b5c" stroke="#38bdf8" stroke-width="2"/>
    <text x="434" y="168" fill="#e2f1ff" font-family="Inter, system-ui, sans-serif" font-size="17" font-weight="700" text-anchor="middle">Norway</text>
  </g>
  <!--germany-->
  <g>
    <path d="M388,274 L468,268 L504,296 L498,376 L474,412 L408,414 L382,374 L374,312 Z" fill="#1e3a5f" stroke="#60a5fa" stroke-width="2.2"/>
    <text x="440" y="348" fill="#f8fafc" font-family="Inter, system-ui, sans-serif" font-size="19" font-weight="700" text-anchor="middle">Germany</text>
  </g>
  <!--poland-->
  <g>
    <path d="M506,282 L614,274 L636,348 L602,398 L516,396 L498,354 Z" fill="#2c354f" stroke="#94a3b8" stroke-width="2"/>
    <text x="566" y="344" fill="#e2e8f0" font-family="Inter, system-ui, sans-serif" font-size="18" font-weight="700" text-anchor="middle">Poland</text>
  </g>
  <!--france-->
  <g>
    <path d="M238,376 L328,342 L384,368 L398,432 L368,488 L284,494 L244,448 Z" fill="#273259" stroke="#a78bfa" stroke-width="2"/>
    <text x="320" y="426" fill="#f1f5f9" font-family="Inter, system-ui, sans-serif" font-size="18" font-weight="700" text-anchor="middle">France</text>
  </g>
  <!--spain-->
  <g>
    <path d="M138,494 L268,486 L296,524 L266,606 L162,614 L126,564 Z" fill="#3a3340" stroke="#f59e0b" stroke-width="2"/>
    <text x="208" y="556" fill="#fef3c7" font-family="Inter, system-ui, sans-serif" font-size="18" font-weight="700" text-anchor="middle">Spain</text>
  </g>
  <!--italy-->
  <g>
    <path d="M412,442 L488,442 L512,482 L546,544 L568,588 L536,612 L494,554 L448,506 L418,478 Z" fill="#243c4d" stroke="#2dd4bf" stroke-width="2"/>
    <text x="484" y="514" fill="#e2e8f0" font-family="Inter, system-ui, sans-serif" font-size="18" font-weight="700" text-anchor="middle">Italy</text>
  </g>
</svg>"""


def build_fallback_plant_svg(plant_id: str) -> str:
    """Isometric geometric fallback power plant SVGs with authentic Espresso-style semantic comments."""
    if plant_id == "wind":
        return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <!--ocean base-->
  <ellipse cx="120" cy="206" rx="74" ry="18" fill="#164e63" opacity="0.7"/>
  <!--turbine tower-->
  <g>
    <polygon points="114,202 126,202 123,82 117,82" fill="#e2e8f0"/>
    <rect x="111" y="192" width="18" height="12" rx="3" fill="#f59e0b"/>
  </g>
  <!--nacelle body-->
  <g>
    <rect x="108" y="72" width="28" height="14" rx="6" fill="#cbd5e1"/>
  </g>
  <!--wind turbine rotor blades-->
  <g>
    <path d="M120,79 L115,20 L125,20 Z" fill="#f8fafc" stroke="#38bdf8" stroke-width="1.5"/>
    <path d="M120,79 L172,107 L167,116 Z" fill="#f8fafc" stroke="#38bdf8" stroke-width="1.5"/>
    <path d="M120,79 L68,107 L73,116 Z" fill="#f8fafc" stroke="#38bdf8" stroke-width="1.5"/>
  </g>
  <!--hub-->
  <circle cx="120" cy="79" r="7" fill="#38bdf8"/>
</svg>"""

    if plant_id == "solar":
        return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <!--ground platform-->
  <polygon points="120,210 212,164 120,122 28,164" fill="#1e293b" stroke="#334155" stroke-width="2"/>
  <!--support frame-->
  <g>
    <rect x="74" y="148" width="8" height="28" fill="#94a3b8"/>
    <rect x="156" y="148" width="8" height="28" fill="#94a3b8"/>
  </g>
  <!--solar panel array-->
  <g>
    <polygon points="48,142 122,94 196,126 122,174" fill="#0ea5e9" stroke="#f59e0b" stroke-width="2.5"/>
    <line x1="85" y1="118" x2="159" y2="150" stroke="#e0f2fe" stroke-width="1.6"/>
    <line x1="85" y1="158" x2="159" y2="110" stroke="#e0f2fe" stroke-width="1.6"/>
    <line x1="66" y1="130" x2="140" y2="162" stroke="#bae6fd" stroke-width="1.1"/>
    <line x1="104" y1="106" x2="178" y2="138" stroke="#bae6fd" stroke-width="1.1"/>
  </g>
  <!--sunbeam glow-->
  <g>
    <circle cx="182" cy="56" r="18" fill="#fbbf24" opacity="0.9"/>
    <circle cx="182" cy="56" r="28" fill="#fbbf24" opacity="0.22"/>
  </g>
</svg>"""

    if plant_id == "nuclear":
        return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <!--concrete base-->
  <ellipse cx="120" cy="204" rx="78" ry="18" fill="#1e293b"/>
  <!--cooling tower steam plume-->
  <g>
    <circle cx="118" cy="52" r="20" fill="#e2e8f0" opacity="0.72"/>
    <circle cx="138" cy="40" r="16" fill="#cbd5e1" opacity="0.58"/>
    <circle cx="102" cy="44" r="14" fill="#f1f5f9" opacity="0.62"/>
  </g>
  <!--cooling tower structure-->
  <g>
    <path d="M72,198 Q92,132 88,74 L152,74 Q148,132 168,198 Z" fill="#cbd5e1" stroke="#64748b" stroke-width="2"/>
    <ellipse cx="120" cy="74" rx="32" ry="7" fill="#475569"/>
  </g>
  <!--reactor core dome glow-->
  <g>
    <path d="M148,196 L148,154 A24,24 0 0,1 196,154 L196,196 Z" fill="#8b5cf6" opacity="0.88"/>
    <rect x="164" y="168" width="16" height="14" rx="2" fill="#e9d5ff"/>
  </g>
</svg>"""

    if plant_id == "gas":
        return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <!--plant foundation-->
  <polygon points="120,210 208,168 120,128 32,168" fill="#1e293b"/>
  <!--exhaust steam-->
  <g>
    <circle cx="152" cy="46" r="14" fill="#fed7aa" opacity="0.65"/>
    <circle cx="166" cy="34" r="11" fill="#fdba74" opacity="0.45"/>
  </g>
  <!--turbine hall building-->
  <g>
    <polygon points="56,164 126,196 126,136 56,104" fill="#475569" stroke="#94a3b8" stroke-width="1.5"/>
    <polygon points="126,196 184,168 184,108 126,136" fill="#334155" stroke="#94a3b8" stroke-width="1.5"/>
    <polygon points="56,104 114,76 184,108 126,136" fill="#64748b"/>
    <rect x="142" y="56" width="20" height="62" rx="4" fill="#cbd5e1"/>
  </g>
  <!--gas turbine flame window-->
  <g>
    <rect x="74" y="132" width="16" height="24" rx="3" fill="#fb923c"/>
    <rect x="98" y="142" width="16" height="24" rx="3" fill="#f97316"/>
  </g>
</svg>"""

    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">
  <!--cliff rock base-->
  <polygon points="22,196 22,92 84,74 84,196" fill="#334155"/>
  <polygon points="156,196 156,74 218,92 218,196" fill="#334155"/>
  <!--reservoir water-->
  <g>
    <polygon points="74,90 166,90 158,118 82,118" fill="#0ea5e9"/>
    <path d="M96,118 L108,188 L132,188 L144,118 Z" fill="#38bdf8" opacity="0.9"/>
    <ellipse cx="120" cy="196" rx="74" ry="16" fill="#0284c7" opacity="0.82"/>
  </g>
  <!--concrete dam wall-->
  <g>
    <polygon points="72,102 168,102 178,190 144,190 138,118 102,118 96,190 62,190" fill="#cbd5e1" stroke="#64748b" stroke-width="2"/>
  </g>
  <!--hydro turbine energy light-->
  <g>
    <circle cx="120" cy="110" r="5" fill="#2dd4bf"/>
  </g>
</svg>"""


def build_fallback_mix_chart_svg(
    baseline_gw: dict[str, float],
    simulated_gw: dict[str, float],
    scenario_name: str = "German Electricity Supply Mix",
) -> str:
    """Clean fallback stacked bar SVG with 5 crisp series (Wind, Solar, Nuclear+Hydro, Gas, Coal)."""
    def _agg(d: dict[str, float]) -> dict[str, float]:
        return {
            "wind": float(d.get("wind", 0.0)),
            "solar": float(d.get("solar", 0.0)),
            "nuc_hydro": float(d.get("nuclear", 0.0)) + float(d.get("hydro", 0.0)),
            "gas": float(d.get("gas", 0.0)),
            "coal": float(d.get("coal", 0.0)),
        }

    b_agg = _agg(baseline_gw)
    s_agg = _agg(simulated_gw)
    order = [
        ("wind", "Wind", "#38bdf8"),
        ("solar", "Solar", "#f59e0b"),
        ("nuc_hydro", "Nuclear+Hydro", "#a78bfa"),
        ("gas", "Gas", "#fb923c"),
        ("coal", "Coal", "#ef4444"),
    ]
    base_total = max(1.0, sum(b_agg.values()))
    sim_total = max(1.0, sum(s_agg.values()))
    max_total = max(base_total, sim_total, 70.0)

    chart_top = 56.0
    chart_h = 200.0

    def _bar_rects(x: float, data: dict[str, float]) -> str:
        y_cursor = chart_top + chart_h
        parts: list[str] = []
        for k, label, color in order:
            val = max(0.0, float(data.get(k, 0.0)))
            if val <= 0.05:
                continue
            h = (val / max_total) * chart_h
            y_cursor -= h
            parts.append(
                f'<rect x="{x:.1f}" y="{y_cursor:.1f}" width="120" height="{h:.1f}" fill="{color}" rx="2"/>'
            )
            if h >= 16:
                parts.append(
                    f'<text x="{x + 60:.1f}" y="{y_cursor + h / 2 + 4:.1f}" fill="#0b1220" '
                    f'font-family="Inter, system-ui, sans-serif" font-size="11" font-weight="700" '
                    f'text-anchor="middle">{label} {val:.1f}</text>'
                )
        return "\n    ".join(parts)

    legend_items: list[str] = []
    for idx, (_, label, color) in enumerate(order):
        lx = 420
        ly = 78 + idx * 30
        legend_items.append(
            f'<rect x="{lx}" y="{ly - 10}" width="12" height="12" rx="3" fill="{color}"/>'
            f'<text x="{lx + 18}" y="{ly}" fill="#1e293b" font-family="Inter, system-ui, sans-serif" font-size="12" font-weight="600">{label}</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 310">
  <rect x="0" y="0" width="600" height="310" rx="10" fill="#ffffff"/>
  <text x="24" y="32" fill="#0f172a" font-family="Inter, system-ui, sans-serif" font-size="15" font-weight="700">German Electricity Supply Mix (GW): Baseline vs What-If</text>
  <line x1="48" y1="256" x2="394" y2="256" stroke="#94a3b8" stroke-width="1.5"/>
  <g>
    {_bar_rects(76.0, b_agg)}
  </g>
  <g>
    {_bar_rects(234.0, s_agg)}
  </g>
  <text x="136" y="280" fill="#475569" font-family="Inter, system-ui, sans-serif" font-size="12" font-weight="600" text-anchor="middle">Baseline ({base_total:.1f} GW)</text>
  <text x="294" y="280" fill="#0284c7" font-family="Inter, system-ui, sans-serif" font-size="12" font-weight="700" text-anchor="middle">What-If ({sim_total:.1f} GW)</text>
  <g>
    {"".join(legend_items)}
  </g>
</svg>"""

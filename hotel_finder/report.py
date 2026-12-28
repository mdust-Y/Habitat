"""生成可下载、可打印的行程酒店报告（自包含 HTML，内置静态地图页）。

报告不需要外部资源：底图瓦片在生成时下载并以 data URI 嵌入，点位、路线、
图例和文字都在同一个 HTML 文件里，离线也能打开；联网时底图也会随文件保存。
"""

from __future__ import annotations

import base64
import json
import math
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

from .geo import CITIES
from .sources import CST, USER_AGENT

REPORT_MAP_WIDTH = 1000
REPORT_MAP_HEIGHT = 540
REPORT_MAP_PADDING = 74
REPORT_TOP_N = 10
LEAFLET_DIR = Path(__file__).resolve().parent.parent / "web" / "vendor" / "leaflet"

CITY_COLORS = {
    key: str(city.get("color_deep") or city.get("color") or "#b7462b")
    for key, city in CITIES.items()
}
UNIT_COLOR = "#1f2c26"
SEARCHED_COLOR = "#2563eb"
HUB_COLOR = "#a96118"
HUB_TYPE_LABELS = {"airport": "机场", "railway": "火车站"}

TILE_PROVIDERS = (
    {
        "id": "osm",
        "name": "OpenStreetMap",
        "url": "https://tile.openstreetmap.de/{z}/{x}/{y}.png",
        "attribution": "© OpenStreetMap contributors",
    },
    {
        "id": "esri",
        "name": "Esri Light Gray",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        "attribution": "Tiles © Esri — Esri, HERE, Garmin, © OpenStreetMap contributors",
    },
)

_TILE_CACHE: dict[tuple[str, int, int, int], tuple[bytes, str]] = {}
_TILE_CACHE_LOCK = threading.Lock()


def _esc(value: Any) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def _fmt_km(value: Any) -> str:
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return "—"


def _normalize_weight(value: Any) -> float:
    try:
        weight = float(value)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(weight):
        return 1.0
    return max(0.0, min(5.0, round(weight, 2)))


def _unit_weight(unit: dict[str, Any]) -> float:
    return _normalize_weight(unit.get("weight", 1.0))


def _fmt_weight(value: Any) -> str:
    text = f"{_normalize_weight(value):.2f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def _weight_note(unit: dict[str, Any]) -> str:
    weight = _unit_weight(unit)
    return f"（节点权重 ×{_fmt_weight(weight)}）" if abs(weight - 1.0) > 1e-9 else ""


def _weight_badge(unit: dict[str, Any]) -> str:
    weight = _unit_weight(unit)
    if abs(weight - 1.0) < 1e-9:
        return ""
    return f'<span class="weight-tag" title="节点权重（默认 1.0）">×{_fmt_weight(weight)}</span>'


def _fmt_price(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if abs(number - round(number)) < 1e-9:
        return f"¥{int(round(number)):,}"
    return f"¥{number:,.2f}"


def _price_for(prices: dict[str, Any] | None, city_key: str, name: Any) -> dict[str, Any] | None:
    if not isinstance(prices, dict):
        return None
    results = prices.get("results") or {}
    if not isinstance(results, dict):
        return None
    info = results.get(f"{city_key}|{name}")
    return info if isinstance(info, dict) else None


def _price_note_html(info: dict[str, Any] | None) -> str:
    if not info:
        return ""
    if info.get("price") is None:
        return '<small class="price-note is-empty">今晚暂无公开参考价</small>'
    source = info.get("source") or "百度地图公开参考价"
    return (
        '<small class="price-note">今晚 2 人 / 1 晚 '
        f'<b>{_esc(_fmt_price(info.get("price")))} 起</b>'
        f'<span>{_esc(source)}</span></small>'
    )


def _fmt_number(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def _fmt_duration(value: Any) -> str:
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return "—"
    if minutes < 60:
        return f"{round(minutes)} 分钟"
    hours = int(minutes // 60)
    rest = round(minutes % 60)
    return f"{hours} 小时 {rest} 分" if rest else f"{hours} 小时"


def _format_time(iso_value: Any) -> str:
    try:
        moment = datetime.fromisoformat(str(iso_value))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=CST)
        return moment.astimezone(CST).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(iso_value or "—")


def _safe_ctrip_url(value: Any) -> str:
    text = str(value or "").strip()
    try:
        parsed = urllib.parse.urlparse(text)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (host == "hotels.ctrip.com" or host.endswith(".ctrip.com")):
        return text
    return ""


def _preference_gap(hotel: dict[str, Any], prefs: dict[str, Any]) -> str:
    if hotel.get("dataSource") == "baidu":
        return ""
    score = hotel.get("score")
    if score in (None, ""):
        return ""
    min_rating = float(prefs.get("minRating", 4.5))
    min_reviews = int(prefs.get("minReviews", 30))
    try:
        score_value = float(score)
    except (TypeError, ValueError):
        return ""
    if score_value < min_rating:
        return f"评分 {score_value:.1f}，低于当前门槛 {min_rating:.1f}"
    try:
        review_value = int(hotel.get("review_count") or 0)
    except (TypeError, ValueError):
        review_value = 0
    if review_value < min_reviews:
        return f"点评数 {review_value} 条，少于当前门槛 {min_reviews} 条"
    return ""


def _rating_text(hotel: dict[str, Any]) -> str:
    if hotel.get("score") is None:
        return "地图检索 · 暂无评分"
    return f"{float(hotel['score']):.1f} 分 · {_fmt_number(hotel.get('review_count'))} 条点评"


def _hotel_link(hotel: dict[str, Any], city_name: str) -> tuple[str, str]:
    if hotel.get("dataSource") == "baidu" or (hotel.get("ratingMissing") and hotel.get("source") == "baidu"):
        query = urllib.parse.quote(f"{hotel.get('name') or ''} {city_name}")
        return f"https://map.baidu.com/search/{query}", "百度地图查看"
    href = _safe_ctrip_url(hotel.get("url"))
    if href:
        return href, "携程详情"
    return "", ""


def _project_px(lat: float, lng: float, zoom: int) -> tuple[float, float]:
    scale = 256.0 * (2 ** zoom)
    x = (lng + 180.0) / 360.0 * scale
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * scale
    return x, y


def _fit_view(points: list[tuple[float, float]]) -> tuple[int, float, float] | None:
    if not points:
        return None
    for zoom in range(15, 6, -1):
        projected = [_project_px(lat, lng, zoom) for lat, lng in points]
        xs = [point[0] for point in projected]
        ys = [point[1] for point in projected]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        if span_x <= REPORT_MAP_WIDTH - 2 * REPORT_MAP_PADDING and span_y <= REPORT_MAP_HEIGHT - 2 * REPORT_MAP_PADDING:
            left = (min(xs) + max(xs)) / 2.0 - REPORT_MAP_WIDTH / 2.0
            top = (min(ys) + max(ys)) / 2.0 - REPORT_MAP_HEIGHT / 2.0
            return zoom, left, top
    zoom = 7
    projected = [_project_px(lat, lng, zoom) for lat, lng in points]
    xs = [point[0] for point in projected]
    ys = [point[1] for point in projected]
    return zoom, (min(xs) + max(xs)) / 2.0 - REPORT_MAP_WIDTH / 2.0, (min(ys) + max(ys)) / 2.0 - REPORT_MAP_HEIGHT / 2.0


def _tile_coords(zoom: int, left: float, top: float) -> list[tuple[int, int]]:
    count = 2 ** zoom
    min_tx = math.floor(left / 256)
    max_tx = math.floor((left + REPORT_MAP_WIDTH - 1) / 256)
    min_ty = max(0, math.floor(top / 256))
    max_ty = min(count - 1, math.floor((top + REPORT_MAP_HEIGHT - 1) / 256))
    tiles: list[tuple[int, int]] = []
    for ty in range(min_ty, max_ty + 1):
        for tx in range(min_tx, max_tx + 1):
            tiles.append((tx % count, ty))
    return tiles


def _fetch_tile(provider_id: str, zoom: int, x: int, y: int) -> tuple[bytes, str] | None:
    cache_key = (provider_id, zoom, x, y)
    with _TILE_CACHE_LOCK:
        cached = _TILE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    provider = next((item for item in TILE_PROVIDERS if item["id"] == provider_id), None)
    if provider is None:
        return None
    url = provider["url"].format(z=zoom, x=x, y=y)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "image/png,image/jpeg,image/*,*/*;q=0.8",
            "Referer": "http://127.0.0.1:8765/",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=9) as response:
            raw = response.read(700_000)
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    except Exception:
        return None
    if len(raw) < 100:
        return None
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    elif raw[:2] == b"\xff\xd8":
        mime = "image/jpeg"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        mime = "image/webp"
    elif content_type.startswith("image/"):
        mime = content_type
    else:
        return None
    result = (raw, mime)
    with _TILE_CACHE_LOCK:
        if len(_TILE_CACHE) > 800:
            _TILE_CACHE.clear()
        _TILE_CACHE[cache_key] = result
    return result


def _load_tiles(zoom: int, tiles: list[tuple[int, int]]) -> tuple[dict[tuple[int, int], tuple[bytes, str, dict[str, Any]]], list[dict[str, Any]]]:
    loaded: dict[tuple[int, int], tuple[bytes, str, dict[str, Any]]] = {}
    providers: list[dict[str, Any]] = []
    for provider in TILE_PROVIDERS:
        missing = [tile for tile in tiles if tile not in loaded]
        if not missing:
            break
        try:
            with ThreadPoolExecutor(max_workers=min(8, len(missing))) as pool:
                results = list(pool.map(lambda tile: _fetch_tile(provider["id"], zoom, tile[0], tile[1]), missing))
        except Exception:
            results = [None] * len(missing)
        used = False
        for tile, result in zip(missing, results):
            if result:
                loaded[tile] = (result[0], result[1], provider)
                used = True
        if used:
            providers.append(provider)
    return loaded, providers


def _pin_svg(x: float, y: float, color: str, label: str, title: str, radius: int = 15) -> str:
    return (
        f'<g transform="translate({x:.1f} {y:.1f})">'
        f"<title>{_esc(title)}</title>"
        f'<path d="M0 0 C -2 -6 -{radius} -18 -{radius} -31 A {radius} {radius} 0 1 1 {radius} -31 '
        f'C {radius} -18 2 -6 0 0 Z" fill="{color}" stroke="#fffdf8" stroke-width="2.4"/>'
        f'<text x="0" y="-26" text-anchor="middle" font-size="12" font-weight="700" fill="#fffdf8">{_esc(label)}</text>'
        "</g>"
    )


def _unit_svg(x: float, y: float, label: str, title: str) -> str:
    return (
        f'<g transform="translate({x:.1f} {y:.1f})">'
        f"<title>{_esc(title)}</title>"
        '<circle r="12.5" fill="#1f2c26" stroke="#fffdf8" stroke-width="2.4"/>'
        f'<text x="0" y="4" text-anchor="middle" font-size="11" font-weight="700" fill="#fffdf8">{_esc(label)}</text>'
        "</g>"
    )


def _is_hub(unit: dict[str, Any]) -> bool:
    return unit.get("kind") == "hub" and unit.get("hubType") in HUB_TYPE_LABELS


HUB_GLYPH_PATHS = {
    "airport": "M21 16v-2l-8-5V3.5A1.5 1.5 0 0 0 11.5 2 1.5 1.5 0 0 0 10 3.5V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5z",
    "railway": "M12 2C8.13 2 5 2.9 5 6v9.5C5 17.43 6.57 19 8.5 19L7 20.5V21h10v-.5L15.5 19c1.93 0 3.5-1.57 3.5-3.5V6c0-3.1-3.13-4-7-4zm0 2c3.26 0 5 1 5 2v3H7V6c0-1 1.74-2 5-2zM7 15v-4h10v4H7zm1.5 2.5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm7 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z",
}


def _hub_svg(x: float, y: float, hub_type: str, title: str) -> str:
    path = HUB_GLYPH_PATHS.get(hub_type, HUB_GLYPH_PATHS["railway"])
    return (
        f'<g transform="translate({x:.1f} {y:.1f})">'
        f"<title>{_esc(title)}</title>"
        f'<rect x="-16" y="-16" width="32" height="32" rx="10" fill="{HUB_COLOR}" stroke="#fffdf8" stroke-width="2.6"/>'
        f'<g transform="translate(-10 -10) scale(0.84)" fill="#fffdf8"><path d="{path}"/></g>'
        "</g>"
    )


def _build_static_map(group: dict[str, Any], searched_group: dict[str, Any] | None) -> tuple[str, dict[str, Any]]:
    city_key = str(group.get("city") or "")
    city_name = str(group.get("cityName") or CITIES.get(city_key, {}).get("name") or "")
    color = CITY_COLORS.get(city_key, "#b7462b")
    units = group.get("units") or []
    hotels = (group.get("results") or [])[:REPORT_TOP_N]
    searched = (searched_group or {}).get("results") or []
    points: list[tuple[float, float]] = []
    for item in [*units, *hotels, *searched]:
        try:
            points.append((float(item["lat"]), float(item["lng"])))
        except (KeyError, TypeError, ValueError):
            continue
    view = _fit_view(points)
    if view is None:
        return '<div class="map-empty">本城暂无可显示的点位</div>', {"note": "没有点位数据"}
    zoom, left, top = view
    tiles = _tile_coords(zoom, left, top)
    loaded, providers = _load_tiles(zoom, tiles)

    def to_point(item: dict[str, Any]) -> tuple[float, float] | None:
        try:
            lat, lng = float(item["lat"]), float(item["lng"])
        except (KeyError, TypeError, ValueError):
            return None
        x, y = _project_px(lat, lng, zoom)
        return x - left, y - top

    tile_images: list[str] = []
    for (tx, ty), (data, mime, _provider) in loaded.items():
        x = tx * 256 - left
        y = ty * 256 - top
        encoded = base64.b64encode(data).decode("ascii")
        tile_images.append(
            f'<image x="{x:.2f}" y="{y:.2f}" width="256" height="256" '
            f'href="data:{mime};base64,{encoded}" preserveAspectRatio="none"/>'
        )

    route_parts: list[str] = []
    route_mode = bool((group.get("stats") or {}).get("route_source") == "osrm")
    if route_mode:
        for route in group.get("topRoutes") or []:
            geometry = route.get("geometry") or []
            coords: list[tuple[float, float]] = []
            for pair in geometry:
                try:
                    coords.append(_project_px(float(pair[0]), float(pair[1]), zoom))
                except (TypeError, ValueError, IndexError):
                    continue
            if len(coords) < 2:
                continue
            path = "M" + " L".join(f"{x - left:.1f},{y - top:.1f}" for x, y in coords)
            route_parts.append(f'<path d="{path}" fill="none" stroke="#fffdf8" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" opacity="0.82"/>')
            route_parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" opacity="0.82"/>')

    hotel_markers: list[str] = []
    for index, hotel in enumerate(hotels):
        point = to_point(hotel)
        if point is None:
            continue
        rank = int(hotel.get("rank") or index + 1)
        hotel_markers.append(
            _pin_svg(
                point[0],
                point[1],
                color,
                str(rank),
                f"{city_name}推荐第 {rank} 名：{hotel.get('name') or ''}",
            )
        )
    searched_markers: list[str] = []
    for index, hotel in enumerate(searched):
        point = to_point(hotel)
        if point is None:
            continue
        rank = int(hotel.get("rank") or index + 1)
        searched_markers.append(
            _pin_svg(
                point[0],
                point[1],
                SEARCHED_COLOR,
                str(rank),
                f"指定搜索酒店第 {rank} 家：{hotel.get('name') or ''}",
                radius=16,
            )
        )
    unit_markers: list[str] = []
    for index, unit in enumerate(units):
        point = to_point(unit)
        if point is None:
            continue
        if _is_hub(unit):
            hub_type = str(unit.get("hubType") or "")
            unit_markers.append(
                _hub_svg(
                    point[0],
                    point[1],
                    hub_type,
                    f"交通枢纽 · {HUB_TYPE_LABELS.get(hub_type, '')}：{unit.get('name') or ''}{_weight_note(unit)}",
                )
            )
        else:
            unit_markers.append(
                _unit_svg(
                    point[0],
                    point[1],
                    str(index + 1),
                    f"参访单位 {index + 1}：{unit.get('name') or ''}{_weight_note(unit)}",
                )
            )

    fallback = ""
    if not loaded:
        fallback = (
            f'<rect x="0" y="0" width="{REPORT_MAP_WIDTH}" height="{REPORT_MAP_HEIGHT}" fill="#ece7dc"/>'
            f'<g fill="none" stroke="#d5cfc1" stroke-width="1">'
            + "".join(
                f'<line x1="0" y1="{y}" x2="{REPORT_MAP_WIDTH}" y2="{y}"/>'
                for y in range(45, REPORT_MAP_HEIGHT, 90)
            )
            + "".join(
                f'<line x1="{x}" y1="0" x2="{x}" y2="{REPORT_MAP_HEIGHT}"/>'
                for x in range(50, REPORT_MAP_WIDTH, 100)
            )
            + "</g>"
        )
    attribution_parts = []
    for provider in providers:
        if provider["attribution"] not in attribution_parts:
            attribution_parts.append(provider["attribution"])
    note = ""
    if not loaded:
        note = "底图瓦片暂不可用，已保留点位、路线与图例；联网后重新生成即可带底图。"
    elif len(loaded) < len(tiles):
        note = f"底图有 {len(tiles) - len(loaded)} 块瓦片未成功下载，已保留点位与路线。"
    hub_count = sum(1 for unit in units if _is_hub(unit))
    visit_count = len(units) - hub_count
    aria = (
        f"{city_name}静态地图：{visit_count} 家参访单位、{hub_count} 个交通枢纽、{len(hotels)} 家推荐酒店"
        + (f"、{len(searched)} 家指定搜索酒店" if searched else "")
        + "。"
    )
    svg = (
        f'<svg class="report-map" viewBox="0 0 {REPORT_MAP_WIDTH} {REPORT_MAP_HEIGHT}" '
        f'role="img" aria-label="{_esc(aria)}" xmlns="http://www.w3.org/2000/svg">'
        + fallback
        + "".join(tile_images)
        + "".join(route_parts)
        + "".join(hotel_markers)
        + "".join(searched_markers)
        + "".join(unit_markers)
        + "</svg>"
    )
    info = {
        "zoom": zoom,
        "tiles_total": len(tiles),
        "tiles_loaded": len(loaded),
        "providers": providers,
        "attribution": " · ".join(attribution_parts),
        "note": note,
    }
    return svg, info


def _legend_icon(kind: str, color: str = "#1f2c26") -> str:
    if kind == "unit":
        return (
            '<svg class="legend-symbol" viewBox="0 0 20 20" aria-hidden="true">'
            '<circle cx="10" cy="10" r="8" fill="#1f2c26" stroke="#fffdf8" stroke-width="1.6"/>'
            '<text x="10" y="13.4" text-anchor="middle" font-size="9" font-weight="700" fill="#fffdf8">1</text></svg>'
        )
    if kind in HUB_TYPE_LABELS:
        path = HUB_GLYPH_PATHS[kind]
        return (
            '<svg class="legend-symbol" viewBox="0 0 20 20" aria-hidden="true">'
            f'<rect x="1.5" y="1.5" width="17" height="17" rx="5" fill="{HUB_COLOR}" stroke="#fffdf8" stroke-width="1.3"/>'
            f'<g transform="translate(4 4) scale(0.5)" fill="#fffdf8"><path d="{path}"/></g></svg>'
        )
    if kind == "route":
        return (
            '<svg class="legend-symbol legend-symbol-wide" viewBox="0 0 30 20" aria-hidden="true">'
            f'<line x1="2" y1="10" x2="28" y2="10" stroke="{color}" stroke-width="3.2" stroke-linecap="round"/></svg>'
        )
    label = "搜" if kind == "searched" else "1"
    return (
        '<svg class="legend-symbol" viewBox="0 0 20 24" aria-hidden="true">'
        f'<path d="M10 23 C 9 20 2 14 2 9 A 8 8 0 1 1 18 9 C 18 14 11 20 10 23 Z" fill="{color}" stroke="#fffdf8" stroke-width="1.4"/>'
        f'<text x="10" y="12.4" text-anchor="middle" font-size="8" font-weight="700" fill="#fffdf8">{label}</text></svg>'
    )


def _distance_chips(hotel: dict[str, Any], units: list[dict[str, Any]]) -> str:
    distances = hotel.get("distances_km") or []
    chips: list[str] = []
    for index, unit in enumerate(units):
        distance = distances[index] if index < len(distances) else None
        chips.append(
            f'<span class="distance-item"><em>{_esc(unit.get("name") or f"单位 {index + 1}")}</em>'
            f'{_weight_badge(unit)}'
            f"<b>{_fmt_km(distance)} km</b></span>"
        )
    return '<div class="distance-list">' + "".join(chips) + "</div>" if chips else "—"


def _city_color(city_key: str) -> str:
    return CITY_COLORS.get(city_key, "#b7462b")


def _render_unit_overview(groups: list[dict[str, Any]]) -> str:
    cards: list[str] = []
    for group in groups:
        units = group.get("units") or []
        hub_count = sum(1 for unit in units if _is_hub(unit))
        visit_count = len(units) - hub_count
        rows = "".join(
            f'<li><span class="unit-number{" is-hub" if _is_hub(unit) else ""}">'
            f'{("机" if unit.get("hubType") == "airport" else "火") if _is_hub(unit) else index + 1}</span>'
            f'<div><strong>{_esc(unit.get("name"))}{_weight_badge(unit)}{" · 交通枢纽" if _is_hub(unit) else ""}</strong>'
            f'<small>{_esc(unit.get("address"))}</small></div></li>'
            for index, unit in enumerate(units)
        )
        count_text = f"{visit_count} 家"
        if hub_count:
            count_text += f" · {hub_count} 个枢纽"
        cards.append(
            f'<article class="unit-group city-{_esc(group.get("city"))}">'
            f'<h3><i class="city-pin" style="background:{_city_color(str(group.get("city")))}"></i>'
            f'{_esc(group.get("cityName"))}<span>{count_text}</span></h3>'
            f"<ol>{rows}</ol></article>"
        )
    return "".join(cards)


def _render_top10(
    groups: list[dict[str, Any]],
    prefs: dict[str, Any],
    prices: dict[str, Any] | None = None,
) -> str:
    cards: list[str] = []
    for group in groups:
        city_key = str(group.get("city") or "")
        city_name = str(group.get("cityName") or CITIES.get(city_key, {}).get("name") or "")
        hotels = (group.get("results") or [])[:REPORT_TOP_N]
        items: list[str] = []
        for index, hotel in enumerate(hotels):
            rank = int(hotel.get("rank") or index + 1)
            duration = hotel.get("duration_min_total")
            duration_text = _fmt_duration(duration) if duration is not None else "—"
            price_note = _price_note_html(_price_for(prices, city_key, hotel.get("name")))
            items.append(
                "<li>"
                f'<span class="rank-dot" style="--city:{_city_color(city_key)}">{rank:02d}</span>'
                '<div class="top10-hotel">'
                f'<strong>{_esc(hotel.get("name"))}{"<em>首选</em>" if index == 0 else ""}</strong>'
                f'<small>{_esc(_rating_text(hotel))} · 最远 {_fmt_km(hotel.get("max_km"))} km · 预计在途 {_esc(duration_text)}</small>'
                f"{price_note}"
                "</div>"
                f'<span class="top10-km"><b>{_fmt_km(hotel.get("total_km"))}</b><small>km 加权合计</small></span>'
                "</li>"
            )
        if not items:
            items.append('<li class="top10-empty">当前没有酒店通过口碑门槛。</li>')
        cards.append(
            f'<section class="top10-city city-{_esc(city_key)}" style="--city:{_city_color(city_key)}">'
            f'<h3><i class="city-pin" style="background:{_city_color(city_key)}"></i>{_esc(city_name)}'
            f'<span>推荐 Top {REPORT_TOP_N}</span></h3>'
            f'<ol class="top10-list">{"".join(items)}</ol>'
            "</section>"
        )
    if not cards:
        return '<p class="empty-note">当前没有推荐酒店。</p>'
    return (
        f'<div class="top10-grid">{"".join(cards)}</div>'
        f'<p class="footnote">当前城市独立排名：给出推荐前 {REPORT_TOP_N} 名，按酒店到本城各参访单位及交通枢纽的加权单程距离合计'
        "（单程距离 × 节点权重）升序；默认权重 1.0，权重 0 表示该点位不计入合计；"
        "同路程时携程评分高者优先；各酒店的同城排名与地图页中的编号一一对应。"
        f'当前口碑门槛：最低 {float(prefs.get("minRating", 4.5)):.1f} 分、最少 {int(prefs.get("minReviews", 30))} 条点评。</p>'
    )


def _render_city_table(
    group: dict[str, Any],
    prefs: dict[str, Any],
    prices: dict[str, Any] | None = None,
) -> str:
    hotels = (group.get("results") or [])[:REPORT_TOP_N]
    if not hotels:
        return '<p class="empty-note">当前没有酒店通过口碑门槛。</p>'
    units = group.get("units") or []
    city_key = str(group.get("city") or "")
    body: list[str] = []
    for index, hotel in enumerate(hotels):
        href, label = _hotel_link(hotel, str(group.get("cityName") or ""))
        gap = _preference_gap(hotel, prefs)
        link = f'<a class="table-link" href="{_esc(href)}" target="_blank" rel="noopener noreferrer">{_esc(label)} ↗</a>' if href else ""
        gap_note = f'<small class="gap-note">{_esc(gap)}</small>' if gap else ""
        price_note = _price_note_html(_price_for(prices, city_key, hotel.get("name")))
        duration = hotel.get("duration_min_total")
        body.append(
            "<tr>"
            f'<td class="rank-cell"><span class="rank-dot" style="--city:{_city_color(city_key)}">{int(hotel.get("rank") or index + 1):02d}</span></td>'
            f'<td><strong>{_esc(hotel.get("name"))}</strong><small class="sub">{_esc(hotel.get("address"))}</small>{price_note}{gap_note}{link}</td>'
            f'<td>{_esc(_rating_text(hotel))}</td>'
            f'<td class="num"><strong>{_fmt_km(hotel.get("total_km"))} km</strong><small class="sub">最远 {_fmt_km(hotel.get("max_km"))} km</small></td>'
            f'<td>{_distance_chips(hotel, units)}</td>'
            f'<td class="num">{_esc(_fmt_duration(duration)) if duration is not None else "—"}</td>'
            "</tr>"
        )
    return (
        '<table class="hotel-table">'
        "<thead><tr>"
        '<th class="rank-cell">排名</th><th>酒店与地址</th><th>口碑</th>'
        '<th class="num">加权单程合计</th><th>到各参访单位 / 枢纽</th><th class="num">预计在途</th>'
        "</tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _render_searched_city_table(
    group: dict[str, Any],
    prefs: dict[str, Any],
    prices: dict[str, Any] | None = None,
) -> str:
    hotels = group.get("results") or []
    units = group.get("units") or []
    city_key = str(group.get("city") or "")
    if not hotels:
        return ""
    body: list[str] = []
    for index, hotel in enumerate(hotels):
        href, label = _hotel_link(hotel, str(group.get("cityName") or ""))
        gap = _preference_gap(hotel, prefs)
        source = str(hotel.get("dataSourceLabel") or ("百度地图检索" if hotel.get("dataSource") == "baidu" else "携程候选池"))
        gap_note = f'<small class="gap-note">{_esc(gap)}</small>' if gap else ""
        price_note = _price_note_html(_price_for(prices, city_key, hotel.get("name")))
        link = f'<a class="table-link" href="{_esc(href)}" target="_blank" rel="noopener noreferrer">{_esc(label)} ↗</a>' if href else ""
        duration = hotel.get("duration_min_total")
        body.append(
            "<tr>"
            f'<td class="rank-cell"><span class="rank-dot is-searched">{int(hotel.get("rank") or index + 1):02d}</span></td>'
            f'<td><strong>{_esc(hotel.get("name"))}</strong><small class="sub">{_esc(hotel.get("address"))}</small>'
            f'<small class="sub">{_esc(source)}{(" · " + _esc(hotel.get("matchLabel"))) if hotel.get("matchLabel") else ""}</small>'
            f"{price_note}{gap_note}{link}</td>"
            f'<td>{_esc(_rating_text(hotel))}</td>'
            f'<td class="num"><strong>{_fmt_km(hotel.get("total_km"))} km</strong><small class="sub">最远 {_fmt_km(hotel.get("max_km"))} km</small></td>'
            f'<td>{_distance_chips(hotel, units)}</td>'
            f'<td class="num">{_esc(_fmt_duration(duration)) if duration is not None else "—"}</td>'
            "</tr>"
        )
    return (
        '<section class="searched-section">'
        '<div class="section-title-row"><div><span class="page-kicker">蓝色图层 · 指定酒店</span>'
        f'<h3>{_esc(group.get("cityName"))}指定搜索酒店</h3></div>'
        '<span class="blue-legend"><i></i>蓝色标记 · 不套用口碑门槛</span></div>'
        '<table class="hotel-table searched-table">'
        "<thead><tr>"
        '<th class="rank-cell">序号</th><th>酒店与来源</th><th>评分</th>'
        '<th class="num">加权单程合计</th><th>到各参访单位 / 枢纽</th><th class="num">预计在途</th>'
        "</tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
        "</section>"
    )


def _render_legend(
    city_key: str,
    has_searched: bool,
    hubs: list[dict[str, Any]] | None = None,
) -> str:
    items = [
        f'<span class="legend-item">{_legend_icon("unit")}参访单位<em>数字为名单序号</em></span>',
    ]
    hub_types = {str(unit.get("hubType") or "") for unit in (hubs or []) if _is_hub(unit)}
    if "airport" in hub_types:
        items.append(
            f'<span class="legend-item">{_legend_icon("airport")}机场交通枢纽<em>金色飞机 · 按权重计入合计</em></span>'
        )
    if "railway" in hub_types:
        items.append(
            f'<span class="legend-item">{_legend_icon("railway")}火车站交通枢纽<em>金色火车 · 按权重计入合计</em></span>'
        )
    items.append(
        f'<span class="legend-item">{_legend_icon("hotel", _city_color(city_key))}推荐酒店 Top {REPORT_TOP_N}<em>数字为同城排名</em></span>'
    )
    if has_searched:
        items.append(f'<span class="legend-item">{_legend_icon("searched", SEARCHED_COLOR)}指定搜索酒店<em>蓝色 · 数字为搜索排序</em></span>')
    items.append(f'<span class="legend-item">{_legend_icon("route", _city_color(city_key))}首选酒店驾车路线<em>OSRM 路线几何</em></span>')
    return f'<div class="map-legend">{"".join(items)}</div>'


def _read_leaflet_asset(name: str) -> str:
    try:
        return (LEAFLET_DIR / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _map_hotel_payload(hotel: dict[str, Any], index: int, city_name: str, kind: str) -> dict[str, Any] | None:
    lat = _safe_float(hotel.get("lat"))
    lng = _safe_float(hotel.get("lng"))
    if lat is None or lng is None:
        return None
    rank = _safe_int(hotel.get("rank")) or index + 1
    link, link_label = _hotel_link(hotel, city_name)
    distances: list[float | None] = []
    for value in hotel.get("distances_km") or []:
        distances.append(_safe_float(value))
    score = _safe_float(hotel.get("score"))
    source_label = str(hotel.get("dataSourceLabel") or "")
    if not source_label:
        source_label = "百度地图检索" if hotel.get("dataSource") == "baidu" else ("携程候选池" if kind == "searched" else "推荐酒店")
    return {
        "kind": kind,
        "rank": rank,
        "name": str(hotel.get("name") or ""),
        "address": str(hotel.get("address") or ""),
        "lat": round(lat, 6),
        "lng": round(lng, 6),
        "score": score,
        "reviewCount": _safe_int(hotel.get("review_count")),
        "ratingMissing": bool(hotel.get("ratingMissing") or score is None),
        "sourceLabel": source_label,
        "matchLabel": str(hotel.get("matchLabel") or ""),
        "dataSource": str(hotel.get("dataSource") or "ctrip"),
        "totalKm": _safe_float(hotel.get("total_km")),
        "maxKm": _safe_float(hotel.get("max_km")),
        "avgKm": _safe_float(hotel.get("avg_km")),
        "durationMin": _safe_float(hotel.get("duration_min_total")),
        "distances": distances,
        "link": link,
        "linkLabel": link_label,
    }


def _report_map_payload(group: dict[str, Any], searched_group: dict[str, Any] | None) -> dict[str, Any]:
    """组装报告中交互地图所需的 JSON 数据（点位、图钉、弹窗与路线）。"""
    city_key = str(group.get("city") or "")
    city_name = str(group.get("cityName") or CITIES.get(city_key, {}).get("name") or "")
    raw_units = group.get("units") or []
    raw_hotels = (group.get("results") or [])[:REPORT_TOP_N]
    raw_searched = (searched_group or {}).get("results") or []

    units: list[dict[str, Any]] = []
    for index, unit in enumerate(raw_units):
        lat = _safe_float(unit.get("lat"))
        lng = _safe_float(unit.get("lng"))
        if lat is None or lng is None:
            continue
        units.append(
            {
                "index": index,
                "name": str(unit.get("name") or ""),
                "address": str(unit.get("address") or ""),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "kind": "hub" if _is_hub(unit) else "unit",
                "hubType": str(unit.get("hubType") or ""),
                "weight": _unit_weight(unit),
            }
        )

    hotels = [
        payload
        for index, hotel in enumerate(raw_hotels)
        if (payload := _map_hotel_payload(hotel, index, city_name, "hotel")) is not None
    ]
    searched = [
        payload
        for index, hotel in enumerate(raw_searched)
        if (payload := _map_hotel_payload(hotel, index, city_name, "searched")) is not None
    ]

    routes: list[dict[str, Any]] = []
    route_source = (group.get("stats") or {}).get("route_source")
    if route_source == "osrm" and raw_hotels:
        top = raw_hotels[0]
        top_lat = _safe_float(top.get("lat"))
        top_lng = _safe_float(top.get("lng"))
        if top_lat is not None and top_lng is not None:
            by_index: dict[int, dict[str, Any]] = {}
            for route in group.get("topRoutes") or []:
                unit_index = _safe_int(route.get("unitIndex"))
                if unit_index is not None:
                    by_index[unit_index] = route
            for index, unit in enumerate(raw_units):
                lat = _safe_float(unit.get("lat"))
                lng = _safe_float(unit.get("lng"))
                if lat is None or lng is None:
                    continue
                route = by_index.get(index)
                geometry = route.get("geometry") if isinstance(route, dict) else None
                coords: list[list[float]] = []
                if isinstance(geometry, list) and len(geometry) >= 2:
                    for pair in geometry:
                        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                            continue
                        route_lat = _safe_float(pair[0])
                        route_lng = _safe_float(pair[1])
                        if route_lat is not None and route_lng is not None:
                            coords.append([round(route_lat, 6), round(route_lng, 6)])
                dashed = len(coords) < 2
                if dashed:
                    coords = [[round(top_lat, 6), round(top_lng, 6)], [round(lat, 6), round(lng, 6)]]
                distances = top.get("distances_km") or []
                durations = top.get("durations_min") or []
                distance = _safe_float(distances[index]) if index < len(distances) else None
                duration = _safe_float(durations[index]) if index < len(durations) else None
                if distance is None and isinstance(route, dict):
                    distance = _safe_float(route.get("distanceKm"))
                if duration is None and isinstance(route, dict):
                    duration = _safe_float(route.get("durationMin"))
                routes.append(
                    {
                        "coords": coords,
                        "distanceKm": distance,
                        "durationMin": duration,
                        "unitIndex": index,
                        "unitName": str(unit.get("name") or ""),
                        "dashed": dashed,
                    }
                )

    return {
        "id": f"report-map-{city_key}",
        "city": city_key,
        "cityName": city_name,
        "color": _city_color(city_key),
        "center": dict(CITIES.get(city_key, {}).get("center") or {"lat": 30.6574, "lng": 104.0659}),
        "units": units,
        "hotels": hotels,
        "searched": searched,
        "routes": routes,
        "routeSource": route_source,
    }


def _render_city_page(
    group: dict[str, Any],
    searched_group: dict[str, Any] | None,
    prefs: dict[str, Any],
    page_index: int,
    *,
    live_maps: bool = True,
    prices: dict[str, Any] | None = None,
) -> str:
    city_key = str(group.get("city") or "")
    city_name = str(group.get("cityName") or CITIES.get(city_key, {}).get("name") or "")
    min_rating = float(prefs.get("minRating", 4.5))
    min_reviews = int(prefs.get("minReviews", 30))
    stats = group.get("stats") or {}
    route_note = "路网不可用，本城距离为直线估算。" if stats.get("route_source") != "osrm" else ""
    source = group.get("hotelSource") or {}
    units = group.get("units") or []
    hub_units = [unit for unit in units if _is_hub(unit)]
    visit_count = len(units) - len(hub_units)
    custom_weight_count = sum(1 for unit in units if abs(_unit_weight(unit) - 1.0) > 1e-9)
    hotels = (group.get("results") or [])[:REPORT_TOP_N]
    searched = (searched_group or {}).get("results") or []
    svg, map_info = _build_static_map(group, searched_group)

    color = _city_color(city_key)
    route_text = "OSRM 实际驾车路网" if stats.get("route_source") == "osrm" else "直线距离估算（路网不可用）"
    source_label = source.get("label") or "—"
    candidates = _fmt_number(stats.get("candidate_count"))
    eligible = _fmt_number(stats.get("eligible_count"))
    shown = len(hotels)
    meta_bits = [
        f"{visit_count} 家参访单位",
        *([f"{len(hub_units)} 个交通枢纽"] if hub_units else []),
        *([f"自定义权重 {custom_weight_count} 项"] if custom_weight_count else []),
        f"候选 {candidates} 家",
        f"口碑达标 {eligible} 家",
        f"展示前 {shown} 名",
        route_text,
    ]
    provider_names = " / ".join(provider["name"] for provider in map_info.get("providers") or [])
    attribution = map_info.get("attribution") or ""
    tiles_loaded = bool(map_info.get("tiles_loaded"))
    if live_maps:
        print_note = (
            "打印 / PDF 版本使用生成时内嵌的静态底图瓦片。"
            if tiles_loaded
            else "打印 / PDF 版本的底图瓦片在生成时不可用，仍保留点位、路线与图例。"
        )
        map_caption = (
            "动态地图：滚轮 / 双指缩放、拖拽平移，点击图钉查看详情；底图需联网，"
            f"优先 OpenStreetMap，失败时自动切换 Esri Light Gray。{print_note}"
        )
        aria = (
            f"{city_name}：可缩放动态地图，显示 {visit_count} 家参访单位"
            + (f"、{len(hub_units)} 个交通枢纽" if hub_units else "")
            + "、"
            f"{len(hotels)} 家推荐酒店" + (f"、{len(searched)} 家指定搜索酒店" if searched else "")
        )
        map_block = f"""
        <div class="report-map-shell">
          <div class="report-leaflet" id="report-map-{_esc(city_key)}" data-report-map="{_esc(city_key)}" role="application" aria-label="{_esc(aria)}">
            <div class="report-map-loading">正在加载动态地图…</div>
          </div>
          <div class="report-print-map">
            {svg}
            <span class="map-stamp">打印版静态地图 · 图例与编号见下方</span>
          </div>
          <div class="report-map-tools">
            <span class="report-map-hint">滚轮 / 双指缩放 · 拖拽平移 · 点击图钉查看详情</span>
            <button class="report-map-reset" type="button" data-map-reset="{_esc(city_key)}">复位视野</button>
          </div>
          <div class="report-map-warning" data-map-warning="{_esc(city_key)}" hidden>底图加载失败（需要联网）；点位、路线和图例仍可查看。</div>
        </div>
        """.strip()
    else:
        if provider_names and attribution:
            map_caption = f"底图：{_esc(provider_names)}（瓦片已嵌入本文件） · {_esc(attribution)}"
        else:
            map_caption = "底图瓦片不可用 · 已保留点位、路线与图例"
        if map_info.get("note"):
            map_caption = f"{map_info['note']} · {map_caption}" if provider_names else _esc(map_info["note"])
        map_block = f"""
        <div class="map-stage">
          {svg}
          <span class="map-stamp">静态地图 · 图例与编号见下方</span>
        </div>
        """.strip()

    unit_index_parts: list[str] = []
    for index, unit in enumerate(units):
        if _is_hub(unit):
            hub_label = "机" if unit.get("hubType") == "airport" else "火"
            unit_index_parts.append(
                f'<span class="index-item is-hub"><b class="is-hub">{hub_label}</b>{_esc(unit.get("name"))}{_weight_badge(unit)}</span>'
            )
        else:
            unit_index_parts.append(
                f'<span class="index-item"><b>{index + 1}</b>{_esc(unit.get("name"))}{_weight_badge(unit)}</span>'
            )
    unit_index = "".join(unit_index_parts)
    hotel_index = "".join(
        f'<span class="index-item"><b style="background:{color}">{int(hotel.get("rank") or index + 1)}</b>{_esc(hotel.get("name"))}</span>'
        for index, hotel in enumerate(hotels)
    )
    searched_index = ""
    if searched:
        searched_index = (
            '<div class="map-index is-searched"><span class="index-label">指定搜索酒店</span>'
            + "".join(
                f'<span class="index-item"><b style="background:{SEARCHED_COLOR}">{int(hotel.get("rank") or index + 1)}</b>{_esc(hotel.get("name"))}</span>'
                for index, hotel in enumerate(searched)
            )
            + "</div>"
        )

    searched_section = _render_searched_city_table(searched_group, prefs, prices) if searched_group else ""
    searched_note = ""
    if searched_group:
        searched_query = str(searched_group.get("query") or "")
        searched_total = len(searched)
        if searched_total:
            searched_note = f'<p class="searched-query-note">指定查询：“{_esc(searched_query)}” · 蓝色标记 {searched_total} 家 · 图中蓝色数字与下表序号对应。</p>'
        else:
            searched_note = f'<p class="searched-query-note">指定查询“{_esc(searched_query)}”在该城没有匹配酒店。</p>'

    error_block = ""
    if group.get("error"):
        error_block = f'<p class="empty-note is-error">本轮该城酒店数据不可用：{_esc(group.get("error"))}</p>'

    return f"""
    <section class="page city-report city-{_esc(city_key)}">
      <header class="page-head city-page-head">
        <div>
          <span class="page-kicker">0{page_index} · 城市地图与名单</span>
          <h2><i class="city-dot" style="background:{color}"></i>{_esc(city_name)} · 参访与交通地图</h2>
        </div>
        <div class="city-meta">{''.join(f'<span>{_esc(bit)}</span>' for bit in meta_bits)}</div>
      </header>
      <figure class="map-figure">
        {map_block}
        <figcaption>
          {_render_legend(city_key, bool(searched), units)}
          <p class="map-caption">{map_caption}</p>
        </figcaption>
      </figure>
      <div class="map-index">
        <span class="index-label">参访单位 / 交通枢纽</span>{unit_index}
      </div>
      <div class="map-index">
        <span class="index-label">推荐酒店</span>{hotel_index}
      </div>
      {searched_index}
      {searched_note}
      <div class="section-title-row">
        <div>
          <span class="page-kicker">酒店推荐 Top {REPORT_TOP_N}</span>
          <h3>{_esc(city_name)}酒店推荐</h3>
        </div>
        <span class="source-note">酒店列表：{_esc(source_label)} · {_esc(route_text)}</span>
      </div>
      {error_block}
      {_render_city_table(group, prefs, prices)}
      {searched_section}
      <p class="footnote">排序口径：酒店到本城各参访单位及交通枢纽的加权单程驾车距离合计（各点位单程距离 × 各自节点权重）由近到远，
      同路程时携程评分高者优先。节点权重默认 1.0，可在界面“节点权重”面板调整；权重 0 表示该点位不计入距离合计，但仍保留点位。
      交通枢纽按权重参与合计，可在页面删除或修改。
      预计在途为各段实际驾车耗时之和，不乘权重，不含单位停留、实时拥堵与停车；口碑门槛为最低 {min_rating:.1f} 分、最少 {min_reviews} 条点评。{route_note}</p>
    </section>
    """.strip()


def render_report(
    search_result: dict[str, Any],
    custom_result: dict[str, Any] | None = None,
    *,
    custom_error: str | None = None,
    prices: dict[str, Any] | None = None,
) -> str:
    """把一次推荐搜索（及可选的指定酒店搜索）渲染为自包含 HTML 报告。"""
    leaflet_css = _read_leaflet_asset("leaflet.css")
    leaflet_js = _read_leaflet_asset("leaflet.js")
    live_maps = bool(leaflet_css and leaflet_js)
    groups = search_result.get("groups") or []
    prefs = search_result.get("prefs") or {}
    generated_at = search_result.get("generatedAt")
    all_units = [unit for group in groups for unit in (group.get("units") or [])]
    hub_count = sum(1 for unit in all_units if _is_hub(unit))
    unit_count = len(all_units) - hub_count
    custom_weight_count = sum(1 for unit in all_units if abs(_unit_weight(unit) - 1.0) > 1e-9)
    weight_summary = f"已调整 {custom_weight_count} 项" if custom_weight_count else "默认 1.0"
    hub_meta_html = f"<span>{hub_count} 个交通枢纽</span>" if hub_count else ""
    journey_meta = f"{unit_count} 家单位" + (f" + {hub_count} 个枢纽" if hub_count else "") + f" · {len(groups)} 座城市"
    successful = [group for group in groups if group.get("stats")]
    candidate_count = sum(int((group.get("stats") or {}).get("candidate_count") or 0) for group in successful)
    eligible_count = sum(int((group.get("stats") or {}).get("eligible_count") or 0) for group in successful)

    searched_groups: dict[str, dict[str, Any]] = {}
    if custom_result:
        for group in custom_result.get("groups") or []:
            if group.get("results"):
                searched_groups[str(group.get("city") or "")] = group
    searched_total = sum(len(group.get("results") or []) for group in searched_groups.values())

    overview_html = f"""
    <section class="page overview-page">
      <header class="page-head">
        <div>
          <span class="page-kicker">01 · 行程概况</span>
          <h2>参访单位与口碑门槛</h2>
        </div>
        <div class="city-meta"><span>{unit_count} 家参访单位</span>{hub_meta_html}<span>{len(groups)} 座城市</span><span>候选 {_fmt_number(candidate_count)} 家</span><span>口碑达标 {_fmt_number(eligible_count)} 家</span></div>
      </header>
      <div class="overview-grid">
        <div class="unit-groups">{_render_unit_overview(groups)}</div>
        <aside class="threshold-card">
          <span class="page-kicker">当前筛选口径</span>
          <div class="threshold-row"><span>最低评分</span><strong>{float(prefs.get("minRating", 4.5)):.1f}<small> 分</small></strong></div>
          <div class="threshold-row"><span>最少点评数</span><strong>{_fmt_number(prefs.get("minReviews", 30))}<small> 条</small></strong></div>
          <div class="threshold-row"><span>报告推荐名单</span><strong>当前城市 Top {REPORT_TOP_N}</strong></div>
          <div class="threshold-row"><span>节点权重</span><strong>{weight_summary}</strong></div>
          <p>只比较达到口碑门槛的酒店；排序分数为酒店到本城各参访单位及交通枢纽的“单程距离 × 节点权重”之和，由近到远排序。默认权重 1.0；权重 0 表示该点位不计入距离合计，但仍保留点位；预计在途时间不乘权重。</p>
        </aside>
      </div>
    </section>
    """.strip()

    top10_html = f"""
    <section class="page top10-page">
      <header class="page-head">
        <div>
          <span class="page-kicker">02 · 酒店推荐</span>
          <h2>酒店推荐 Top {REPORT_TOP_N}</h2>
        </div>
        <span class="source-note">当前城市独立排名 · 前 {REPORT_TOP_N} 名</span>
      </header>
      {_render_top10(groups, prefs, prices)}
    </section>
    """.strip()

    custom_notice = ""
    if custom_result:
        query = str(custom_result.get("query") or "")
        if searched_total:
            custom_notice = (
                f'<div class="notice is-blue"><b>指定酒店查询</b>：{_esc(query)}。'
                f'共找到 {searched_total} 家匹配酒店，已在对应城市地图页用<b class="blue-text">蓝色标记</b>显示；'
                "指定酒店搜索不套用口碑门槛，只用于查看到各参访单位及交通枢纽的加权距离，不代表推荐。</div>"
            )
        else:
            custom_notice = (
                f'<div class="notice is-warn"><b>指定酒店查询</b>：{_esc(query)}。'
                "当前没有找到匹配酒店，报告中没有生成蓝色标记。</div>"
            )
    elif custom_error:
        custom_notice = f'<div class="notice is-warn"><b>指定酒店查询未能重新生成</b>：{_esc(custom_error)}。报告仍包含推荐酒店与地图。</div>'

    map_payloads: list[dict[str, Any]] = []
    city_pages: list[str] = []
    for index, group in enumerate(groups, start=3):
        searched_group = searched_groups.get(str(group.get("city") or ""))
        if live_maps:
            map_payloads.append(_report_map_payload(group, searched_group))
        city_pages.append(
            _render_city_page(
                group,
                searched_group,
                prefs,
                index,
                live_maps=live_maps,
                prices=prices,
            )
        )

    price_footer = ""
    if prices:
        price_footer = (
            f" 房价口径：{_esc(prices.get('checkIn'))} 入住、{_esc(prices.get('checkOut'))} 离店，"
            f"1 间 2 人 1 晚公开最低参考价（{_esc(prices.get('source') or '百度地图公开参考价')}）；"
            f"{_esc(prices.get('basis') or '以预订页为准')}"
        )
    footer_html = f"""
    <footer class="report-footer">
      <p><strong>数据与口径：</strong>酒店名称、评分、点评数、地址与坐标来自携程公开列表；指定酒店候选池来自携程候选列表，池外酒店补充自百度地图公开检索页；默认交通枢纽坐标同样来自百度地图公开检索，仅作为可删除、可修改的初始距离参考；驾车距离与路线来自 OSRM 公共服务。节点权重默认 1.0，排序分数为各点位单程距离 × 权重之和；0 表示该点位不计入距离合计，预计在途时间不乘权重。段内预计在途不含停留、实时拥堵、停车与接送；实时房态、逐房型实时价格、早餐、发票和取消政策不在本报告范围内。{price_footer}</p>
      <p><strong>使用边界：</strong>本报告由本地工具“栖点”生成，仅作参访行程住宿决策辅助，不代办预订，也不构成预订依据。出行前请以酒店官方、导航和现场信息为准。评分与点评数会随时间变化；路网不可用时距离会明确标为直线估算。</p>
      <p class="footer-meta">QIDIAN · 栖点 · 行程酒店报告 · 生成于 {_esc(_format_time(generated_at))} · 报告为自包含 HTML：屏幕地图可缩放（底图需联网），打印版使用内嵌静态地图</p>
    </footer>
    """.strip()

    cover = f"""
    <header class="report-cover">
      <div class="cover-top">
        <div class="brand"><span class="brand-mark">栖</span><span class="brand-name">栖点<small>QIDIAN · STAY NEAR</small></span></div>
        <button class="print-button" type="button" onclick="window.print()">打印 / 另存为 PDF</button>
      </div>
      <p class="eyebrow">TRIP HOTEL REPORT</p>
      <h1>把酒店，选在<br><em>行程的重心。</em></h1>
      <p class="cover-lead">参访单位、交通枢纽、节点权重、指定酒店与推荐名单的完整行程酒店报告。地图页为可缩放的动态地图，包含参访单位、金色飞机 / 火车交通枢纽、推荐酒店、指定搜索酒店、首选酒店驾车路线和图例；打印或另存为 PDF 时自动使用内嵌的静态地图。</p>
      <div class="cover-meta">
        <div><span>生成时间</span><b>{_esc(_format_time(generated_at))}</b></div>
        <div><span>行程</span><b>{journey_meta}</b></div>
        <div><span>口碑门槛</span><b>{float(prefs.get("minRating", 4.5)):.1f} 分 · {int(prefs.get("minReviews", 30))} 条点评</b></div>
        <div><span>节点权重</span><b>{weight_summary}</b></div>
        <div><span>推荐名单</span><b>当前城市 Top {REPORT_TOP_N}</b></div>
        <div><span>地图</span><b>{len(groups)} 页可缩放地图{(" · 蓝色指定酒店" if custom_result else "")}</b></div>
      </div>
    </header>
    """.strip()

    css = REPORT_CSS
    map_json = ""
    map_scripts: list[str] = []
    if live_maps:
        map_json = json.dumps({"maps": map_payloads}, ensure_ascii=False, separators=(",", ":"))
        map_json = map_json.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        map_scripts = [
            f'<script type="application/json" id="report-map-data">{map_json}</script>',
            f"<script>{leaflet_js}</script>",
            f"<script>{REPORT_MAP_JS}</script>",
        ]
    body_tag = '<body class="has-live-maps">' if live_maps else "<body>"
    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>栖点 · 行程酒店报告</title>",
        f"<style>{leaflet_css if live_maps else ''}{css}</style>",
        "</head>",
        body_tag,
        cover,
        "<main>",
        overview_html,
        top10_html,
        custom_notice,
        *city_pages,
        footer_html,
        "</main>",
        *map_scripts,
        "</body>",
        "</html>",
    ]
    return "\n".join(parts)


REPORT_CSS = r"""
:root{
  --ink:#1f2c26;--ink-soft:#34443b;--paper:#f3efe6;--card:#fffdf8;--card-soft:#f8f4eb;
  --line:rgba(31,44,38,.12);--line-strong:rgba(31,44,38,.2);--muted:#666d63;--muted-dark:#5f675e;
  --accent:#d75b3d;--accent-deep:#b7462b;--teal:#2f6660;--blue:#2563eb;
  --serif:"Noto Serif SC","Source Han Serif SC","Songti SC",STSong,SimSun,Georgia,serif;
  --sans:"Microsoft YaHei","PingFang SC","Noto Sans SC","Hiragino Sans GB",system-ui,sans-serif;
  --numbers:Georgia,"Times New Roman",serif;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--ink);background:var(--paper);font-family:var(--sans);font-size:14px;line-height:1.7;-webkit-font-smoothing:antialiased}
a{color:var(--accent-deep);text-decoration:none}
button{font:inherit;cursor:pointer}
main{width:min(1140px,calc(100% - 32px));margin:0 auto;padding:18px 0 34px}
h1,h2,h3{font-family:var(--serif);letter-spacing:-.03em;line-height:1.25;margin:0}
p{margin:0}

.report-cover{width:min(1140px,calc(100% - 32px));margin:22px auto 0;padding:28px 34px 30px;color:#f6f1e6;background:radial-gradient(circle at 85% 10%,rgba(215,91,61,.38),transparent 26rem),#1c2a23;border-radius:24px;position:relative;overflow:hidden}
.cover-top{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:34px}
.brand{display:flex;align-items:center;gap:11px}
.brand-mark{display:inline-flex;align-items:center;justify-content:center;width:40px;height:40px;color:#1c2a23;font-family:var(--serif);font-size:22px;font-weight:800;background:#f2e7cf;border-radius:12px}
.brand-name{font-family:var(--serif);font-size:22px;font-weight:800;line-height:1.05;letter-spacing:.03em}
.brand-name small{display:block;margin-top:4px;color:rgba(246,241,230,.55);font-family:var(--sans);font-size:8px;letter-spacing:.16em}
.print-button{padding:9px 14px;color:#1c2a23;font-size:12px;font-weight:700;background:#f4ead7;border:0;border-radius:10px}
.print-button:hover{background:#fff8ea}
.eyebrow{color:#e6b36e;font-size:11px;font-weight:700;letter-spacing:.16em}
.report-cover h1{margin:12px 0 14px;font-size:clamp(42px,6vw,70px);font-weight:800;line-height:1.08}
.report-cover h1 em{color:#f19a78;font-style:normal}
.cover-lead{max-width:640px;color:rgba(246,241,230,.72);font-size:13px;line-height:1.9}
.cover-meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:28px;padding-top:18px;border-top:1px solid rgba(246,241,230,.16)}
.cover-meta span{display:block;color:rgba(246,241,230,.5);font-size:10px}
.cover-meta b{display:block;margin-top:2px;color:#f6f1e6;font-size:13px;font-weight:600}

.page{width:100%;margin:18px auto 0;padding:28px 34px 30px;background:var(--card);border:1px solid var(--line);border-radius:22px;box-shadow:0 18px 44px rgba(38,43,33,.06);break-after:page;page-break-after:always}
.page:last-of-type{break-after:auto;page-break-after:auto}
.page-head{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:12px 22px;margin-bottom:18px;padding-bottom:14px;border-bottom:1px solid var(--line-strong)}
.page-kicker{display:block;margin-bottom:6px;color:var(--accent-deep);font-size:10px;font-weight:700;letter-spacing:.14em}
.page-head h2{display:flex;align-items:center;gap:9px;font-size:clamp(24px,3vw,34px);font-weight:800}
.page-head h3,.section-title-row h3{margin:0;font-family:var(--serif);font-size:22px;font-weight:800}
.city-meta{display:flex;flex-wrap:wrap;gap:5px 8px;color:var(--muted);font-size:10.5px}
.city-meta span{padding:3px 8px;background:var(--card-soft);border:1px solid var(--line);border-radius:999px}
.source-note{color:var(--muted);font-size:10.5px;text-align:right}
.city-dot{display:inline-block;width:10px;height:10px;border-radius:50%;flex:0 0 auto}
.city-pin{display:inline-block;width:8px;height:8px;margin-right:6px;border-radius:50%}

.overview-grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(250px,.75fr);gap:16px;align-items:start}
.unit-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}
.unit-group{padding:15px 16px;background:var(--card-soft);border:1px solid var(--line);border-radius:14px}
.unit-group h3{display:flex;align-items:center;gap:2px;margin:0 0 9px;font-family:var(--serif);font-size:19px;font-weight:800}
.unit-group h3 span{margin-left:auto;color:var(--muted);font-family:var(--sans);font-size:10px;font-weight:500}
.unit-group ol{display:flex;flex-direction:column;gap:8px;margin:0;padding:0;list-style:none}
.unit-group li{display:flex;gap:9px;align-items:flex-start}
.unit-number{display:inline-flex;align-items:center;justify-content:center;flex:0 0 21px;height:21px;margin-top:1px;color:#fffdf8;font-family:var(--numbers);font-size:11px;font-weight:700;background:var(--ink);border-radius:50%}
.unit-number.is-hub{background:#a96118;border-radius:7px}
.unit-group li strong{display:block;font-size:12px;line-height:1.5}
.unit-group li small{display:block;color:var(--muted);font-size:10px;line-height:1.55}
.weight-tag{display:inline-flex;align-items:center;height:17px;margin-left:5px;padding:0 5px;color:var(--accent-deep);font-family:var(--numbers);font-size:9px;font-weight:700;line-height:1;vertical-align:1px;background:var(--accent-soft);border-radius:5px;white-space:nowrap}
.threshold-card{padding:17px 18px;background:linear-gradient(145deg,#fbf7ed,#fffdf8);border:1px solid var(--line);border-radius:14px}
.threshold-row{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px dashed var(--line)}
.threshold-row span{color:var(--muted-dark);font-size:11px}
.threshold-row strong{font-family:var(--numbers);font-size:18px;font-weight:700}
.threshold-row strong small{font-family:var(--sans);font-size:9px;color:var(--muted)}
.threshold-card p{margin-top:10px;color:var(--muted);font-size:10.5px;line-height:1.75}

.section-title-row{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:8px 18px;margin:22px 0 11px}
.source-note{color:var(--muted);font-size:10.5px}
.top10-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:14px}
.top10-city{padding:14px 16px 12px;background:var(--card-soft);border:1px solid var(--line);border-radius:14px}
.top10-city h3{display:flex;align-items:center;gap:2px;margin:0 0 7px;font-family:var(--serif);font-size:20px;font-weight:800}
.top10-city h3 span{margin-left:auto;color:var(--muted);font-family:var(--sans);font-size:10px;font-weight:500}
.top10-list{display:flex;flex-direction:column;margin:0;padding:0;list-style:none}
.top10-list li{display:grid;grid-template-columns:30px minmax(0,1fr) auto;gap:10px;align-items:center;padding:8px 0;border-bottom:1px dashed var(--line)}
.top10-list li:last-child{border-bottom:0}
.top10-list .rank-dot{width:27px;height:27px;font-size:11px}
.top10-hotel{min-width:0}
.top10-hotel strong{display:block;overflow:hidden;font-size:11.5px;line-height:1.5;white-space:nowrap;text-overflow:ellipsis}
.top10-hotel strong em{display:inline-block;margin-left:5px;padding:0 4px;color:var(--city,var(--accent-deep));font-size:8px;font-style:normal;vertical-align:1px;background:color-mix(in srgb,var(--city,var(--accent-deep)) 13%,transparent);border-radius:4px}
.top10-hotel small{display:block;margin-top:1px;color:var(--muted);font-size:9.5px;line-height:1.5}
.top10-km{text-align:right;white-space:nowrap}
.top10-km b{display:block;font-family:var(--numbers);font-size:18px;line-height:1.2}
.top10-km small{display:block;color:var(--muted);font-size:8.5px}
.top10-empty{padding:20px 0!important;color:var(--muted);font-size:11px;text-align:center}
.footnote{margin-top:10px;color:var(--muted);font-size:10.5px;line-height:1.75}
.empty-note{margin:14px 0;padding:20px;color:var(--muted-dark);background:var(--card-soft);border:1px dashed var(--line-strong);border-radius:12px}
.empty-note.is-error{color:#8f3a26;background:#fff3ee;border-color:rgba(215,91,61,.25)}

.hotel-table{width:100%;border-collapse:collapse;font-size:11px}
.hotel-table th{padding:7px 8px;color:var(--muted);font-size:9.5px;font-weight:600;letter-spacing:.04em;text-align:left;white-space:nowrap;border-bottom:1px solid var(--line-strong)}
.hotel-table td{padding:9px 8px;vertical-align:top;border-bottom:1px solid var(--line)}
.hotel-table tbody tr:nth-child(even){background:rgba(248,244,235,.45)}
.hotel-table tbody tr:last-child td{border-bottom:0}
.hotel-table .num{text-align:right;white-space:nowrap}
.hotel-table td strong{font-size:11.5px;line-height:1.5}
.hotel-table .sub{display:block;margin-top:2px;color:var(--muted);font-size:9.5px;line-height:1.55}
.rank-cell{width:43px;text-align:center!important}
.rank-dot{display:inline-flex;align-items:center;justify-content:center;width:29px;height:29px;color:#fffdf8;font-family:var(--numbers);font-size:12px;font-weight:700;background:var(--city,var(--ink));border-radius:50%}
.rank-dot.is-searched{background:var(--blue)}
.city-pill{display:inline-flex;align-items:center;justify-content:center;min-width:32px;padding:2px 6px;color:#fffdf8;font-size:9px;font-weight:700;border-radius:6px;background:var(--ink);white-space:nowrap}
.table-link{display:inline-block;margin-top:4px;font-size:9.5px;font-weight:600}
.gap-note{display:block;margin-top:4px;color:#9a5b32;font-size:9.5px;line-height:1.5}
.price-note{display:block;margin-top:2px;color:var(--accent-deep);font-size:9.5px;font-weight:600;line-height:1.5}
.price-note b{font-family:var(--numbers);font-size:11px}
.price-note span{margin-left:5px;color:var(--muted);font-size:9px;font-weight:400}
.price-note.is-empty{color:var(--muted);font-weight:400}
.distance-list{display:flex;flex-wrap:wrap;gap:3px 5px;min-width:170px}
.distance-item{display:inline-flex;gap:4px;align-items:baseline;max-width:100%;padding:1px 6px;color:var(--muted-dark);font-size:9px;line-height:1.6;background:rgba(31,44,38,.045);border-radius:999px}
.distance-item em{max-width:120px;overflow:hidden;font-style:normal;white-space:nowrap;text-overflow:ellipsis}
.distance-item b{font-family:var(--numbers);color:var(--ink-soft);white-space:nowrap}
.distance-item .weight-tag{height:16px;margin-left:0;padding:0 4px;font-size:8.5px}

.map-figure{margin:0}
.map-stage{position:relative;overflow:hidden;background:#e9e4d8;border:1px solid var(--line);border-radius:16px}
.report-map-shell{position:relative}
.report-leaflet{position:relative;width:100%;height:clamp(360px,48vw,540px);overflow:hidden;background:#e9e4d8;border:1px solid var(--line);border-radius:16px}
.report-leaflet.leaflet-container{background:linear-gradient(rgba(31,44,38,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(31,44,38,.035) 1px,transparent 1px),#eae5da;background-size:42px 42px;font-family:var(--sans);font-size:12px}
.report-print-map{display:none;position:relative;overflow:hidden;background:#e9e4d8;border:1px solid var(--line);border-radius:16px}
.report-map-tools{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:7px 12px;margin-top:8px}
.report-map-hint{color:var(--muted);font-size:9.5px}
.report-map-reset{height:30px;padding:0 11px;color:var(--ink-soft);font-size:10px;font-weight:600;background:var(--card-soft);border:1px solid var(--line);border-radius:8px}
.report-map-reset:hover{color:var(--accent-deep);background:#fffdf8;border-color:rgba(215,91,61,.35)}
.report-map-warning{margin-top:7px;padding:8px 10px;color:#85562e;font-size:10px;line-height:1.55;background:#fbf1dc;border:1px solid rgba(201,154,75,.3);border-radius:8px}
.report-map-loading{display:flex;align-items:center;justify-content:center;height:100%;color:var(--muted);font-size:11px}
.report-marker-icon{background:transparent;border:0}
.report-map-pin{--pin-color:#1f2c26;position:relative;width:30px;height:40px;filter:drop-shadow(0 3px 5px rgba(31,44,38,.28))}
.report-map-pin::after{position:absolute;bottom:3px;left:50%;width:10px;height:10px;background:var(--pin-color);border-right:2px solid #fffdf8;border-bottom:2px solid #fffdf8;border-radius:0 0 3px 0;content:"";transform:translateX(-50%) rotate(45deg)}
.report-map-pin span{position:absolute;top:1px;left:50%;display:flex;align-items:center;justify-content:center;width:27px;height:27px;color:#fffdf8;font-family:var(--numbers);font-size:11px;font-weight:700;line-height:1;background:var(--pin-color);border:2px solid #fffdf8;border-radius:50%;transform:translateX(-50%)}
.report-map-pin.is-searched{--pin-color:#2563eb}
.report-map-pin.is-searched span{width:28px;height:28px}
.report-hub-marker-icon{background:transparent;border:0}
.report-map-hub{display:flex;align-items:center;justify-content:center;width:34px;height:34px;color:#fffdf8;background:linear-gradient(145deg,#b66d20,#8a4c12);border:2px solid #fffdf8;border-radius:11px;box-shadow:0 0 0 5px rgba(169,97,24,.18),0 5px 14px rgba(31,44,38,.25)}
.report-map-hub svg{width:19px;height:19px;fill:currentColor}
.report-leaflet .leaflet-control-zoom{overflow:hidden;margin:12px!important;border:0!important;border-radius:10px!important;box-shadow:0 5px 16px rgba(31,44,38,.17)!important}
.report-leaflet .leaflet-control-zoom a{width:32px!important;height:32px!important;color:var(--ink)!important;font-family:var(--numbers)!important;font-size:19px!important;line-height:30px!important;background:rgba(255,253,248,.96)!important;border-bottom-color:var(--line)!important}
.report-leaflet .leaflet-control-zoom a:hover{color:var(--accent-deep)!important;background:#fffdf8!important}
.report-leaflet .leaflet-control-attribution{padding:2px 6px!important;color:#6e746a!important;font-size:9px!important;line-height:1.45!important;background:rgba(255,253,248,.88)!important;border-radius:8px 0 0 0!important}
.report-leaflet .leaflet-control-attribution a{color:var(--ink-soft)!important}
.report-leaflet .leaflet-popup-content-wrapper{padding:0;background:var(--card);border:1px solid rgba(31,44,38,.1);border-radius:14px;box-shadow:0 16px 35px rgba(31,44,38,.22)}
.report-leaflet .leaflet-popup-content{width:248px!important;margin:14px 15px;color:var(--ink);font-family:var(--sans);font-size:12px;line-height:1.65;text-align:left}
.report-leaflet .leaflet-popup-tip{background:var(--card)}
.report-leaflet .leaflet-popup-close-button{top:7px;right:7px;width:24px;height:24px;color:#8b9086;font:20px/23px var(--sans);border-radius:7px}
.report-leaflet .leaflet-popup-close-button:hover{color:var(--ink);background:rgba(31,44,38,.06)}
.report-leaflet-tooltip{padding:5px 8px;color:#fffdf8;font-family:var(--sans);font-size:11px;font-weight:600;line-height:1.5;background:rgba(31,44,38,.95);border:0;border-radius:8px;box-shadow:0 5px 14px rgba(31,44,38,.2)}
.report-leaflet-tooltip::before{display:none}
.report-popup-kicker{display:block;margin-bottom:4px;color:var(--accent-deep);font-size:9.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase}
.report-popup.is-unit .report-popup-kicker{color:var(--teal)}
.report-popup.is-unit.is-hub .report-popup-kicker{color:#a96118}
.report-popup.is-searched .report-popup-kicker{color:#1d4ed8}
.report-popup-name{display:block;padding-right:17px;font-family:var(--serif);font-size:16px;font-weight:800;line-height:1.45;letter-spacing:-.015em}
.report-popup-meta{display:flex;flex-wrap:wrap;gap:5px 10px;align-items:center;margin-top:5px;color:var(--muted-dark);font-size:11px}
.report-popup-meta b{color:var(--ink);font-family:var(--numbers);font-size:12px;font-weight:700}
.report-popup-tag{display:inline-flex;align-items:center;min-height:20px;padding:0 7px;color:var(--muted-dark);font-size:10px;font-weight:600;background:rgba(31,44,38,.05);border-radius:6px}
.report-popup-route{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;margin-top:8px;padding-top:7px;color:var(--ink-soft);font-size:10.5px;border-top:1px dashed var(--line)}
.report-popup-route b{color:var(--accent-deep);font-family:var(--numbers);font-size:12px}
.report-popup.is-searched .report-popup-route b{color:#1d4ed8}
.report-popup-units{display:flex;flex-wrap:wrap;gap:4px 5px;margin-top:8px}
.report-popup-unit{display:inline-flex;gap:4px;align-items:baseline;max-width:100%;padding:2px 7px;color:var(--muted-dark);font-size:9.5px;line-height:1.55;background:rgba(37,99,235,.07);border-radius:999px}
.report-popup-unit em{max-width:120px;overflow:hidden;font-style:normal;white-space:nowrap;text-overflow:ellipsis}
.report-popup-unit b{color:var(--ink-soft);font-family:var(--numbers);font-size:10.5px;white-space:nowrap}
.report-popup-weight{flex:0 0 auto;color:var(--accent-deep);font-family:var(--numbers);font-size:10px;font-style:normal;font-weight:700;white-space:nowrap}
.report-popup.is-searched .report-popup-weight{color:#1d4ed8}
.report-popup p{margin:7px 0 0;color:var(--muted-dark);font-size:11px;line-height:1.65}
.report-popup-link{display:inline-block;margin-top:6px;color:var(--accent-deep);font-size:10.5px;font-weight:600}
.report-map{display:block;width:100%;height:auto;background:#e9e4d8}
.map-stamp{position:absolute;right:10px;bottom:10px;padding:4px 8px;color:var(--muted-dark);font-size:9px;background:rgba(255,253,248,.92);border:1px solid var(--line);border-radius:7px}
.map-legend{display:flex;flex-wrap:wrap;gap:7px 16px;align-items:center;margin-top:10px;padding:9px 11px;background:var(--card-soft);border:1px solid var(--line);border-radius:10px}
.legend-item{display:inline-flex;align-items:center;gap:5px;color:var(--ink-soft);font-size:10px;font-weight:600;white-space:nowrap}
.legend-item em{margin-left:2px;color:var(--muted);font-size:9px;font-style:normal;font-weight:400}
.legend-symbol{width:15px;height:19px;flex:0 0 auto}
.legend-symbol-wide{width:25px;height:17px}
.map-caption{margin-top:7px;color:var(--muted);font-size:9.5px;line-height:1.6}
.map-empty{padding:80px 20px;text-align:center;color:var(--muted);background:#e9e4d8}
.map-index{display:flex;flex-wrap:wrap;gap:5px 8px;align-items:center;margin-top:9px}
.map-index.is-searched .index-item{background:rgba(37,99,235,.06);border-color:rgba(37,99,235,.16)}
.index-label{flex:0 0 100%;margin-top:3px;color:var(--muted);font-size:9.5px;font-weight:700;letter-spacing:.04em}
.index-item{display:inline-flex;gap:5px;align-items:center;max-width:100%;padding:2px 7px;color:var(--muted-dark);font-size:9.5px;line-height:1.55;background:rgba(31,44,38,.045);border-radius:999px}
.index-item b{display:inline-flex;align-items:center;justify-content:center;flex:0 0 16px;height:16px;color:#fffdf8;font-family:var(--numbers);font-size:9px;background:var(--ink);border-radius:50%}
.index-item.is-hub{background:rgba(169,97,24,.08);border-color:rgba(169,97,24,.2)}
.index-item b.is-hub{background:#a96118}
.index-item .weight-tag{height:16px;margin-left:0;padding:0 4px;font-size:8.5px}
.searched-query-note{margin-top:8px;color:#1d4ed8;font-size:10.5px}
.blue-legend{display:inline-flex;gap:5px;align-items:center;color:#1d4ed8;font-size:10px;font-weight:600}
.blue-legend i{width:8px;height:8px;background:var(--blue);border-radius:50%}

.searched-section{margin-top:22px;padding-top:2px;border-top:1px dashed rgba(37,99,235,.28)}
.searched-section .page-kicker{color:#1d4ed8}
.searched-section h3{margin:0;font-family:var(--serif);font-size:20px;font-weight:800}
.searched-table tbody tr:nth-child(even){background:rgba(37,99,235,.035)}

.notice{margin:16px auto 0;padding:13px 18px;font-size:11px;line-height:1.75;border-radius:12px;background:var(--card-soft);border:1px solid var(--line)}
.notice.is-blue{color:#1e3a8a;background:#eff6ff;border-color:rgba(37,99,235,.24)}
.notice.is-warn{color:#85562e;background:#fbf1dc;border-color:rgba(201,154,75,.3)}
.blue-text{color:#1d4ed8}
.report-footer{max-width:1140px;margin:22px auto 0;padding:20px 26px;color:var(--muted);font-size:10px;line-height:1.8;border-top:1px solid var(--line)}
.report-footer p+p{margin-top:7px}
.report-footer strong{color:var(--muted-dark)}
.footer-meta{margin-top:12px!important;color:#8a8f85;font-family:var(--numbers);letter-spacing:.04em}

@media (max-width:860px){
  .overview-grid{grid-template-columns:1fr}
  .report-cover{padding:22px 20px 24px;border-radius:18px}
  .page{padding:22px 16px 24px;border-radius:16px}
  .cover-top{margin-bottom:24px}
  .report-cover h1{font-size:42px}
  .hotel-table{min-width:760px}
  .table-scroll{overflow-x:auto}
  .page{overflow-x:auto}
}
@media print{
  @page{size:A4 landscape;margin:9mm}
  html,body{background:#fff}
  body{font-size:11px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
  main,.report-cover,.report-footer{width:100%;margin-left:0;margin-right:0}
  .report-cover{margin-top:0;padding:18px 22px 20px;border-radius:0}
  .report-cover h1{font-size:46px}
  .cover-top{margin-bottom:18px}
  .cover-lead{font-size:11px}
  .cover-meta{margin-top:18px;padding-top:12px}
  .print-button{display:none}
  .page{margin-top:0;padding:0 0 8px;border:0;border-radius:0;box-shadow:none;break-after:page;page-break-after:always;overflow:visible}
  .page:last-of-type{break-after:auto;page-break-after:auto}
  .page-head{margin-bottom:10px;padding-bottom:9px}
  .report-leaflet,.report-map-tools,.report-map-warning,.report-map-loading{display:none!important}
  .report-print-map{display:block!important}
  .map-stage,.report-print-map,.map-figure,.hotel-table tr{break-inside:avoid;page-break-inside:avoid}
  .hotel-table{font-size:9.5px}
  .hotel-table td strong{font-size:10px}
  .report-footer{padding:10px 0 0;font-size:8.5px}
  .notice{break-inside:avoid}
}
"""


REPORT_MAP_JS = r"""
(function () {
  "use strict";
  var dataElement = document.getElementById("report-map-data");
  if (!dataElement || !window.L) return;
  var payload;
  try {
    payload = JSON.parse(dataElement.textContent || "{}");
  } catch (error) {
    return;
  }
  var maps = Array.isArray(payload.maps) ? payload.maps : [];
  var TILE_PRIMARY = {
    url: "https://tile.openstreetmap.de/{z}/{x}/{y}.png",
    maxNativeZoom: 20,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors'
  };
  var TILE_FALLBACK = {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    maxNativeZoom: 16,
    attribution: "Tiles &copy; Esri &mdash; Esri, HERE, Garmin, &copy; OpenStreetMap contributors"
  };

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function fmtKm(value) {
    var number = Number(value);
    return Number.isFinite(number) ? number.toFixed(1) : "—";
  }

  function fmtNumber(value) {
    var number = Number(value);
    return Number.isFinite(number) ? number.toLocaleString("zh-CN") : "0";
  }

  function unitWeight(unit) {
    var number = Number(unit && unit.weight);
    if (!Number.isFinite(number)) return 1;
    return Math.max(0, Math.min(5, number));
  }

  function fmtWeight(value) {
    var text = unitWeight({ weight: value }).toFixed(2).replace(/0+$/, "");
    if (text.charAt(text.length - 1) === ".") text += "0";
    return text;
  }

  function hasCustomWeight(unit) {
    return Math.abs(unitWeight(unit) - 1) > 1e-9;
  }

  function fmtDuration(value) {
    var minutes = Number(value);
    if (!Number.isFinite(minutes)) return "—";
    if (minutes < 60) return Math.round(minutes) + " 分钟";
    var hours = Math.floor(minutes / 60);
    var rest = Math.round(minutes % 60);
    return rest ? hours + " 小时 " + rest + " 分" : hours + " 小时";
  }

  function shortText(value, maxLength) {
    var chars = Array.from(String(value || ""));
    return chars.length > maxLength ? chars.slice(0, maxLength).join("") + "…" : chars.join("");
  }

  function makeIcon(kind, label, color) {
    var style = kind === "hotel" ? ' style="--pin-color:' + esc(color) + '"' : "";
    return L.divIcon({
      className: "report-marker-icon",
      html: '<div class="report-map-pin is-' + kind + '"' + style + "><span>" + esc(label) + "</span></div>",
      iconSize: [30, 40],
      iconAnchor: [15, 37],
      popupAnchor: [0, -34],
      tooltipAnchor: [0, -32]
    });
  }

  function hubIcon(type) {
    var path = type === "airport"
      ? "M21 16v-2l-8-5V3.5A1.5 1.5 0 0 0 11.5 2 1.5 1.5 0 0 0 10 3.5V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5z"
      : "M12 2C8.13 2 5 2.9 5 6v9.5C5 17.43 6.57 19 8.5 19L7 20.5V21h10v-.5L15.5 19c1.93 0 3.5-1.57 3.5-3.5V6c0-3.1-3.13-4-7-4zm0 2c3.26 0 5 1 5 2v3H7V6c0-1 1.74-2 5-2zM7 15v-4h10v4H7zm1.5 2.5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm7 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z";
    return L.divIcon({
      className: "report-marker-icon report-hub-marker-icon",
      html: '<div class="report-map-hub is-' + esc(type) + '"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg></div>',
      iconSize: [36, 36],
      iconAnchor: [18, 18],
      popupAnchor: [0, -18],
      tooltipAnchor: [0, -21]
    });
  }

  function ratingHtml(hotel, kind) {
    if (hotel.ratingMissing || hotel.score == null) {
      return '<span class="report-popup-tag">' + (kind === "searched" ? "地图检索 · 暂无评分" : "暂无评分") + "</span>";
    }
    var parts = ['<span><b>' + esc(Number(hotel.score).toFixed(1)) + "</b> 分</span>"];
    if (hotel.reviewCount != null) {
      parts.push("<span>" + esc(fmtNumber(hotel.reviewCount)) + " 条点评</span>");
    }
    return parts.join("");
  }

  function distanceList(hotel, city) {
    if (!Array.isArray(hotel.distances) || !hotel.distances.length) return "";
    var chips = [];
    (city.units || []).forEach(function (unit) {
      var value = hotel.distances[unit.index];
      if (value == null) return;
      var weight = hasCustomWeight(unit) ? '<i class="report-popup-weight">×' + esc(fmtWeight(unitWeight(unit))) + "</i>" : "";
      chips.push('<span class="report-popup-unit"><em>' + esc(unit.name) + "</em>" + weight + "<b>" + esc(fmtKm(value)) + " km</b></span>");
    });
    return chips.length ? '<div class="report-popup-units">' + chips.join("") + "</div>" : "";
  }

  function linkHtml(hotel) {
    if (!hotel.link) return "";
    return '<a class="report-popup-link" href="' + esc(hotel.link) + '" target="_blank" rel="noopener noreferrer">' + esc(hotel.linkLabel || "查看详情") + " ↗</a>";
  }

  function unitPopup(unit, city) {
    var top = city.hotels && city.hotels[0];
    var distance = top && Array.isArray(top.distances) ? top.distances[unit.index] : null;
    var isHub = unit.kind === "hub";
    var kicker = isHub ? ("交通枢纽 · " + (unit.hubType === "airport" ? "机场" : "火车站")) : "参访单位";
    var weightNote = '<span>节点权重 <b>×' + esc(fmtWeight(unitWeight(unit))) + "</b></span>";
    var distanceNote = distance != null ? '<span>距首选酒店 <b>' + esc(fmtKm(distance)) + " km</b></span>" : "";
    return '<div class="report-popup is-unit' + (isHub ? " is-hub" : "") + '">' +
      '<span class="report-popup-kicker">' + esc(kicker) + ' · ' + esc(city.cityName) + "</span>" +
      '<strong class="report-popup-name">' + esc(unit.name) + "</strong>" +
      '<div class="report-popup-route">' + weightNote + distanceNote + "</div>" +
      "<p>" + esc(unit.address || "") + "</p></div>";
  }

  function hotelPopup(hotel, city) {
    var kicker = city.cityName + " · 第 " + hotel.rank + " 名" + (Number(hotel.rank) === 1 ? " · 首选" : "");
    var duration = hotel.durationMin != null ? '<span>预计在途 <b>' + esc(fmtDuration(hotel.durationMin)) + "</b></span>" : "";
    return '<div class="report-popup">' +
      '<span class="report-popup-kicker">' + esc(kicker) + "</span>" +
      '<strong class="report-popup-name">' + esc(hotel.name) + "</strong>" +
      '<div class="report-popup-meta">' + ratingHtml(hotel, "hotel") +
        '<span><b>' + esc(fmtKm(hotel.totalKm)) + "</b> km 加权合计</span></div>" +
      '<div class="report-popup-route"><span>最远单位 <b>' + esc(fmtKm(hotel.maxKm)) + " km</b></span>" + duration + "</div>" +
      distanceList(hotel, city) +
      "<p>" + esc(hotel.address || "") + "</p>" + linkHtml(hotel) + "</div>";
  }

  function searchedPopup(hotel, city) {
    var kicker = "指定搜索酒店 · " + hotel.sourceLabel + (hotel.rank ? " · 第 " + hotel.rank + " 家" : "");
    var duration = hotel.durationMin != null ? '<span>预计在途 <b>' + esc(fmtDuration(hotel.durationMin)) + "</b></span>" : "";
    return '<div class="report-popup is-searched">' +
      '<span class="report-popup-kicker">' + esc(kicker) + "</span>" +
      '<strong class="report-popup-name">' + esc(hotel.name) + "</strong>" +
      '<div class="report-popup-meta">' + ratingHtml(hotel, "searched") +
        '<span><b>' + esc(fmtKm(hotel.totalKm)) + "</b> km 加权合计</span></div>" +
      '<div class="report-popup-route"><span>最远单位 <b>' + esc(fmtKm(hotel.maxKm)) + " km</b></span>" + duration + "</div>" +
      distanceList(hotel, city) +
      "<p>" + esc(hotel.address || "") + "</p>" + linkHtml(hotel) + "</div>";
  }

  function initCityMap(city) {
    var container = document.getElementById(city.id) || document.getElementById("report-map-" + city.city);
    if (!container) return;
    container.innerHTML = "";
    var map = L.map(container, {
      zoomControl: true,
      attributionControl: true,
      minZoom: 8,
      maxZoom: 22,
      zoomSnap: 0.5,
      scrollWheelZoom: true,
      dragging: true,
      touchZoom: true,
      doubleClickZoom: true,
      boxZoom: true,
      keyboard: true
    });
    if (map.attributionControl) map.attributionControl.setPrefix(false);

    var warning = document.querySelector('[data-map-warning="' + city.city + '"]');
    var primary = L.tileLayer(TILE_PRIMARY.url, {
      maxZoom: 22,
      maxNativeZoom: TILE_PRIMARY.maxNativeZoom,
      attribution: TILE_PRIMARY.attribution
    });
    var primaryLoaded = 0;
    var primaryErrors = 0;
    var fallbackStarted = false;
    primary.on("tileload", function () {
      primaryLoaded += 1;
      if (warning) warning.hidden = true;
    });
    primary.on("tileerror", function () {
      primaryErrors += 1;
      if (primaryLoaded === 0 && primaryErrors >= 2 && !fallbackStarted) {
        fallbackStarted = true;
        map.removeLayer(primary);
        var fallback = L.tileLayer(TILE_FALLBACK.url, {
          maxZoom: 22,
          maxNativeZoom: TILE_FALLBACK.maxNativeZoom,
          attribution: TILE_FALLBACK.attribution
        });
        var fallbackLoaded = 0;
        var fallbackErrors = 0;
        fallback.on("tileload", function () {
          fallbackLoaded += 1;
          if (warning) warning.hidden = true;
        });
        fallback.on("tileerror", function () {
          fallbackErrors += 1;
          if (fallbackLoaded === 0 && fallbackErrors >= 2 && warning) warning.hidden = false;
        });
        fallback.addTo(map);
      }
    });
    primary.addTo(map);

    var bounds = L.latLngBounds([]);
    function extend(point) {
      if (!Array.isArray(point)) return;
      var lat = Number(point[0]);
      var lng = Number(point[1]);
      if (Number.isFinite(lat) && Number.isFinite(lng)) bounds.extend([lat, lng]);
    }

    (city.routes || []).forEach(function (route) {
      var coords = (route.coords || []).map(function (point) {
        return [Number(point[0]), Number(point[1])];
      }).filter(function (point) {
        return Number.isFinite(point[0]) && Number.isFinite(point[1]);
      });
      coords.forEach(extend);
      if (coords.length < 2) return;
      L.polyline(coords, {
        color: "#fffdf8",
        weight: 6.5,
        opacity: 0.82,
        lineCap: "round",
        lineJoin: "round",
        interactive: false
      }).addTo(map);
      var line = L.polyline(coords, {
        color: city.color,
        weight: 3,
        opacity: 0.82,
        lineCap: "round",
        lineJoin: "round",
        dashArray: route.dashed ? "6 8" : null
      }).addTo(map);
      line.bindTooltip(
        "首选酒店 → " + esc(route.unitName) + (route.distanceKm != null ? " · " + esc(fmtKm(route.distanceKm)) + " km" : ""),
        { sticky: true, direction: "top", className: "report-leaflet-tooltip" }
      );
    });

    (city.units || []).forEach(function (unit) {
      var coord = [Number(unit.lat), Number(unit.lng)];
      extend(coord);
      var isHub = unit.kind === "hub";
      var marker = L.marker(coord, {
        icon: isHub ? hubIcon(unit.hubType) : makeIcon("unit", String(unit.index + 1), city.color),
        zIndexOffset: isHub ? 1150 : 1100,
        title: unit.name,
        riseOnHover: true,
        keyboard: true
      }).addTo(map);
      marker.bindTooltip((isHub ? (unit.hubType === "airport" ? "机场 · " : "火车站 · ") : "") + esc(unit.name), {
        direction: "top",
        offset: [0, -4],
        className: "report-leaflet-tooltip",
        opacity: 1
      });
      marker.bindPopup(unitPopup(unit, city), {
        className: "report-leaflet-popup",
        maxWidth: 300,
        minWidth: 230,
        autoPanPadding: [22, 22]
      });
    });

    (city.hotels || []).forEach(function (hotel) {
      var coord = [Number(hotel.lat), Number(hotel.lng)];
      extend(coord);
      var isFirst = Number(hotel.rank) === 1;
      var marker = L.marker(coord, {
        icon: makeIcon("hotel", String(hotel.rank), city.color),
        zIndexOffset: isFirst ? 1200 : 500 - Number(hotel.rank || 0),
        title: hotel.name,
        riseOnHover: true,
        keyboard: true
      }).addTo(map);
      marker.bindTooltip(
        (isFirst ? "首选 · " : "第 " + hotel.rank + " 名 · ") + esc(shortText(hotel.name, 22)),
        { direction: "top", offset: [0, -6], className: "report-leaflet-tooltip", opacity: 1 }
      );
      marker.bindPopup(hotelPopup(hotel, city), {
        className: "report-leaflet-popup",
        maxWidth: 300,
        minWidth: 230,
        autoPanPadding: [22, 22]
      });
    });

    (city.searched || []).forEach(function (hotel) {
      var coord = [Number(hotel.lat), Number(hotel.lng)];
      extend(coord);
      var marker = L.marker(coord, {
        icon: makeIcon("searched", String(hotel.rank), city.color),
        zIndexOffset: 1300,
        title: hotel.name,
        riseOnHover: true,
        keyboard: true
      }).addTo(map);
      marker.bindTooltip("搜索酒店 · " + esc(shortText(hotel.name, 22)), {
        direction: "top",
        offset: [0, -6],
        className: "report-leaflet-tooltip",
        opacity: 1
      });
      marker.bindPopup(searchedPopup(hotel, city), {
        className: "report-leaflet-popup",
        maxWidth: 300,
        minWidth: 230,
        autoPanPadding: [22, 22]
      });
    });

    function resetView() {
      if (bounds.isValid()) {
        map.fitBounds(bounds, {
          paddingTopLeft: [42, 42],
          paddingBottomRight: [54, 46],
          maxZoom: 15
        });
      } else {
        var center = city.center || { lat: 30.6574, lng: 104.0659 };
        map.setView([Number(center.lat), Number(center.lng)], 11);
      }
    }
    resetView();
    var resetButton = document.querySelector('[data-map-reset="' + city.city + '"]');
    if (resetButton) resetButton.addEventListener("click", resetView);
    window.setTimeout(function () { map.invalidateSize(); }, 180);
  }

  maps.forEach(initCityMap);
})();
"""

"""口碑过滤与行程排序（纯函数，便于单元测试）。"""

from __future__ import annotations

import math
from typing import Any, Callable

from .geo import haversine_km


RouteFunction = Callable[
    [list[tuple[float, float]], list[tuple[float, float]]],
    dict[str, Any] | None,
]

DEFAULT_WEIGHT = 1.0
MIN_WEIGHT = 0.0
MAX_WEIGHT = 5.0


def _unit_weight(unit: dict[str, Any]) -> float:
    try:
        weight = float(unit.get("weight", DEFAULT_WEIGHT))
    except (TypeError, ValueError):
        return DEFAULT_WEIGHT
    if not math.isfinite(weight):
        return DEFAULT_WEIGHT
    return max(MIN_WEIGHT, min(MAX_WEIGHT, weight))


def review_decision(hotel: dict[str, Any], min_rating: float, min_reviews: int) -> str | None:
    """返回过滤原因；None 表示通过口碑门槛。"""
    score = hotel.get("score")
    if score is None or score == "":
        return "rating"
    try:
        score_value = float(score)
    except (TypeError, ValueError):
        return "rating"
    if score_value < float(min_rating):
        return "rating"

    raw_reviews = hotel.get("review_count")
    if raw_reviews is None or raw_reviews == "":
        review_value = 0
    else:
        try:
            review_value = int(raw_reviews)
        except (TypeError, ValueError):
            review_value = 0
    if review_value < int(min_reviews):
        return "reviews"
    return None


def _safe_score(hotel: dict[str, Any]) -> float:
    try:
        return float(hotel.get("score") or 0)
    except (TypeError, ValueError):
        return 0.0


def _safe_reviews(hotel: dict[str, Any]) -> int:
    try:
        return int(hotel.get("review_count") or 0)
    except (TypeError, ValueError):
        return 0


def _sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row["total_km"],
        -_safe_score(row),
        -_safe_reviews(row),
        str(row.get("name") or ""),
    )


def rank_hotels(
    hotels: list[dict[str, Any]],
    units: list[dict[str, Any]],
    min_rating: float = 4.5,
    min_reviews: int = 30,
    top_n: int = 10,
    route_fn: RouteFunction | None = None,
    prefilter_limit: int = 70,
) -> dict[str, Any]:
    """先筛口碑，再按到各单位的加权距离由近到远排序。

    * 距离口径：每家点位的单程驾车距离 × 该点位权重后求和；默认权重 1.0，
      权重 0 表示该点位不参与排序。分别当日往返时排名不变。
    * 为控制公共 OSRM 服务的请求规模，口碑达标酒店较多时，先用直线距离
      取前 ``prefilter_limit`` 家，再对它们计算真实路网距离。
    * 路网不可用时明确回退为直线距离，并在 source 中标注 ``haversine``。
    """
    if not units:
        raise ValueError("至少需要一家参访单位")
    cleaned_units: list[dict[str, Any]] = []
    for unit in units:
        lat, lng = float(unit["lat"]), float(unit["lng"])
        cleaned_units.append({"lat": lat, "lng": lng, "weight": _unit_weight(unit)})

    min_rating = float(min_rating)
    min_reviews = int(min_reviews)
    top_n = max(1, int(top_n))
    prefilter_limit = max(1, int(prefilter_limit))

    eligible: list[dict[str, Any]] = []
    below_rating = 0
    below_reviews = 0
    missing_location = 0
    for hotel in hotels:
        if not hotel.get("lat") or not hotel.get("lng"):
            missing_location += 1
            continue
        reason = review_decision(hotel, min_rating, min_reviews)
        if reason == "rating":
            below_rating += 1
        elif reason == "reviews":
            below_reviews += 1
        else:
            eligible.append(hotel)

    haversine_rows: dict[str, dict[str, Any]] = {}
    for hotel in eligible:
        d = [
            haversine_km(
                float(hotel["lat"]),
                float(hotel["lng"]),
                unit["lat"],
                unit["lng"],
            )
            for unit in cleaned_units
        ]
        haversine_rows[str(hotel["id"])] = {
            "distances": d,
            "total": sum(distance * unit["weight"] for distance, unit in zip(d, cleaned_units)),
        }

    eligible.sort(key=lambda h: (haversine_rows[str(h["id"])]["total"], -_safe_score(h), -_safe_reviews(h)))
    used_prefilter = len(eligible) > prefilter_limit
    selected = eligible[:prefilter_limit] if used_prefilter else list(eligible)

    route_data: dict[str, Any] | None = None
    if selected and route_fn is not None:
        origins = [(float(h["lat"]), float(h["lng"])) for h in selected]
        destinations = [(unit["lat"], unit["lng"]) for unit in cleaned_units]
        try:
            route_data = route_fn(origins, destinations)
        except Exception:
            route_data = None
        if route_data:
            matrix = route_data.get("distances_km") or []
            valid = len(matrix) == len(selected) and all(
                isinstance(row, list)
                and len(row) == len(cleaned_units)
                and all(isinstance(x, (int, float)) and x >= 0 for x in row)
                for row in matrix
            )
            if not valid:
                route_data = None

    route_source = "osrm" if route_data else "haversine"
    rows: list[dict[str, Any]] = []
    duration_matrix = (route_data or {}).get("durations_min") or []
    for index, hotel in enumerate(selected):
        distances = (
            [float(x) for x in route_data["distances_km"][index]]
            if route_data
            else haversine_rows[str(hotel["id"])]["distances"]
        )
        raw_total_km = sum(distances)
        weighted_total_km = sum(
            distance * unit["weight"]
            for distance, unit in zip(distances, cleaned_units)
        )
        row = dict(hotel)
        row.update(
            {
                "distances_km": [round(value, 2) for value in distances],
                "total_km": round(weighted_total_km, 2),
                "weighted_total_km": round(weighted_total_km, 2),
                "raw_total_km": round(raw_total_km, 2),
                "avg_km": round(raw_total_km / len(distances), 2),
                "max_km": round(max(distances), 2),
                "min_km": round(min(distances), 2),
                "total_round_trip_km": round(weighted_total_km * 2, 2),
            }
        )
        if route_data and len(duration_matrix) == len(selected):
            durations = [float(x) for x in duration_matrix[index]]
            row["durations_min"] = [round(value, 1) for value in durations]
            row["duration_min_total"] = round(sum(durations), 1)
            row["duration_min_max"] = round(max(durations), 1)
        else:
            row["durations_min"] = None
            row["duration_min_total"] = None
            row["duration_min_max"] = None
        rows.append(row)

    rows.sort(key=_sort_key)
    rows = rows[:top_n]
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank

    return {
        "ranked": rows,
        "stats": {
            "candidate_count": len(hotels),
            "eligible_count": len(eligible),
            "excluded_rating": below_rating,
            "excluded_reviews": below_reviews,
            "excluded_missing_location": missing_location,
            "route_evaluated": len(selected),
            "ranked_count": len(rows),
            "route_source": route_source,
            "used_prefilter": used_prefilter,
            "prefilter_limit": prefilter_limit,
        },
    }

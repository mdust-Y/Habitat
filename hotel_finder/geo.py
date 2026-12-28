"""坐标转换与城市配置。

百度地图的检索页返回 BD09MC（百度墨卡托），携程返回 BD09 经纬度；
OSRM 使用 WGS84，因此统一在本模块转换为 WGS84。
算法与 gcoord（MIT）保持一致，仅使用 Python 标准库。
"""

from __future__ import annotations

import math
from typing import Any

CITIES: dict[str, dict[str, Any]] = {
    "chengdu": {
        "key": "chengdu",
        "name": "成都",
        "ctrip_id": 28,
        "baidu_id": "75",
        "center": {"lat": 30.6574, "lng": 104.0659},
        "default_pages": 8,
        "color": "#d75b3d",
        "color_deep": "#b7462b",
        "color_soft": "#fae6dd",
    },
    "mianyang": {
        "key": "mianyang",
        "name": "绵阳",
        "ctrip_id": 370,
        "baidu_id": "80",
        "center": {"lat": 31.4696, "lng": 104.7450},
        "default_pages": 5,
        "color": "#2f6660",
        "color_deep": "#2f6660",
        "color_soft": "#e0ece7",
    },
    "beijing": {
        "key": "beijing",
        "name": "北京",
        "ctrip_id": 1,
        "baidu_id": "131",
        "center": {"lat": 39.9042, "lng": 116.4074},
        "default_pages": 8,
        "color": "#7a3e55",
        "color_deep": "#6f344a",
        "color_soft": "#f2e5ea",
    },
    "shanghai": {
        "key": "shanghai",
        "name": "上海",
        "ctrip_id": 2,
        "baidu_id": "289",
        "center": {"lat": 31.2304, "lng": 121.4737},
        "default_pages": 8,
        "color": "#3d5f86",
        "color_deep": "#355576",
        "color_soft": "#e5edf4",
    },
    "kunming": {
        "key": "kunming",
        "name": "昆明",
        "ctrip_id": 34,
        "baidu_id": "253",
        "center": {"lat": 25.0389, "lng": 102.7183},
        "default_pages": 6,
        "color": "#5f7f4b",
        "color_deep": "#4e6d3c",
        "color_soft": "#e8efe1",
    },
    "guangzhou": {
        "key": "guangzhou",
        "name": "广州",
        "ctrip_id": 32,
        "baidu_id": "257",
        "center": {"lat": 23.1291, "lng": 113.2644},
        "default_pages": 8,
        "color": "#9a6528",
        "color_deep": "#87551c",
        "color_soft": "#f3e8d7",
    },
}


def city_by_name(name: str) -> dict[str, Any] | None:
    name = (name or "").strip()
    for city in CITIES.values():
        if name in (city["key"], city["name"]):
            return city
    return None


def _out_of_china(lng: float, lat: float) -> bool:
    return not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
    ret = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    ret += (20 * math.sin(y * math.pi) + 40 * math.sin(y / 3 * math.pi)) * 2 / 3
    ret += (160 * math.sin(y / 12 * math.pi) + 320 * math.sin(y * math.pi / 30)) * 2 / 3
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    ret += (20 * math.sin(x * math.pi) + 40 * math.sin(x / 3 * math.pi)) * 2 / 3
    ret += (150 * math.sin(x / 12 * math.pi) + 300 * math.sin(x / 30 * math.pi)) * 2 / 3
    return ret


def _delta(lng: float, lat: float) -> tuple[float, float]:
    a = 6378245.0
    ee = 0.00669342162296594323
    d_lat = _transform_lat(lng - 105, lat - 35)
    d_lng = _transform_lng(lng - 105, lat - 35)
    rad_lat = lat / 180 * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - ee * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lng = d_lng * 180 / (a / sqrt_magic * math.cos(rad_lat) * math.pi)
    d_lat = d_lat * 180 / (a * (1 - ee) / (magic * sqrt_magic) * math.pi)
    return d_lng, d_lat


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    if _out_of_china(lng, lat):
        return lng, lat
    d_lng, d_lat = _delta(lng, lat)
    return lng + d_lng, lat + d_lat


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    if _out_of_china(lng, lat):
        return lng, lat
    w_lng, w_lat = lng, lat
    for _ in range(10):
        d_lng, d_lat = _delta(w_lng, w_lat)
        dx = w_lng + d_lng - lng
        dy = w_lat + d_lat - lat
        if abs(dx) <= 1e-6 and abs(dy) <= 1e-6:
            break
        w_lng -= dx
        w_lat -= dy
    return w_lng, w_lat


def bd09_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    x = lng - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * math.pi * 3000 / 180)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * math.pi * 3000 / 180)
    return z * math.cos(theta), z * math.sin(theta)


def bd09_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    gcj_lng, gcj_lat = bd09_to_gcj02(lng, lat)
    return gcj02_to_wgs84(gcj_lng, gcj_lat)


_MCBAND = [12890594.86, 8362377.87, 5591021, 3481989.83, 1678043.12, 0]
_MC2LL = [
    [1.410526172116255e-8, 8.98305509648872e-6, -1.9939833816331, 200.9824383106796, -187.2403703815547, 91.6087516669843, -23.38765649603339, 2.57121317296198, -0.03801003308653, 17337981.2],
    [-7.435856389565537e-9, 8.983055097726239e-6, -0.78625201886289, 96.32687599759846, -1.85204757529826, -59.36935905485877, 47.40033549296737, -16.50741931063887, 2.28786674699375, 10260144.86],
    [-3.030883460898826e-8, 8.98305509983578e-6, 0.30071316287616, 59.74293618442277, 7.357984074871, -25.38371002664745, 13.45380521110908, -3.29883767235584, 0.32710905363475, 6856817.37],
    [-1.981981304930552e-8, 8.983055099779535e-6, 0.03278182852591, 40.31678527705744, 0.65659298677277, -4.44255534477492, 0.85341911805263, 0.12923347998204, -0.04625736007561, 4482777.06],
    [3.09191371068437e-9, 8.983055096812155e-6, 6.995724062e-5, 23.10934304144901, -0.00023663490511, -0.6321817810242, -0.00663494467273, 0.03430082397953, -0.00466043876332, 2555164.4],
    [2.890871144776878e-9, 8.983055095805407e-6, -3.068298e-8, 7.47137025468032, -3.53937994e-6, -0.02145144861037, -1.234426596e-5, 3.29516238e-5, -9.787379e-8, 680175.46],
]


def bd09mc_to_bd09(x: float, y: float) -> tuple[float, float]:
    factors = _MC2LL[-1]
    for index, band in enumerate(_MCBAND):
        if abs(y) >= band:
            factors = _MC2LL[index]
            break
    cc = abs(y) / factors[9]
    xt = factors[0] + factors[1] * abs(x)
    yt = (
        factors[2]
        + factors[3] * cc
        + factors[4] * cc**2
        + factors[5] * cc**3
        + factors[6] * cc**4
        + factors[7] * cc**5
        + factors[8] * cc**6
    )
    return (xt if x >= 0 else -xt), (yt if y >= 0 else -yt)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def distance_to_city_km(city: dict[str, Any], lat: float, lng: float) -> float:
    center = city["center"]
    return haversine_km(lat, lng, center["lat"], center["lng"])

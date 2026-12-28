"""业务编排：缓存、回退、分组与结果汇总。"""

from __future__ import annotations

import difflib
import json
import math
import os
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .geo import CITIES, city_by_name, haversine_km
from .ranking import rank_hotels, review_decision
from .report import REPORT_TOP_N, render_report
from .sources import (
    BaiduGeocoder,
    CST,
    CtripHotelSource,
    SourceError,
    normalize_lookup_name,
    now_iso,
    osrm_route,
    osrm_table,
)

GEO_CACHE_TTL = 30 * 24 * 3600
HOTEL_CACHE_TTL = 6 * 3600
PRICE_CACHE_TTL = 20 * 60
PRICE_LOOKUP_LIMIT = 80

PRICE_SOURCE_LABELS = {
    "qunar": "去哪儿",
    "ctrip": "携程",
    "trip": "Trip.com",
    "meituan": "美团",
    "fliggy": "飞猪",
}

SOURCE_LABELS = {
    "live": "携程实时列表",
    "cache": "携程列表 · 本地缓存",
    "stale_cache": "携程列表 · 旧缓存回退",
    "snapshot": "携程列表 · 内置快照",
}

HOTEL_SEARCH_LIMIT = 20
HOTEL_SEARCH_PREFILTER = 40
BAIDU_HOTEL_MAX_KM = 80
BAIDU_HOTEL_LIMIT = 12
MAX_VISIT_UNITS = 30
MAX_POINTS = 40
MIN_WEIGHT = 0.0
MAX_WEIGHT = 5.0
DEFAULT_WEIGHT = 1.0
SUPPORTED_CITY_NAMES = "、".join(city["name"] for city in CITIES.values())
CITY_NAME_PATTERN = "|".join(re.escape(city["name"]) for city in CITIES.values())
GENERIC_HOTEL_QUERIES = {
    "酒店", "宾馆", "旅馆", "民宿", "客栈", "住宿", "公寓", "饭店",
    *[city["name"] for city in CITIES.values()],
}
HOTEL_WORDS = ("酒店", "宾馆", "旅馆", "民宿", "客栈")
HOTEL_GENERIC_TOKENS = (
    "国际度假酒店", "度假酒店", "精品酒店", "大酒店", "酒店", "宾馆", "旅馆", "民宿", "客栈", "饭店", "公寓",
)
LEADING_CITY_NAMES = tuple(city["name"] for city in CITIES.values())
HUB_TYPE_LABELS = {"airport": "机场", "railway": "火车站"}
MATCH_LABELS = {
    "exact": "名称完全一致",
    "prefix": "名称前缀匹配",
    "contains": "名称包含",
    "query_contains": "名称相关",
    "similar": "名称相似",
}


def hotel_brand(value: str) -> str:
    """提取酒店品牌词：去掉括号内分店名、城市前缀和通用住宿词。"""
    raw = unicodedata.normalize("NFKC", str(value or "")).lower()
    raw = re.sub(r"[\(（\[【].*?[\)）\]】]", "", raw)
    text = normalize_lookup_name(raw)
    text = re.sub(r"^(中国)?(?:[\u4e00-\u9fff]{2,8}(?:省|自治区))?", "", text)
    text = re.sub(rf"^(?:(?:{CITY_NAME_PATTERN})市?)+", "", text)
    for token in HOTEL_GENERIC_TOKENS:
        text = text.replace(token, "")
    return text


def _leading_city(value: str) -> str:
    raw = unicodedata.normalize("NFKC", str(value or "")).lower()
    for city in LEADING_CITY_NAMES:
        if raw.startswith(city):
            return city
    return ""


def _branch_content(value: str) -> str:
    raw = unicodedata.normalize("NFKC", str(value or ""))
    match = re.search(r"[\(（\[【](.*?)[\)）\]】]", raw)
    return normalize_lookup_name(match.group(1)) if match else ""


def hotel_name_match(
    query: str,
    name: str,
    *,
    min_similarity: float = 0.65,
) -> tuple[int, str, float] | None:
    """比较用户输入的酒店名与候选酒店名，返回 (优先级, 匹配类型, 相似度)。

    完全一致 > 前缀 > 包含 > 反向包含 > 相似；返回 None 表示不像同一家酒店。
    """
    wanted = normalize_lookup_name(query)
    candidate = normalize_lookup_name(name)
    if len(wanted) < 2 or not candidate:
        return None
    if candidate == wanted:
        return 0, "exact", 1.0
    ratio = difflib.SequenceMatcher(None, wanted, candidate).ratio()
    if candidate.startswith(wanted):
        return 1, "prefix", ratio
    if wanted in candidate:
        return 2, "contains", ratio
    if candidate in wanted:
        return 3, "query_contains", ratio
    if ratio < min_similarity:
        return None
    # 相似结果必须是同一品牌（或主干词相近）、且不能把“成都”与“绵阳”的
    # 不同分店混为一谈；避免只因为“同一栋楼里另一家酒店”就被匹配进来。
    query_city, name_city = _leading_city(query), _leading_city(name)
    if query_city and name_city and query_city != name_city:
        return None
    query_branch, name_branch = _branch_content(query), _branch_content(name)
    if query_branch and name_branch and query_branch != name_branch:
        return None
    query_brand, name_brand = hotel_brand(query), hotel_brand(name)
    if not query_brand or not name_brand:
        return None
    brand_ok = (
        query_brand in name_brand
        or name_brand in query_brand
        or difflib.SequenceMatcher(None, query_brand, name_brand).ratio() >= 0.8
    )
    if not brand_ok:
        return None
    return 4, "similar", ratio


def looks_like_hotel(tag: str, name: str) -> bool:
    """判断百度地图候选是否为酒店类地点。"""
    tag = str(tag or "").strip()
    if tag:
        return any(word in tag for word in (*HOTEL_WORDS, "住宿"))
    return any(word in str(name or "") for word in HOTEL_WORDS)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(temp_path, path)


def _age_seconds(iso_value: str | None) -> float:
    if not iso_value:
        return float("inf")
    try:
        moment = datetime.fromisoformat(iso_value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=CST)
        return max(0.0, (datetime.now(CST) - moment.astimezone(CST)).total_seconds())
    except ValueError:
        return float("inf")


class HotelService:
    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.cache_dir = self.base_dir / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._geo_cache_path = self.cache_dir / "geocode.json"
        self._hotel_cache_path = self.cache_dir / "hotels.json"
        self._price_cache: dict[str, dict[str, Any]] = {}
        self._geo_cache = _read_json(self._geo_cache_path, {"entries": {}})
        self._hotel_cache = _read_json(self._hotel_cache_path, {"cities": {}})
        if not isinstance(self._geo_cache.get("entries"), dict):
            self._geo_cache = {"entries": {}}
        if not isinstance(self._hotel_cache.get("cities"), dict):
            self._hotel_cache = {"cities": {}}
        self._snapshot = _read_json(self.data_dir / "hotels_snapshot.json", {"cities": {}})
        self._sample = _read_json(self.data_dir / "sample_units.json", {"units": []})
        self._hubs = _read_json(self.data_dir / "transport_hubs.json", {"cities": {}})
        if not isinstance(self._hubs.get("cities"), dict):
            self._hubs = {"cities": {}}
        self.geocoder = BaiduGeocoder()
        self.ctrip = CtripHotelSource(self.data_dir / "ctrip_request_template.json")
        self.started_at = now_iso()
        self._default_pages = {
            key: int(city.get("default_pages") or 5)
            for key, city in CITIES.items()
        }

    # ------------------------------------------------------------------ public
    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "startedAt": self.started_at,
            "cities": [
                {"key": c["key"], "name": c["name"], "ctripId": c["ctrip_id"]}
                for c in CITIES.values()
            ],
            "snapshot": {
                "generatedAt": self._snapshot.get("generated_at"),
                "cities": {
                    key: len((value or {}).get("hotels") or [])
                    for key, value in (self._snapshot.get("cities") or {}).items()
                },
            },
            "hubs": {
                key: len(self._city_hubs(key))
                for key in CITIES
            },
            "dataNote": "排序依赖携程公开酒店评分/点评数与 OSRM 路网；均为辅助决策，不构成预订依据。",
        }

    def _city_hubs(self, city_key: str) -> list[dict[str, Any]]:
        city = CITIES.get(city_key)
        raw_list = (self._hubs.get("cities") or {}).get(city_key) or []
        if not city or not isinstance(raw_list, list):
            return []
        hubs: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            hub_id = str(raw.get("id") or "").strip()
            name = str(raw.get("name") or "").strip()
            hub_type = str(raw.get("type") or "").strip().lower()
            if not hub_id or not name or hub_type not in HUB_TYPE_LABELS or hub_id in seen:
                continue
            try:
                lat = float(raw["lat"])
                lng = float(raw["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (72 <= lng <= 138 and 0.8 <= lat <= 56):
                continue
            seen.add(hub_id)
            hubs.append(
                {
                    "id": hub_id,
                    "name": name,
                    "address": str(raw.get("address") or "").strip(),
                    "lat": round(lat, 6),
                    "lng": round(lng, 6),
                    "type": hub_type,
                    "typeLabel": HUB_TYPE_LABELS[hub_type],
                    "city": city_key,
                    "cityName": city["name"],
                }
            )
        return hubs

    def cities_payload(self) -> dict[str, Any]:
        cities: list[dict[str, Any]] = []
        for key, city in CITIES.items():
            cities.append(
                {
                    "key": key,
                    "name": city["name"],
                    "ctripId": city["ctrip_id"],
                    "baiduId": city["baidu_id"],
                    "center": dict(city["center"]),
                    "defaultPages": int(city.get("default_pages") or 5),
                    "color": city["color"],
                    "colorDeep": city["color_deep"],
                    "colorSoft": city["color_soft"],
                    "hubs": self._city_hubs(key),
                }
            )
        return {
            "defaultCity": "chengdu",
            "cities": cities,
            "hubsCheckedAt": self._hubs.get("checked_at"),
            "hubsNote": self._hubs.get("note"),
        }

    def sample_payload(self) -> dict[str, Any]:
        return {
            "units": self._sample.get("units") or [],
            "note": self._sample.get("note") or "成都、绵阳的演示单位，可直接替换。",
            "updatedAt": self._sample.get("updated_at"),
        }

    def geocode(self, query: str, city_key: str) -> dict[str, Any]:
        query = (query or "").strip()
        if not query:
            raise ValueError("请填写单位地址")
        city = CITIES.get(city_key)
        if not city:
            raise ValueError(f"暂不支持该城市（当前支持：{SUPPORTED_CITY_NAMES}）")
        search_query = query
        if city["name"] not in query:
            search_query = city["name"] + query
        cache_key = f"{city_key}|{search_query}"
        with self._lock:
            cached_entry = self._geo_cache["entries"].get(cache_key)
        cached_result = cached_entry.get("result") if isinstance(cached_entry, dict) else None
        cached_fresh = bool(
            isinstance(cached_result, dict)
            and cached_result.get("candidates")
            and _age_seconds(cached_entry.get("fetched_at")) < GEO_CACHE_TTL
        )
        if cached_fresh:
            result = dict(cached_result)
            result.update({"cached": True, "stale": False, "fetchedAt": cached_entry.get("fetched_at")})
            return result

        try:
            result = self.geocoder.geocode(search_query, city_key)
        except Exception as exc:
            if isinstance(cached_result, dict) and cached_result.get("candidates"):
                result = dict(cached_result)
                result.update(
                    {
                        "cached": True,
                        "stale": True,
                        "fetchedAt": cached_entry.get("fetched_at"),
                        "warning": f"定位服务暂时不可用，已使用本地缓存：{exc}",
                    }
                )
                return result
            if isinstance(exc, ValueError):
                raise
            raise SourceError(f"地址定位服务不可用：{exc}") from exc

        fetched_at = now_iso()
        result.update({"cached": False, "stale": False, "fetchedAt": fetched_at})
        if result.get("candidates"):
            with self._lock:
                self._geo_cache["entries"][cache_key] = {"fetched_at": fetched_at, "result": result}
                # 防止缓存无限增长；只保留最近 500 条。
                if len(self._geo_cache["entries"]) > 500:
                    ordered = sorted(
                        self._geo_cache["entries"].items(),
                        key=lambda pair: pair[1].get("fetched_at", ""),
                        reverse=True,
                    )[:500]
                    self._geo_cache["entries"] = dict(ordered)
                _write_json(self._geo_cache_path, self._geo_cache)
        return result

    def lookup_unit(self, query: str, city_key: str = "chengdu") -> dict[str, Any]:
        """按单位名称查找地址；有歧义时返回候选供二级界面选择。"""
        query = " ".join((query or "").split())
        if len(query) < 2:
            raise ValueError("请至少输入 2 个字的单位名称")
        if city_key not in CITIES:
            city_key = "chengdu"
        cache_key = f"lookup|{city_key}|{query}"
        with self._lock:
            cached_entry = self._geo_cache["entries"].get(cache_key)
        cached_result = cached_entry.get("result") if isinstance(cached_entry, dict) else None
        cached_fresh = bool(
            isinstance(cached_result, dict)
            and _age_seconds(cached_entry.get("fetched_at")) < GEO_CACHE_TTL
        )
        if cached_fresh:
            result = dict(cached_result)
            result.update({"cached": True, "stale": False, "fetchedAt": cached_entry.get("fetched_at")})
            return result

        try:
            result = self.geocoder.lookup_unit(query, city_key, only_preferred=True)
        except Exception as exc:
            if isinstance(cached_result, dict):
                result = dict(cached_result)
                result.update(
                    {
                        "cached": True,
                        "stale": True,
                        "fetchedAt": cached_entry.get("fetched_at"),
                        "warning": f"名称检索服务暂时不可用，已使用本地缓存：{exc}",
                    }
                )
                return result
            if isinstance(exc, ValueError):
                raise
            raise SourceError(f"单位名称检索服务不可用：{exc}") from exc

        fetched_at = now_iso()
        result.update({"cached": False, "stale": False, "fetchedAt": fetched_at})
        if result.get("candidates"):
            with self._lock:
                self._geo_cache["entries"][cache_key] = {"fetched_at": fetched_at, "result": result}
                if len(self._geo_cache["entries"]) > 500:
                    ordered = sorted(
                        self._geo_cache["entries"].items(),
                        key=lambda pair: pair[1].get("fetched_at", ""),
                        reverse=True,
                    )[:500]
                    self._geo_cache["entries"] = dict(ordered)
                _write_json(self._geo_cache_path, self._geo_cache)
        return result

    def search_hotel(
        self,
        query: str,
        units: list[dict[str, Any]],
        prefs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按用户输入的酒店名称查询到当前各参访单位的驾车距离。

        与推荐名单不同，这里不套用口碑门槛：先在当前参访单位所在城市的
        携程候选池中匹配酒店名称；如果没有完全同名的酒店，再补查百度地图
        酒店结果，避免候选池之外的酒店被漏掉。距离按城市分别计算，结果
        按酒店到本城各单位的加权单程距离合计（距离 × 节点权重）由近到远排序。
        """
        query = " ".join((query or "").split())
        normalized_query = normalize_lookup_name(query)
        if len(normalized_query) < 2:
            raise ValueError("请至少输入 2 个字的酒店名称")
        if normalized_query in GENERIC_HOTEL_QUERIES:
            raise ValueError("请输入更具体的酒店名称，例如“全季酒店(成都金融城双子塔店)”")

        raw_prefs = prefs or {}
        validated = self._parse_prefs(raw_prefs)
        cleaned_units = self._prepare_units(units)
        order = [key for key in CITIES if any(u["city"] == key for u in cleaned_units)]
        generated_at = now_iso()

        def run_city(city_key: str) -> dict[str, Any]:
            return self._search_city_hotels(city_key, query, cleaned_units, raw_prefs, validated)

        if len(order) > 1:
            with ThreadPoolExecutor(max_workers=min(2, len(order))) as pool:
                groups = list(pool.map(run_city, order))
        else:
            groups = [run_city(key) for key in order]

        return {
            "generatedAt": generated_at,
            "query": query,
            "prefs": {**validated, "pages": raw_prefs.get("pages")},
            "groups": groups,
            "meta": {
                "unitCount": sum(1 for item in cleaned_units if item.get("kind") != "hub"),
                "hubCount": sum(1 for item in cleaned_units if item.get("kind") == "hub"),
                "pointCount": len(cleaned_units),
                "cityCount": len(order),
                "resultLimit": HOTEL_SEARCH_LIMIT,
                "distanceBasis": "酒店到本城各参访单位及交通枢纽的加权单程驾车距离合计（单程距离 × 节点权重）；分别当日往返时总路程为加权合计的 2 倍。",
                "weightBasis": "排序分数 = Σ(单程距离 × 节点权重)；默认权重 1.0，权重 0 表示不计入。",
                "matchBasis": "先匹配当前参访城市携程候选池（不套用口碑门槛）；没有完全同名酒店时补充百度地图酒店检索。",
            },
        }

    def lookup_hotel_prices(
        self,
        hotels: list[dict[str, Any]],
        *,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """查询酒店今晚的公开房间参考价（1 间、1 晚、2 人入住口径）。

        价格来自百度地图酒店检索页中的公开 OTA 报价（当前实测为去哪儿）。
        百度地图的酒店价格未提供自定义日期/入住人数参数，因此这里固定查询
        系统当天入住、次日退房的“今晚”参考价；实际房型、入住人数、早餐与
        税费以预订页为准。
        """
        if not isinstance(hotels, list) or not hotels:
            raise ValueError("请提供要查询房价的酒店")
        if len(hotels) > PRICE_LOOKUP_LIMIT:
            raise ValueError(f"一次最多查询 {PRICE_LOOKUP_LIMIT} 家酒店的房价，请缩小名单后重试")
        today = datetime.now(CST).date()
        check_in = today.strftime("%Y-%m-%d")
        check_out = (today + timedelta(days=1)).strftime("%Y-%m-%d")
        date_key = today.strftime("%Y%m%d")

        requested_keys: dict[str, list[str]] = {}
        jobs: dict[str, tuple[str, str]] = {}
        for index, item in enumerate(hotels, start=1):
            if not isinstance(item, dict):
                raise ValueError("酒店格式不正确")
            city = city_by_name(str(item.get("city") or ""))
            if not city:
                raise ValueError(f"暂不支持该城市（当前支持：{SUPPORTED_CITY_NAMES}）")
            name = " ".join(str(item.get("name") or "").split())
            if len(normalize_lookup_name(name)) < 2:
                raise ValueError(f"第 {index} 家酒店缺少名称")
            key = str(item.get("key") or f"{city['key']}|{name}")
            if len(key) > 220:
                raise ValueError("酒店查询标识过长")
            cache_key = f"{city['key']}|{normalize_lookup_name(name)}|{date_key}"
            requested_keys.setdefault(cache_key, []).append(key)
            jobs.setdefault(cache_key, (city["key"], name))

        by_cache_key: dict[str, dict[str, Any]] = {}
        with self._lock:
            for cache_key in jobs:
                cached_entry = self._price_cache.get(cache_key)
                if (
                    not refresh
                    and isinstance(cached_entry, dict)
                    and _age_seconds(cached_entry.get("fetched_at")) < PRICE_CACHE_TTL
                ):
                    cached = dict(cached_entry.get("result") or {})
                    cached["cached"] = True
                    by_cache_key[cache_key] = cached

        missing = {cache_key: job for cache_key, job in jobs.items() if cache_key not in by_cache_key}
        if missing:
            def worker(pair: tuple[str, tuple[str, str]]) -> tuple[str, dict[str, Any]]:
                cache_key, (city_key, name) = pair
                try:
                    result = self._lookup_single_price(city_key, name, date_key, check_in, check_out)
                except Exception as exc:
                    result = {
                        "ok": False,
                        "error": f"房价查询失败：{exc}",
                        "name": name,
                        "city": city_key,
                        "checkIn": check_in,
                        "checkOut": check_out,
                        "adults": 2,
                        "rooms": 1,
                        "nights": 1,
                        "currency": "CNY",
                        "checkedAt": now_iso(),
                    }
                result["cached"] = False
                return cache_key, result

            with ThreadPoolExecutor(max_workers=min(6, len(missing))) as pool:
                for cache_key, result in pool.map(worker, list(missing.items())):
                    by_cache_key[cache_key] = result
                    if result.get("ok") and result.get("price") is not None:
                        with self._lock:
                            self._price_cache[cache_key] = {
                                "fetched_at": now_iso(),
                                "result": dict(result),
                            }
                            if len(self._price_cache) > 1200:
                                ordered = sorted(
                                    self._price_cache.items(),
                                    key=lambda pair: pair[1].get("fetched_at", ""),
                                    reverse=True,
                                )[:1000]
                                self._price_cache = dict(ordered)

        results: dict[str, dict[str, Any]] = {}
        for cache_key, keys in requested_keys.items():
            base = dict(by_cache_key.get(cache_key) or {})
            for key in keys:
                row = dict(base)
                row["key"] = key
                results[key] = row
        found = sum(1 for item in results.values() if item.get("ok") and item.get("price") is not None)
        return {
            "checkIn": check_in,
            "checkOut": check_out,
            "nights": 1,
            "adults": 2,
            "rooms": 1,
            "date": date_key,
            "currency": "CNY",
            "source": "百度地图 · 去哪儿等公开参考价",
            "basis": "1 间 1 晚公开最低参考价；2 人入住、含早与税费以预订页为准。",
            "generatedAt": now_iso(),
            "total": len(results),
            "found": found,
            "results": results,
        }

    def _lookup_single_price(
        self,
        city_key: str,
        name: str,
        date_key: str,
        check_in: str,
        check_out: str,
    ) -> dict[str, Any]:
        base: dict[str, Any] = {
            "ok": False,
            "name": name,
            "city": city_key,
            "checkIn": check_in,
            "checkOut": check_out,
            "adults": 2,
            "rooms": 1,
            "nights": 1,
            "currency": "CNY",
            "checkedAt": now_iso(),
        }
        candidates, baidu_error = self._search_baidu_hotels(name, city_key)
        if not candidates:
            base["error"] = f"房价服务暂时不可用：{baidu_error}" if baidu_error else "未能在百度地图找到这家酒店"
            return base
        matches: list[tuple[int, str, float, dict[str, Any]]] = []
        for candidate in candidates:
            match = hotel_name_match(name, str(candidate.get("name") or ""))
            if not match:
                continue
            matches.append((match[0], match[1], match[2], candidate))
        if not matches:
            base["error"] = "未找到名称匹配的酒店"
            return base
        matches.sort(key=lambda item: (item[0], -item[2]))
        best_tier = matches[0][0]
        if best_tier >= 4:
            base["error"] = "未找到名称足够匹配的酒店"
            return base
        for tier, match_type, match_score, candidate in matches:
            if tier != best_tier:
                break
            prices = candidate.get("priceDates")
            info = prices.get(date_key) if isinstance(prices, dict) else None
            if not isinstance(info, dict):
                continue
            try:
                amount = float(info.get("price"))
            except (TypeError, ValueError):
                continue
            if amount <= 0:
                continue
            source = str(candidate.get("priceSource") or "").lower()
            source_label = PRICE_SOURCE_LABELS.get(source, source or "OTA")
            result = dict(base)
            result.update(
                {
                    "ok": True,
                    "price": round(amount, 2),
                    "date": date_key,
                    "hotelName": str(candidate.get("name") or name),
                    "address": str(candidate.get("address") or ""),
                    "matchType": match_type,
                    "matchScore": round(float(match_score), 3),
                    "source": f"百度地图 · {source_label}参考价",
                    "priceSource": source,
                    "priceBookable": bool(candidate.get("priceBookable")),
                    "priceFullRoom": bool(candidate.get("priceFullRoom")),
                    "priceBookUrl": str(candidate.get("priceBookUrl") or ""),
                    "basis": "1 间 1 晚公开最低参考价；2 人入住、含早与税费以预订页为准。",
                }
            )
            return result
        base["error"] = "该酒店今晚暂无公开参考价"
        return base

    def search(self, units: list[dict[str, Any]], prefs: dict[str, Any] | None = None) -> dict[str, Any]:
        raw_prefs = prefs or {}
        validated = self._parse_prefs(raw_prefs)
        min_rating = validated["minRating"]
        min_reviews = validated["minReviews"]
        top_n = validated["topN"]
        refresh = validated["refresh"]
        cleaned_units = self._prepare_units(units)

        order = [key for key in CITIES if any(u["city"] == key for u in cleaned_units)]
        groups: list[dict[str, Any]] = []
        generated_at = now_iso()
        for city_key in order:
            city = CITIES[city_key]
            city_units = [u for u in cleaned_units if u["city"] == city_key]
            pages = int(prefs.get("pages") or self._default_pages.get(city_key, 5))
            group: dict[str, Any] = {
                "city": city_key,
                "cityName": city["name"],
                "units": city_units,
                "results": [],
                "topRoutes": [],
                "stats": None,
                "hotelSource": None,
                "error": None,
            }
            try:
                entry, source_type, source_error = self._get_hotels(city_key, pages, refresh)
                ranked = rank_hotels(
                    entry.get("hotels") or [],
                    city_units,
                    min_rating=min_rating,
                    min_reviews=min_reviews,
                    top_n=top_n,
                    route_fn=osrm_table,
                    # OSRM 的坐标总数上限为 100；交通枢纽也占一个点位。
                    prefilter_limit=max(1, min(70, 100 - len(city_units))),
                )
                group["results"] = ranked["ranked"]
                group["stats"] = ranked["stats"]
                group["topRoutes"] = self._fetch_top_routes(ranked["ranked"], city_units, ranked["stats"])
                group["hotelSource"] = {
                    "type": source_type,
                    "label": SOURCE_LABELS[source_type],
                    "fetchedAt": entry.get("fetched_at"),
                    "pagesOk": entry.get("pages_ok"),
                    "pagesRequested": entry.get("pages_requested"),
                    "partial": bool(entry.get("partial")),
                    "note": source_error,
                }
            except Exception as exc:
                group["error"] = str(exc)
            groups.append(group)

        return {
            "generatedAt": generated_at,
            "prefs": {
                "minRating": min_rating,
                "minReviews": min_reviews,
                "topN": top_n,
                "refresh": refresh,
            },
            "groups": groups,
            "meta": {
                "unitCount": sum(1 for item in cleaned_units if item.get("kind") != "hub"),
                "hubCount": sum(1 for item in cleaned_units if item.get("kind") == "hub"),
                "pointCount": len(cleaned_units),
                "cityCount": len(order),
                "distanceBasis": "酒店到各参访单位及交通枢纽的加权单程距离合计（单程距离 × 节点权重）；分别当日往返时排名不变。",
                "weightBasis": "排序分数 = Σ(单程距离 × 节点权重)；默认权重 1.0，权重 0 表示不计入。",
            },
        }

    def build_report(
        self,
        units: list[dict[str, Any]],
        prefs: dict[str, Any] | None = None,
        hotel_query: str | None = None,
    ) -> str:
        """生成包含地图页与推荐 Top 10 的自包含 HTML 行程酒店报告。"""
        report_prefs = dict(prefs or {})
        report_prefs["topN"] = REPORT_TOP_N
        search_result = self.search(units, report_prefs)
        query = " ".join((hotel_query or "").split())
        custom_result = None
        custom_error = None
        if query:
            try:
                custom_result = self.search_hotel(query, units, report_prefs)
            except Exception as exc:
                custom_error = str(exc)
        price_hotels: dict[str, dict[str, str]] = {}
        sources: list[dict[str, Any]] = list(search_result.get("groups") or [])
        if custom_result:
            sources.extend(custom_result.get("groups") or [])
        for group in sources:
            city_key = str(group.get("city") or "")
            for hotel in group.get("results") or []:
                name = str(hotel.get("name") or "").strip()
                if not city_key or not name:
                    continue
                key = f"{city_key}|{name}"
                price_hotels.setdefault(key, {"key": key, "name": name, "city": city_key})
        price_result = None
        if price_hotels:
            try:
                price_result = self.lookup_hotel_prices(list(price_hotels.values()))
            except Exception:
                price_result = None
        return render_report(
            search_result,
            custom_result,
            custom_error=custom_error,
            prices=price_result,
        )

    # ----------------------------------------------------------------- helpers
    def _parse_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        prefs = prefs or {}
        min_rating = float(prefs.get("minRating", 4.5))
        min_reviews = int(prefs.get("minReviews", 30))
        top_n = int(prefs.get("topN", 10))
        refresh = bool(prefs.get("refresh", False))
        if not 0 <= min_rating <= 5:
            raise ValueError("最低评分需在 0 到 5 之间")
        if not 0 <= min_reviews <= 100000:
            raise ValueError("最少点评数需在 0 到 100000 之间")
        if not 1 <= top_n <= 20:
            raise ValueError("展示数量需在 1 到 20 之间")
        return {
            "minRating": min_rating,
            "minReviews": min_reviews,
            "topN": top_n,
            "refresh": refresh,
        }

    def _prepare_units(self, units: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not isinstance(units, list) or not units:
            raise ValueError("请至少添加一家参访单位")
        if len(units) > MAX_POINTS:
            raise ValueError(f"一次最多比较 {MAX_VISIT_UNITS} 家参访单位，加上交通枢纽最多 {MAX_POINTS} 个点位")
        cleaned_units: list[dict[str, Any]] = []
        for idx, unit in enumerate(units, start=1):
            if not isinstance(unit, dict):
                raise ValueError("参访单位格式不正确")
            city = city_by_name(str(unit.get("city") or ""))
            if not city:
                raise ValueError(f"暂不支持该城市（当前支持：{SUPPORTED_CITY_NAMES}）")
            name = str(unit.get("name") or "").strip()
            address = str(unit.get("address") or "").strip()
            if not name:
                raise ValueError(f"第 {idx} 家单位缺少名称")
            try:
                lat = float(unit["lat"])
                lng = float(unit["lng"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"“{name}”尚未完成地址定位") from exc
            if not (72 <= lng <= 138 and 0.8 <= lat <= 56):
                raise ValueError(f"“{name}”的坐标超出支持范围")
            raw_weight = unit.get("weight", DEFAULT_WEIGHT)
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"“{name}”的权重不是有效数字") from exc
            if not math.isfinite(weight) or not (MIN_WEIGHT <= weight <= MAX_WEIGHT):
                raise ValueError(f"“{name}”的权重需在 {MIN_WEIGHT:g} 到 {MAX_WEIGHT:g} 之间")
            kind = "hub" if str(unit.get("kind") or "") == "hub" else "unit"
            cleaned: dict[str, Any] = {
                "id": str(unit.get("id") or f"unit-{idx}"),
                "name": name,
                "address": address,
                "city": city["key"],
                "cityName": city["name"],
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "kind": kind,
                "weight": round(weight, 2),
            }
            if kind == "hub":
                hub_type = str(unit.get("hubType") or "").strip().lower()
                if hub_type not in HUB_TYPE_LABELS:
                    raise ValueError(f"“{name}”的交通枢纽类型无效")
                cleaned["hubType"] = hub_type
                cleaned["hubTypeLabel"] = HUB_TYPE_LABELS[hub_type]
            cleaned_units.append(cleaned)
        visit_count = sum(1 for item in cleaned_units if item["kind"] != "hub")
        if visit_count > MAX_VISIT_UNITS:
            raise ValueError(f"一次最多比较 {MAX_VISIT_UNITS} 家参访单位，建议按城市或行程拆分")
        return cleaned_units

    def _search_city_hotels(
        self,
        city_key: str,
        query: str,
        units: list[dict[str, Any]],
        raw_prefs: dict[str, Any],
        prefs: dict[str, Any],
    ) -> dict[str, Any]:
        city = CITIES[city_key]
        city_units = [unit for unit in units if unit["city"] == city_key]
        group: dict[str, Any] = {
            "city": city_key,
            "cityName": city["name"],
            "units": city_units,
            "results": [],
            "stats": None,
            "hotelSource": None,
            "error": None,
        }

        pool_hotels: list[dict[str, Any]] = []
        pool_error: str | None = None
        entry: dict[str, Any] | None = None
        source_type = "snapshot"
        source_error: str | None = None
        pages = int(raw_prefs.get("pages") or self._default_pages.get(city_key, 5))
        try:
            entry, source_type, source_error = self._get_hotels(city_key, pages, prefs["refresh"])
            pool_hotels = entry.get("hotels") or []
        except Exception as exc:
            pool_error = str(exc)

        pool_matches: list[tuple[int, dict[str, Any]]] = []
        for hotel in pool_hotels:
            if not hotel.get("lat") or not hotel.get("lng"):
                continue
            match = hotel_name_match(query, str(hotel.get("name") or ""))
            if not match:
                continue
            row = dict(hotel)
            row["dataSource"] = "ctrip"
            row["dataSourceLabel"] = "携程候选池"
            row["matchType"] = match[1]
            row["matchLabel"] = MATCH_LABELS[match[1]]
            row["matchScore"] = round(match[2], 3)
            row["ratingMissing"] = False
            row["preferenceGap"] = self._preference_gap(row, prefs)
            pool_matches.append((match[0], row))
        pool_matches.sort(key=lambda pair: (pair[0], str(pair[1].get("name") or "")))
        pool_rows = [row for _, row in pool_matches]
        exact_found = any(tier == 0 for tier, _ in pool_matches)

        baidu_used = not exact_found
        baidu_error: str | None = None
        baidu_rows: list[dict[str, Any]] = []
        if baidu_used:
            try:
                candidates, baidu_error = self._search_baidu_hotels(query, city_key)
            except Exception as exc:
                candidates, baidu_error = [], f"百度地图酒店检索不可用：{exc}"
            for item in candidates:
                name = str(item.get("name") or "").strip()
                match = hotel_name_match(query, name)
                if not match:
                    continue
                lat = float(item["lat"])
                lng = float(item["lng"])
                address = str(item.get("address") or "").strip()
                baidu_rows.append(
                    {
                        "id": f"baidu-{city_key}-{round(lat * 100000)}-{round(lng * 100000)}",
                        "name": name,
                        "score": None,
                        "review_count": None,
                        "comment_label": "",
                        "address": address,
                        "zone": str(item.get("district") or ""),
                        "lat": round(lat, 6),
                        "lng": round(lng, 6),
                        "stars": None,
                        "is_ad": False,
                        "source": "baidu",
                        "url": "",
                        "tag": str(item.get("tag") or ""),
                        "dataSource": "baidu",
                        "dataSourceLabel": "百度地图检索",
                        "matchType": match[1],
                        "matchLabel": MATCH_LABELS[match[1]],
                        "matchScore": round(match[2], 3),
                        "ratingMissing": True,
                        "preferenceGap": None,
                    }
                )

        merged = list(pool_rows)
        seen_names = {normalize_lookup_name(str(row.get("name") or "")) for row in merged}
        baidu_kept = 0
        for row in baidu_rows:
            name_key = normalize_lookup_name(str(row.get("name") or ""))
            if name_key in seen_names:
                continue
            duplicate = any(
                haversine_km(
                    float(row["lat"]),
                    float(row["lng"]),
                    float(existing["lat"]),
                    float(existing["lng"]),
                ) < 0.25
                for existing in merged
            )
            if duplicate:
                continue
            merged.append(row)
            seen_names.add(name_key)
            baidu_kept += 1

        rows, route_source, prefiltered = self._custom_distance_rows(merged, city_units)
        candidate_count = len(merged)
        rows.sort(
            key=lambda row: (
                row["total_km"],
                -float(row.get("score") or 0),
                -int(row.get("review_count") or 0),
                str(row.get("name") or ""),
            )
        )
        if len(rows) > HOTEL_SEARCH_LIMIT:
            rows = rows[:HOTEL_SEARCH_LIMIT]
        for rank, row in enumerate(rows, start=1):
            row["rank"] = rank

        group["results"] = rows
        group["stats"] = {
            "candidate_count": candidate_count,
            "ranked_count": len(rows),
            "pool_total": len(pool_hotels),
            "pool_matched": len(pool_rows),
            "pool_exact": exact_found,
            "baidu_used": baidu_used,
            "baidu_matched": len(baidu_rows),
            "baidu_kept": baidu_kept,
            "route_source": route_source,
            "prefiltered": prefiltered,
            "prefilter_limit": HOTEL_SEARCH_PREFILTER,
            "limit": HOTEL_SEARCH_LIMIT,
            "pool_error": pool_error,
            "baidu_error": baidu_error,
        }
        if entry is not None:
            group["hotelSource"] = {
                "type": source_type,
                "label": SOURCE_LABELS.get(source_type, source_type),
                "fetchedAt": entry.get("fetched_at"),
                "pagesOk": entry.get("pages_ok"),
                "pagesRequested": entry.get("pages_requested"),
                "partial": bool(entry.get("partial")),
                "note": source_error,
            }
        if not rows and pool_error and baidu_used and baidu_error:
            group["error"] = f"携程候选池与百度地图酒店检索均不可用：{pool_error}；{baidu_error}"
        return group

    @staticmethod
    def _preference_gap(hotel: dict[str, Any], prefs: dict[str, Any]) -> str | None:
        """说明候选酒店为何未达到当前口碑门槛；达到门槛或没有评分时返回 None。"""
        if hotel.get("dataSource") != "ctrip":
            return None
        if hotel.get("score") in (None, ""):
            return None
        reason = review_decision(hotel, prefs["minRating"], prefs["minReviews"])
        if reason == "rating":
            return f"评分 {float(hotel['score']):.1f}，低于当前门槛 {prefs['minRating']:.1f}"
        if reason == "reviews":
            return f"点评数 {int(hotel.get('review_count') or 0)} 条，少于当前门槛 {prefs['minReviews']} 条"
        return None

    def _search_baidu_hotels(
        self,
        query: str,
        city_key: str,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """用百度地图公开检索页补查酒店候选，过滤非酒店与非本市结果。"""
        city = CITIES[city_key]
        terms = [query]
        if city["name"] not in query:
            terms.append(city["name"] + query)
        errors: list[str] = []
        succeeded = False
        for term in terms:
            try:
                raw_items = self.geocoder._search(term, city_key)
            except Exception as exc:
                errors.append(str(exc))
                continue
            succeeded = True
            rows: list[dict[str, Any]] = []
            seen: set[tuple[str, int, int]] = set()
            for item in raw_items:
                name = str(item.get("name") or "").strip()
                if not name or not looks_like_hotel(str(item.get("tag") or ""), name):
                    continue
                try:
                    lat = float(item["lat"])
                    lng = float(item["lng"])
                except (KeyError, TypeError, ValueError):
                    continue
                center = city["center"]
                distance = item.get("distanceToCityKm")
                if distance is None:
                    distance = haversine_km(lat, lng, center["lat"], center["lng"])
                if float(distance) > BAIDU_HOTEL_MAX_KM:
                    continue
                key = (normalize_lookup_name(name), round(lat * 1000), round(lng * 1000))
                if key in seen:
                    continue
                seen.add(key)
                row = dict(item)
                row.update({"lat": round(lat, 6), "lng": round(lng, 6), "name": name})
                rows.append(row)
                if len(rows) >= BAIDU_HOTEL_LIMIT:
                    break
            if rows:
                return rows, None
        if not succeeded and errors:
            return [], f"百度地图酒店检索不可用：{errors[0]}"
        return [], None

    def _custom_distance_rows(
        self,
        hotels: list[dict[str, Any]],
        units: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], str, bool]:
        """计算指定酒店到本城各单位的距离；候选过多时先按直线距离预筛。"""
        if not hotels:
            return [], "haversine", False
        selected = list(hotels)
        prefiltered = False
        if len(selected) > HOTEL_SEARCH_PREFILTER:
            selected.sort(
                key=lambda hotel: (
                    sum(
                        haversine_km(
                            float(hotel["lat"]),
                            float(hotel["lng"]),
                            float(unit["lat"]),
                            float(unit["lng"]),
                        )
                        * float(unit.get("weight", DEFAULT_WEIGHT))
                        for unit in units
                    ),
                    str(hotel.get("name") or ""),
                )
            )
            selected = selected[:HOTEL_SEARCH_PREFILTER]
            prefiltered = True

        origins = [(float(hotel["lat"]), float(hotel["lng"])) for hotel in selected]
        destinations = [(float(unit["lat"]), float(unit["lng"])) for unit in units]
        route_data: dict[str, Any] | None = None
        try:
            route_data = osrm_table(origins, destinations)
        except Exception:
            route_data = None
        if route_data:
            matrix = route_data.get("distances_km") or []
            valid = len(matrix) == len(selected) and all(
                isinstance(row, list)
                and len(row) == len(units)
                and all(isinstance(value, (int, float)) and value >= 0 for value in row)
                for row in matrix
            )
            if not valid:
                route_data = None
        route_source = "osrm" if route_data else "haversine"
        duration_matrix = (route_data or {}).get("durations_min") or []
        rows: list[dict[str, Any]] = []
        for index, hotel in enumerate(selected):
            if route_data:
                distances = [float(value) for value in route_data["distances_km"][index]]
            else:
                distances = [
                    haversine_km(
                        float(hotel["lat"]),
                        float(hotel["lng"]),
                        float(unit["lat"]),
                        float(unit["lng"]),
                    )
                    for unit in units
                ]
            raw_total_km = sum(distances)
            weighted_total_km = sum(
                distance * float(unit.get("weight", DEFAULT_WEIGHT))
                for distance, unit in zip(distances, units)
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
                    "routeSource": route_source,
                }
            )
            if route_data and len(duration_matrix) == len(selected):
                durations = [float(value) for value in duration_matrix[index]]
                row["durations_min"] = [round(value, 1) for value in durations]
                row["duration_min_total"] = round(sum(durations), 1)
                row["duration_min_max"] = round(max(durations), 1)
            else:
                row["durations_min"] = None
                row["duration_min_total"] = None
                row["duration_min_max"] = None
            rows.append(row)
        return rows, route_source, prefiltered

    def _fetch_top_routes(
        self,
        ranked: list[dict[str, Any]],
        units: list[dict[str, Any]],
        stats: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """为每城首选酒店获取到各单位的 OSRM 路线几何。

        该步骤只服务于地图绘制：超时或失败时返回空列表，不影响口碑筛选
        和基于距离矩阵的主排名。
        """
        if not ranked or stats.get("route_source") != "osrm":
            return []
        top = ranked[0]
        origin = (float(top["lat"]), float(top["lng"]))

        def fetch_one(unit: dict[str, Any]) -> dict[str, Any] | None:
            try:
                return osrm_route(
                    origin,
                    (float(unit["lat"]), float(unit["lng"])),
                    timeout=8,
                )
            except Exception:
                return None

        if len(units) == 1:
            routes = [fetch_one(units[0])]
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(units))) as pool:
                routes = list(pool.map(fetch_one, units))

        result: list[dict[str, Any]] = []
        for index, (unit, route) in enumerate(zip(units, routes)):
            if not isinstance(route, dict) or not route.get("geometry"):
                continue
            result.append(
                {
                    "unitIndex": index,
                    "unitId": unit["id"],
                    "unitName": unit["name"],
                    "distanceKm": round(float(route.get("distance_km") or 0), 2),
                    "durationMin": round(float(route.get("duration_min") or 0), 1),
                    "geometry": route["geometry"],
                }
            )
        return result

    def _get_hotels(
        self,
        city_key: str,
        pages: int,
        force_refresh: bool,
    ) -> tuple[dict[str, Any], str, str | None]:
        with self._lock:
            entry = self._hotel_cache["cities"].get(city_key)
        fresh = (
            isinstance(entry, dict)
            and entry.get("hotels")
            and _age_seconds(entry.get("fetched_at")) < HOTEL_CACHE_TTL
        )
        if fresh and not force_refresh:
            return entry, "cache", None

        live_error: Exception | None = None
        try:
            live = self.ctrip.fetch(CITIES[city_key], pages=pages)
            if not live.get("hotels"):
                raise SourceError("携程列表接口未返回酒店")
            with self._lock:
                self._hotel_cache["cities"][city_key] = live
                _write_json(self._hotel_cache_path, self._hotel_cache)
            return live, "live", None
        except Exception as exc:
            live_error = exc

        if isinstance(entry, dict) and entry.get("hotels"):
            return entry, "stale_cache", f"实时更新失败，已使用本地缓存：{live_error}"
        snapshot_entry = (self._snapshot.get("cities") or {}).get(city_key)
        if isinstance(snapshot_entry, dict) and snapshot_entry.get("hotels"):
            note = f"实时更新失败，已使用内置快照（数据截至 {snapshot_entry.get('fetched_at')}）：{live_error}"
            return snapshot_entry, "snapshot", note
        raise SourceError(f"无法获取酒店数据：{live_error}")

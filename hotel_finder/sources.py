"""外部数据源：百度地图地址定位、携程公开酒店列表、OSRM 驾车路网。

这些站点没有为本工具提供正式开放接口，因此代码只读取公开页面 / 列表接口
中正常展示的信息，并做了限速、缓存和失败回退。页面结构若发生变化，服务会
返回明确错误，而不会用编造的数据填充结果。
"""

from __future__ import annotations

import copy
import difflib
import gzip
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .geo import (
    CITIES,
    bd09_to_wgs84,
    bd09mc_to_bd09,
    distance_to_city_km,
    gcj02_to_wgs84,
    haversine_km,
)

CST = timezone(timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
CITY_NAME_PATTERN = "|".join(re.escape(city["name"]) for city in CITIES.values())


class SourceError(RuntimeError):
    """外部数据源不可用或返回结构异常。"""


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _decode_body(raw: bytes, encoding: str | None = None) -> str:
    if encoding:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            pass
    return raw.decode("utf-8-sig", errors="replace")


def http_request(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 25,
    retries: int = 2,
) -> str:
    """发送 GET / JSON POST，带轻量重试与 gzip 解码。"""
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    if headers:
        request_headers.update(headers)
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json;charset=UTF-8")

    last_error: Exception | None = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=data, headers=request_headers, method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                encoding = response.headers.get("Content-Encoding", "").lower()
                if encoding == "gzip":
                    raw = gzip.decompress(raw)
                elif encoding == "deflate":
                    raw = zlib.decompress(raw)
                return _decode_body(raw, response.headers.get_content_charset())
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:160]
            except Exception:
                pass
            last_error = SourceError(f"HTTP {exc.code}: {body or exc.reason}")
            if exc.code < 500 and exc.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
        if attempt < retries:
            time.sleep(0.55 * (attempt + 1))
    if isinstance(last_error, SourceError):
        raise last_error
    raise SourceError(f"网络请求失败：{last_error}") from last_error


def http_json(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 25,
    retries: int = 2,
) -> Any:
    text = http_request(url, payload=payload, headers=headers, timeout=timeout, retries=retries)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SourceError(f"接口返回的不是有效 JSON：{text[:120]}") from exc


# ---------------------------------------------------------------------------
# 百度地图移动检索页：地址 -> WGS84 坐标
# ---------------------------------------------------------------------------


def _baidu_result_items(html: str) -> list[dict[str, Any]]:
    """从移动检索页的 SSR 数据中取出地点列表。"""
    wrapper = html.rfind('"search_ext":')
    start = wrapper if wrapper >= 0 else 0
    match = re.search(r'"content"\s*:\s*\[', html[start:])
    if not match:
        return []
    index = start + match.end() - 1
    try:
        items, _ = json.JSONDecoder().raw_decode(html[index:])
    except json.JSONDecodeError:
        return []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def extract_baidu_hotel_price_info(item: dict[str, Any]) -> dict[str, Any]:
    """从百度地图酒店结果中提取“今晚”公开参考价信息（去哪儿等来源）。"""
    ext = item.get("ext")
    detail = ext.get("detail_info") if isinstance(ext, dict) else None
    if not isinstance(detail, dict):
        detail = {}
    hotel_price = detail.get("hotelprice")
    if not isinstance(hotel_price, dict):
        hotel_price = item.get("hotelprice") if isinstance(item.get("hotelprice"), dict) else {}
    raw_prices = hotel_price.get("pc_price")
    if not isinstance(raw_prices, dict):
        raw_prices = hotel_price.get("wise_price") if isinstance(hotel_price.get("wise_price"), dict) else {}
    prices: dict[str, dict[str, Any]] = {}
    for date_key, info in raw_prices.items():
        if not isinstance(info, dict):
            continue
        price = _parse_float(info.get("price"))
        if price is None or price <= 0:
            continue
        prices[str(date_key)] = {
            "price": price,
            "bookable": bool(info.get("bookable")),
            "fullroom": bool(info.get("fullroom")),
        }
    book_url = str(item.get("_hotelBookUrl") or "").strip()
    if book_url.startswith("/"):
        book_url = "https://map.baidu.com" + book_url
    elif book_url.startswith("http://map.baidu.com"):
        book_url = "https://" + book_url[len("http://"):]
    return {
        "priceDates": prices,
        "priceSource": str(detail.get("pc_price_src") or item.get("pc_price_src") or ""),
        "priceCurrency": "CNY",
        "priceBookable": bool(detail.get("pc_bookable") or item.get("pc_bookable")),
        "priceFullRoom": bool(detail.get("pc_fullroom") or item.get("pc_fullroom")),
        "priceBookUrl": book_url,
        "mapUid": str(item.get("uid") or ""),
    }


def _parse_bd09mc_pair(value: str) -> tuple[float, float] | None:
    if not value:
        return None
    part = value.split("|")[1] if "|" in value else value
    part = part.split(";")[0]
    try:
        x_text, y_text = part.split(",")
        return float(x_text), float(y_text)
    except (ValueError, IndexError):
        return None


def normalize_lookup_name(value: str) -> str:
    """单位名称比对用：统一全半角、大小写，去掉空白与常见标点。"""
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"[\s\(\)（）\[\]【】·•\-—–,，。.;；、/_]+", "", text)


def normalize_lookup_address(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"\s+", "", text)


def lookup_core_name(value: str) -> str:
    """提取用于判断“是不是同一家企业”的名称主干。

    去掉括号补充、行政区前缀与常见公司后缀；保留品牌词和业务词。例如：
    “四川九洲投资控股集团有限公司” -> “九洲投资控股”，
    “一汽-大众汽车有限公司成都分公司” -> “一汽大众汽车”。
    """
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = re.sub(r"[\(（\[【].*?[\)）\]】]", "", text)
    text = re.sub(r"^(中国|四川省?)", "", text)
    text = re.sub(r"^(?:[\u4e00-\u9fff]{2,8}(?:省|自治区))?", "", text)
    text = re.sub(rf"^(?:(?:{CITY_NAME_PATTERN})市?)+", "", text)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(
            rf"(有限责任公司|股份有限公司|有限公司|集团有限公司|集团|公司|(?:{CITY_NAME_PATTERN})分公司|分公司)$",
            "",
            text,
        )
    return normalize_lookup_name(text)


def lookup_category_rank(tag: str) -> int:
    tag = str(tag or "")
    if not tag:
        return 4
    if tag.startswith("公司企业"):
        parts = tag.split(";")
        return 0 if len(parts) > 1 and parts[1].strip() == "公司" else 1
    if tag.startswith("教育培训") or tag.startswith("科研") or "科研机构" in tag:
        return 2
    if tag.startswith(("购物", "房地产", "出入口", "美食", "休闲娱乐", "生活服务", "酒店")):
        return 5
    return 3


def lookup_common_prefix(first: str, second: str) -> int:
    length = 0
    for left, right in zip(first, second):
        if left != right:
            break
        length += 1
    return length if length >= 2 else 0


class BaiduGeocoder:
    """借助百度地图公开移动检索页进行地址定位（无需 API Key）。"""

    def __init__(self) -> None:
        self.source_name = "baidu"

    def _search(self, query: str, city_key: str) -> list[dict[str, Any]]:
        city = CITIES[city_key]
        url = (
            "https://map.baidu.com/mobile/webapp/search/search/qt=s&wd="
            + urllib.parse.quote(query)
            + "&c="
            + str(city["baidu_id"])
        )
        html = http_request(
            url,
            headers={"Referer": "https://map.baidu.com/"},
            timeout=22,
            retries=1,
        )
        raw_items = _baidu_result_items(html)
        candidates: list[dict[str, Any]] = []
        seen: set[tuple[str, int, int]] = set()
        for item in raw_items:
            coord = _parse_bd09mc_pair(str(item.get("geo") or ""))
            if coord is None:
                try:
                    coord = (float(item.get("x")), float(item.get("y")))
                except (TypeError, ValueError):
                    coord = None
            if coord is None:
                continue
            bd_lng, bd_lat = bd09mc_to_bd09(coord[0], coord[1])
            lng, lat = bd09_to_wgs84(bd_lng, bd_lat)
            name = str(item.get("name") or "").strip()
            address = str(item.get("addr") or item.get("addr_norm") or "").strip()
            if not name or not (72 <= lng <= 138 and 0.8 <= lat <= 56):
                continue
            key = (name, round(lat * 1000), round(lng * 1000))
            if key in seen:
                continue
            seen.add(key)
            candidate = {
                "name": name,
                "address": address,
                "district": str(item.get("area_name") or item.get("area") or ""),
                "cityName": city["name"],
                "city": city_key,
                "tag": str(item.get("std_tag") or ""),
                "precise": bool(item.get("precise") == 1 or item.get("acc_flag") == 1),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "distanceToCityKm": round(distance_to_city_km(city, lat, lng), 1),
            }
            candidate.update(extract_baidu_hotel_price_info(item))
            candidates.append(candidate)
        return candidates

    def geocode(self, query: str, city_key: str) -> dict[str, Any]:
        if city_key not in CITIES:
            raise ValueError("暂不支持该城市")
        query = re.sub(r"\s+", " ", (query or "")).strip()
        if len(query) < 2:
            raise ValueError("地址太短，请填写更完整的地址")
        city = CITIES[city_key]

        # 先按用户原输入检索；无结果时去掉省 / 市前缀再试一次。
        variants = [query]
        stripped = re.sub(r"^(中国|四川省?)", "", query)
        stripped = re.sub(r"^(?:[\u4e00-\u9fff]{2,8}(?:省|自治区))?", "", stripped)
        stripped = re.sub(rf"^(?:(?:{CITY_NAME_PATTERN})市?)+", "", stripped).strip()
        if stripped and stripped != query and len(stripped) >= 2:
            variants.append(stripped)

        for variant in variants:
            candidates = self._search(variant, city_key)
            if not candidates:
                continue
            nearby = [c for c in candidates if c["distanceToCityKm"] <= 80]
            chosen = nearby or candidates
            # 同一地点的重复名称按坐标去重，保留百度原始相关度顺序。
            return {
                "candidates": chosen[:8],
                "query": query,
                "matchedQuery": variant,
                "source": self.source_name,
            }
        return {
            "candidates": [],
            "query": query,
            "matchedQuery": query,
            "source": self.source_name,
        }

    def lookup_unit(
        self,
        query: str,
        preferred_city: str = "chengdu",
        *,
        only_preferred: bool = False,
    ) -> dict[str, Any]:
        """按单位名称在已配置城市中查找地址。

        ``only_preferred`` 为真时只检索指定城市（当前页面采用单城市视图），
        否则沿用跨城检索并交替返回各城候选。只有“名称完全一致、长度足够、
        且对应唯一地址”时才自动回填；其余情况交给二级地址选择界面。
        """
        if preferred_city not in CITIES:
            preferred_city = "chengdu"
        city_scope = (
            [(preferred_city, CITIES[preferred_city])]
            if only_preferred
            else list(CITIES.items())
        )
        query = re.sub(r"\s+", " ", (query or "")).strip()
        normalized_query = normalize_lookup_name(query)
        if len(normalized_query) < 2:
            raise ValueError("单位名称太短，请至少输入 2 个字")

        # 百度移动检索对部分公司名不严格使用 c 参数；追加城市名能显著提高
        # 非全称检索时的本地命中率。查询已带任一城市名时不再重复追加。
        has_city_name = any(city["name"] in query for city in CITIES.values())
        # “长虹”“京东方”这类短品牌名加上“集团”再配合城市检索，通常能找到
        # 真正的集团总部或主要生产主体，避免候选里只有门店和住宅区。
        brand_like = (
            len(normalized_query) <= 4
            and not any(
                token in query
                for token in ("公司", "集团", "厂", "学校", "医院", "园区", "大学", "研究院", "银行", "酒店", "中心")
            )
        )
        tasks: list[tuple[str, str]] = []
        for city_key, city in city_scope:
            tasks.append((query, city_key))
            if not has_city_name:
                tasks.append((city["name"] + query, city_key))
                if brand_like:
                    tasks.append((city["name"] + query + "集团", city_key))

        errors: list[Exception] = []
        result_sets: list[list[dict[str, Any]]] = []
        with ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
            futures = [pool.submit(self._search, term, city_key) for term, city_key in tasks]
            for future in futures:
                try:
                    result_sets.append(future.result())
                except Exception as exc:
                    errors.append(exc)
        if errors and not result_sets:
            raise SourceError(f"单位名称检索失败：{errors[0]}")

        query_core = lookup_core_name(query)
        kept: list[dict[str, Any]] = []
        seen: set[tuple[str, int, int]] = set()
        for candidates in result_sets:
            for raw in candidates:
                address = str(raw.get("address") or "").strip()
                if not address:
                    continue
                lat = float(raw["lat"])
                lng = float(raw["lng"])
                city_distances = {
                    key: distance_to_city_km(city, lat, lng)
                    for key, city in city_scope
                }
                nearest_city = min(city_distances, key=city_distances.get)
                if city_distances[nearest_city] > 80:
                    # 百度有时会返回其他地市的结果（如“长虹”返回凉山门店）。
                    continue
                candidate = dict(raw)
                candidate["city"] = nearest_city
                candidate["cityName"] = CITIES[nearest_city]["name"]
                candidate["distanceToCityKm"] = round(city_distances[nearest_city], 1)
                candidate["address"] = address

                name_norm = normalize_lookup_name(candidate["name"])
                if name_norm == normalized_query:
                    match_type, tier = "exact", 0
                elif name_norm.startswith(normalized_query):
                    match_type, tier = "prefix", 1
                elif normalized_query in name_norm:
                    match_type, tier = "contains", 2
                elif name_norm and name_norm in normalized_query:
                    match_type, tier = "query_contains", 3
                else:
                    match_type, tier = "similar", 4
                similarity = difflib.SequenceMatcher(None, normalized_query, name_norm).ratio()
                category_rank = lookup_category_rank(candidate.get("tag") or "")
                lcp = lookup_common_prefix(query_core, lookup_core_name(candidate["name"]))
                # 相似结果默认要够像；但如果名称主干共享品牌词（如“九洲…”、
                # “一汽大众…”）且属于公司/机构，可适当放宽，避免漏掉正确主体。
                if (
                    match_type == "similar"
                    and similarity < 0.5
                    and not (lcp >= 2 and category_rank <= 3)
                ):
                    continue
                dedupe_key = (name_norm, round(lat * 10000), round(lng * 10000))
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                candidate["matchType"] = match_type
                candidate["_tier"] = tier
                candidate["_similarity"] = similarity
                candidate["_category"] = category_rank
                candidate["_lcp"] = lcp
                candidate["_order"] = len(kept)
                kept.append(candidate)

        exact = [candidate for candidate in kept if candidate["matchType"] == "exact"]
        if exact and len(normalized_query) >= 4:
            distinct_addresses = {
                (candidate["city"], normalize_lookup_address(candidate["address"]))
                for candidate in exact
            }
            if len(distinct_addresses) == 1:
                exact.sort(
                    key=lambda candidate: (
                        0 if candidate["city"] == preferred_city else 1,
                        0 if candidate.get("precise") else 1,
                        candidate["_order"],
                    )
                )
                picked = self._public_lookup_candidate(exact[0])
                return {
                    "query": query,
                    "candidates": [picked],
                    "autoPick": picked,
                    "ambiguous": False,
                    "total": len(exact),
                    "source": self.source_name,
                }

        # 当存在真正的公司/机构时，不把门店、住宅区和出入口优先推到用户面前。
        if any(candidate["_category"] <= 3 for candidate in kept):
            preferred = [candidate for candidate in kept if candidate["_category"] <= 4]
            if preferred:
                kept = preferred
        else:
            # 没有任何可信公司/机构时，纯相似的门店、茶座等不应被当作匹配结果。
            kept = [
                candidate
                for candidate in kept
                if candidate["_category"] <= 3 or candidate["matchType"] != "similar"
            ]

        if not kept:
            return {
                "query": query,
                "candidates": [],
                "autoPick": None,
                "ambiguous": False,
                "total": 0,
                "source": self.source_name,
            }

        buckets: dict[str, list[dict[str, Any]]] = {key: [] for key, _city in city_scope}
        for candidate in kept:
            buckets[candidate["city"]].append(candidate)
        for bucket in buckets.values():
            bucket.sort(
                key=lambda candidate: (
                    -candidate["_lcp"],
                    candidate["_category"],
                    candidate["_tier"],
                    -candidate["_similarity"],
                    candidate["_order"],
                )
            )

        # 跨城检索时各城市交替取候选，避免一城的多个结果把另一城挤出列表。
        pool: list[dict[str, Any]] = []
        city_order = [preferred_city] + [key for key, _city in city_scope if key != preferred_city]
        while len(pool) < 10:
            added = False
            for key in city_order:
                if buckets[key]:
                    pool.append(buckets[key].pop(0))
                    added = True
                    if len(pool) >= 10:
                        break
            if not added:
                break

        return {
            "query": query,
            "candidates": [self._public_lookup_candidate(candidate) for candidate in pool],
            "autoPick": None,
            "ambiguous": True,
            "total": len(kept),
            "source": self.source_name,
        }

    @staticmethod
    def _public_lookup_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in candidate.items()
            if not key.startswith("_")
        }


# ---------------------------------------------------------------------------
# 携程公开酒店列表
# ---------------------------------------------------------------------------


def _parse_float(value: Any) -> float | None:
    try:
        if value is None or value == "" or value == "--":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_int(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"\D", "", str(value or ""))
    return int(digits) if digits else 0


def _extract_flight(html: str) -> str:
    chunks: list[str] = []
    for match in re.finditer(r"self\.__next_f\.push\(", html):
        try:
            value, _ = json.JSONDecoder().raw_decode(html[match.end() :])
        except json.JSONDecodeError:
            continue
        if isinstance(value, list) and len(value) >= 2 and value[0] == 1 and isinstance(value[1], str):
            chunks.append(value[1])
    return "".join(chunks)


def _extract_json_after(flight: str, key: str) -> Any:
    needle = '"' + key + '":'
    index = flight.find(needle)
    if index < 0:
        raise SourceError(f"携程页面中缺少 {key}")
    try:
        value, _ = json.JSONDecoder().raw_decode(flight[index + len(needle) :])
    except json.JSONDecodeError as exc:
        raise SourceError(f"无法解析携程 {key}") from exc
    return value


def ctrip_coordinate_to_wgs84(position: dict[str, Any]) -> tuple[float, float] | None:
    coordinates = position.get("mapCoordinate") or []
    for coord in coordinates:
        if not isinstance(coord, dict):
            continue
        try:
            lat = float(coord.get("latitude"))
            lng = float(coord.get("longitude"))
        except (TypeError, ValueError):
            continue
        kind = str(coord.get("gcoordType") or "BD09").upper()
        if kind == "WGS84":
            return lat, lng
        if kind == "GCJ02":
            w_lng, w_lat = gcj02_to_wgs84(lng, lat)
            return w_lat, w_lng
        w_lng, w_lat = bd09_to_wgs84(lng, lat)
        return w_lat, w_lng
    return None


def normalize_ctrip_hotel(item: dict[str, Any]) -> dict[str, Any] | None:
    info = item.get("hotelInfo") or {}
    summary = info.get("summary") or {}
    hotel_id = str(summary.get("hotelId") or "").strip()
    name = str((info.get("nameInfo") or {}).get("name") or "").strip()
    if not hotel_id or not name:
        return None
    position = info.get("positionInfo") or {}
    coord = ctrip_coordinate_to_wgs84(position)
    if coord is None:
        return None
    comment = info.get("commentInfo") or {}
    star_info = info.get("hotelStar") or {}
    star = star_info.get("star")
    try:
        star_value = int(star) if star not in (None, "") else None
    except (TypeError, ValueError):
        star_value = None
    zone_names = position.get("zoneNames") or []
    source_city_id = position.get("cityId")
    detail_url = f"https://hotels.ctrip.com/hotels/detail/?hotelId={urllib.parse.quote(hotel_id)}"
    if source_city_id is not None:
        detail_url += f"&cityId={urllib.parse.quote(str(source_city_id))}"
    return {
        "id": hotel_id,
        "name": name,
        "score": _parse_float(comment.get("commentScore")),
        "review_count": _parse_int(comment.get("commenterNumber")),
        "comment_label": str(comment.get("commentDescription") or ""),
        "address": str(position.get("address") or "").strip(),
        "zone": " / ".join(str(z) for z in zone_names if z),
        "lat": round(coord[0], 6),
        "lng": round(coord[1], 6),
        "stars": star_value,
        "is_ad": bool((info.get("advertiseInfo") or {}).get("isAdHotel")),
        "source": "ctrip",
        "url": detail_url,
    }


class CtripHotelSource:
    """读取携程城市酒店列表的公开 JSON 接口。"""

    API_URL = "https://m.ctrip.com/restapi/soa2/34951/fetchHotelList"
    PAGE_URL = "https://hotels.ctrip.com/hotels/list"

    def __init__(self, template_path: Path) -> None:
        self.template_path = Path(template_path)
        self._template: dict[str, Any] | None = None
        self._load_template()

    def _load_template(self) -> None:
        try:
            data = json.loads(self.template_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "paging" in data and "head" in data:
                self._template = data
        except (OSError, json.JSONDecodeError):
            self._template = None

    def _refresh_template(self, city: dict[str, Any]) -> None:
        """页面结构更新后，从公开列表页重新读取请求骨架。"""
        url = f"{self.PAGE_URL}?city={city['ctrip_id']}"
        html = http_request(url, timeout=30, retries=1)
        flight = _extract_flight(html)
        template = _extract_json_after(flight, "initListRequest")
        if not isinstance(template, dict) or "paging" not in template or "head" not in template:
            raise SourceError("携程列表页未返回可用的请求骨架")
        self._template = template

    def _build_payload(
        self,
        city: dict[str, Any],
        page_index: int,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if self._template is None:
            self._refresh_template(city)
        if self._template is None:
            raise SourceError("携程请求模板不可用")
        payload = copy.deepcopy(self._template)
        today = datetime.now(CST).date()
        checkin = today.strftime("%Y%m%d")
        checkout = (today + timedelta(days=1)).strftime("%Y%m%d")
        destination = payload.setdefault("destination", {})
        geo = destination.setdefault("geo", {})
        geo["cityId"] = city["ctrip_id"]
        geo.setdefault("countryId", 1)
        date_info = payload.setdefault("date", {}).setdefault("dateInfo", {})
        date_info["checkInDate"] = checkin
        date_info["checkOutDate"] = checkout
        payload.setdefault("paging", {})["pageIndex"] = int(page_index)
        payload["paging"]["pageSize"] = int(page_size)
        head = payload.setdefault("head", {})
        head["isSSR"] = True
        extensions = head.setdefault("extension", [])
        wanted = {"cityId": str(city["ctrip_id"]), "checkIn": "", "checkOut": ""}
        for extension in extensions:
            if isinstance(extension, dict) and extension.get("name") in wanted:
                extension["value"] = wanted[extension["name"]]
        return payload

    def _request_page(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Origin": "https://hotels.ctrip.com",
            "Referer": f"{self.PAGE_URL}?city={payload['destination']['geo']['cityId']}",
        }
        data = http_json(self.API_URL, payload=payload, headers=headers, timeout=28, retries=1)
        if not isinstance(data, dict):
            raise SourceError("携程接口返回格式异常")
        response_status = data.get("ResponseStatus") or {}
        errors = response_status.get("Errors") or []
        if errors:
            raise SourceError(f"携程接口返回错误：{errors[:1]}")
        return data

    def fetch(self, city: dict[str, Any], pages: int = 8) -> dict[str, Any]:
        pages = max(1, min(int(pages), 15))
        fetched_at = now_iso()
        hotels: dict[str, dict[str, Any]] = {}
        pages_ok = 0
        errors: list[str] = []
        consecutive_empty = 0
        refreshed = False
        for page in range(1, pages + 1):
            try:
                payload = self._build_payload(city, page)
                data = self._request_page(payload)
                page_hotels = (data.get("data") or {}).get("hotelList") or []
                if not page_hotels and page == 1 and not refreshed:
                    self._refresh_template(city)
                    refreshed = True
                    payload = self._build_payload(city, page)
                    data = self._request_page(payload)
                    page_hotels = (data.get("data") or {}).get("hotelList") or []
                if not page_hotels:
                    break
                pages_ok += 1
                new_count = 0
                for item in page_hotels:
                    normalized = normalize_ctrip_hotel(item)
                    if normalized and normalized["id"] not in hotels:
                        hotels[normalized["id"]] = normalized
                        new_count += 1
                if new_count == 0:
                    consecutive_empty += 1
                    if consecutive_empty >= 2:
                        break
                else:
                    consecutive_empty = 0
                if page < pages:
                    time.sleep(0.18)
            except Exception as exc:  # 保留已成功的页面，避免整城失败
                errors.append(f"第 {page} 页：{exc}")
                if page == 1:
                    break
                continue
        return {
            "hotels": list(hotels.values()),
            "fetched_at": fetched_at,
            "pages_requested": pages,
            "pages_ok": pages_ok,
            "partial": bool(errors) or pages_ok < pages,
            "errors": errors[:3],
            "source": "ctrip",
        }


# ---------------------------------------------------------------------------
# OSRM 公共路网
# ---------------------------------------------------------------------------


def osrm_table(
    origins: list[tuple[float, float]],
    destinations: list[tuple[float, float]],
    *,
    timeout: float = 25,
) -> dict[str, Any] | None:
    """返回 origins × destinations 的驾车距离（公里）与耗时（分钟）。"""
    if not origins or not destinations:
        return None
    if len(origins) + len(destinations) > 100:
        return None
    coords = origins + destinations
    coord_text = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in coords)
    sources = ";".join(str(i) for i in range(len(origins)))
    dest_start = len(origins)
    destinations_param = ";".join(str(dest_start + i) for i in range(len(destinations)))
    url = (
        "https://router.project-osrm.org/table/v1/driving/"
        + coord_text
        + "?annotations=distance,duration&sources="
        + sources
        + "&destinations="
        + destinations_param
    )
    try:
        data = http_json(url, timeout=timeout, retries=1)
    except SourceError:
        return None
    if not isinstance(data, dict) or data.get("code") != "Ok":
        return None
    distances = data.get("distances")
    durations = data.get("durations")
    if not isinstance(distances, list) or len(distances) != len(origins):
        return None
    distance_km: list[list[float]] = []
    for row in distances:
        if not isinstance(row, list) or len(row) != len(destinations):
            return None
        if any(not isinstance(value, (int, float)) or value < 0 for value in row):
            return None
        distance_km.append([float(value) / 1000.0 for value in row])
    duration_min: list[list[float]] | None = None
    if isinstance(durations, list) and len(durations) == len(origins):
        valid_duration = True
        temp: list[list[float]] = []
        for row in durations:
            if not isinstance(row, list) or len(row) != len(destinations):
                valid_duration = False
                break
            if any(not isinstance(value, (int, float)) or value < 0 or value > 1e7 for value in row):
                valid_duration = False
                break
            temp.append([float(value) / 60.0 for value in row])
        if valid_duration:
            duration_min = temp
    return {
        "source": "osrm",
        "distances_km": distance_km,
        "durations_min": duration_min,
    }


def osrm_route(
    origin: tuple[float, float],
    destination: tuple[float, float],
    *,
    timeout: float = 12,
) -> dict[str, Any] | None:
    """获取两点之间的 OSRM 驾车路线几何（WGS84，[lat, lng] 点列）。

    几何用于地图可视化；它是增强信息，失败时返回 None，不影响主排名。
    """
    if not origin or not destination:
        return None
    origin_lat, origin_lng = origin
    dest_lat, dest_lng = destination
    if not (72 <= origin_lng <= 138 and 72 <= dest_lng <= 138):
        return None
    if not (0.8 <= origin_lat <= 56 and 0.8 <= dest_lat <= 56):
        return None
    url = (
        "https://router.project-osrm.org/route/v1/driving/"
        + f"{origin_lng:.6f},{origin_lat:.6f};{dest_lng:.6f},{dest_lat:.6f}"
        + "?overview=simplified&geometries=geojson&steps=false&alternatives=false"
    )
    try:
        data = http_json(url, timeout=timeout, retries=0)
    except SourceError:
        return None
    if not isinstance(data, dict) or data.get("code") != "Ok":
        return None
    routes = data.get("routes")
    if not isinstance(routes, list) or not routes:
        return None
    route = routes[0]
    if not isinstance(route, dict):
        return None
    geometry = (route.get("geometry") or {}).get("coordinates")
    if not isinstance(geometry, list) or len(geometry) < 2:
        return None
    points: list[list[float]] = []
    for pair in geometry:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        try:
            lng = float(pair[0])
            lat = float(pair[1])
        except (TypeError, ValueError):
            continue
        if not (72 <= lng <= 138 and 0.8 <= lat <= 56):
            continue
        points.append([round(lat, 6), round(lng, 6)])
    if len(points) < 2:
        return None
    distance = _parse_float(route.get("distance"))
    duration = _parse_float(route.get("duration"))
    return {
        "distance_km": round(distance / 1000.0, 3) if distance is not None else None,
        "duration_min": round(duration / 60.0, 2) if duration is not None else None,
        "geometry": points,
    }

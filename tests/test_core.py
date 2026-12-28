from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hotel_finder.geo import bd09_to_wgs84, bd09mc_to_bd09, haversine_km
from hotel_finder.ranking import rank_hotels, review_decision
from hotel_finder.report import REPORT_TOP_N, render_report
from hotel_finder.service import HotelService, hotel_name_match, looks_like_hotel
from hotel_finder.sources import (
    BaiduGeocoder,
    CST,
    _baidu_result_items,
    extract_baidu_hotel_price_info,
    lookup_core_name,
    normalize_ctrip_hotel,
)


def unit(uid: str, lat: float, lng: float, name: str | None = None) -> dict:
    return {
        "id": uid,
        "name": name or uid,
        "city": "chengdu",
        "lat": lat,
        "lng": lng,
    }


def hotel(hid: str, score: float | None, reviews: int | None, lat: float, lng: float) -> dict:
    return {
        "id": hid,
        "name": f"酒店 {hid}",
        "score": score,
        "review_count": reviews,
        "lat": lat,
        "lng": lng,
        "address": "测试地址",
        "url": "https://hotels.ctrip.com/",
    }


class CoordinateTests(unittest.TestCase):
    def test_baidu_mercator_to_wgs84_matches_reference(self) -> None:
        bd_lng, bd_lat = bd09mc_to_bd09(11585415.45, 3567133.88)
        self.assertAlmostEqual(bd_lng, 104.0724253213673, places=6)
        self.assertAlmostEqual(bd_lat, 30.663502509751666, places=6)
        w_lng, w_lat = bd09_to_wgs84(bd_lng, bd_lat)
        self.assertAlmostEqual(w_lng, 104.06343925324522, places=6)
        self.assertAlmostEqual(w_lat, 30.659859750348822, places=6)

    def test_haversine_chengdu_mianyang(self) -> None:
        distance = haversine_km(30.6574, 104.0659, 31.4696, 104.7450)
        self.assertTrue(100 < distance < 120, distance)


class BaiduParserTests(unittest.TestCase):
    def test_direct_address_geocode_item_is_parsed(self) -> None:
        payload = {
            "search_ext": [{"wd": "成都市青羊区黄田坝纬一路88号"}],
            "content": [
                {
                    "addr": "青羊区",
                    "geo": "1|11574197.00,3572567.00;11574197.00,3572567.00|11574197.00,3572567.00;",
                    "name": "纬一路88号",
                    "precise": 0,
                    "x": 1157419700,
                    "y": 357256700,
                }
            ],
        }
        html = "<script>window.__X=" + json.dumps(payload, ensure_ascii=True) + ";</script>"
        items = _baidu_result_items(html)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "纬一路88号")
        self.assertIn("11574197.00", items[0]["geo"])

    def test_list_item_without_search_ext_still_parses(self) -> None:
        html = 'xx"content":[{"acc_flag":1,"name":"天府广场","geo":"1|11585415.45,3567133.88;11585415.45,3567133.88|11585415.45,3567133.88;"}]yy'
        items = _baidu_result_items(html)
        self.assertEqual(items[0]["name"], "天府广场")


class CtripNormalizeTests(unittest.TestCase):
    def test_normalize_reads_score_review_count_and_converts_bd09(self) -> None:
        raw = {
            "hotelInfo": {
                "summary": {"hotelId": "2134816"},
                "nameInfo": {"name": "测试酒店"},
                "advertiseInfo": {"isAdHotel": True},
                "commentInfo": {"commentScore": "4.6", "commenterNumber": "1,390条点评"},
                "positionInfo": {
                    "cityId": 28,
                    "address": "成都市测试路1号",
                    "zoneNames": ["测试商圈"],
                    "mapCoordinate": [
                        {
                            "coordinateType": 3,
                            "latitude": "30.630308374072328",
                            "longitude": "104.03797923979526",
                            "gcoordType": "BD09",
                        }
                    ],
                },
                "hotelStar": {"star": 5},
            }
        }
        normalized = normalize_ctrip_hotel(raw)
        self.assertIsNotNone(normalized)
        assert normalized is not None
        self.assertEqual(normalized["id"], "2134816")
        self.assertEqual(normalized["score"], 4.6)
        self.assertEqual(normalized["review_count"], 1390)
        self.assertEqual(normalized["zone"], "测试商圈")
        self.assertTrue(normalized["is_ad"])
        self.assertTrue(28 <= normalized["lat"] <= 31)
        self.assertTrue(103 <= normalized["lng"] <= 105)
        self.assertIn("hotelId=2134816", normalized["url"])


def lookup_candidate(name: str, address: str, tag: str, lat: float, lng: float) -> dict:
    return {
        "name": name,
        "address": address,
        "district": "",
        "cityName": "",
        "city": "",
        "tag": tag,
        "precise": True,
        "lat": lat,
        "lng": lng,
        "distanceToCityKm": 0,
    }


class NameLookupTests(unittest.TestCase):
    def test_lookup_core_name_normalizes_suffixes_and_prefixes(self) -> None:
        self.assertEqual(lookup_core_name("四川九洲投资控股集团有限公司"), "九洲投资控股")
        self.assertEqual(lookup_core_name("一汽-大众汽车有限公司成都分公司"), "一汽大众汽车")
        self.assertEqual(lookup_core_name("航空工业成都飞机工业（集团）有限责任公司"), "航空工业成都飞机工业")

    def test_exact_unique_name_auto_picks_address(self) -> None:
        geocoder = BaiduGeocoder()

        def fake_search(query: str, city_key: str) -> list[dict]:
            if city_key == "chengdu" and "测试科技有限公司" in query:
                return [lookup_candidate("测试科技有限公司", "成都市测试路1号", "公司企业;公司", 30.60, 104.06)]
            return []

        geocoder._search = fake_search  # type: ignore[method-assign]
        result = geocoder.lookup_unit("测试科技有限公司", "chengdu")
        self.assertIsNotNone(result["autoPick"])
        self.assertFalse(result["ambiguous"])
        assert result["autoPick"] is not None
        self.assertEqual(result["autoPick"]["address"], "成都市测试路1号")
        self.assertEqual(result["autoPick"]["city"], "chengdu")
        self.assertEqual(result["autoPick"]["matchType"], "exact")

    def test_short_or_multi_city_name_returns_both_cities_for_selection(self) -> None:
        geocoder = BaiduGeocoder()

        def fake_search(query: str, city_key: str) -> list[dict]:
            if "京东方" not in query:
                return []
            if city_key == "chengdu":
                return [lookup_candidate("成都京东方光电科技有限公司", "四川省成都市郫都区合作路1188号", "公司企业;公司", 30.76, 103.94)]
            return [lookup_candidate("绵阳京东方光电科技有限公司", "四川省绵阳市涪城区科发大道中段198号", "公司企业;公司", 31.4675, 104.5637)]

        geocoder._search = fake_search  # type: ignore[method-assign]
        result = geocoder.lookup_unit("京东方", "chengdu")
        self.assertIsNone(result["autoPick"])
        self.assertTrue(result["ambiguous"])
        self.assertEqual({item["city"] for item in result["candidates"]}, {"chengdu", "mianyang"})

    def test_gibberish_with_only_low_priority_similar_place_has_no_result(self) -> None:
        geocoder = BaiduGeocoder()

        def fake_search(query: str, city_key: str) -> list[dict]:
            if city_key == "chengdu":
                return [lookup_candidate("不存在茶铺", "成都市测试路2号", "美食;茶座", 30.60, 104.06)]
            return []

        geocoder._search = fake_search  # type: ignore[method-assign]
        result = geocoder.lookup_unit("不存在的单位xyz", "chengdu")
        self.assertEqual(result["candidates"], [])
        self.assertFalse(result["ambiguous"])
        self.assertIsNone(result["autoPick"])
        self.assertEqual(result["total"], 0)

    def test_lookup_unit_can_scope_to_preferred_city(self) -> None:
        geocoder = BaiduGeocoder()

        def fake_search(query: str, city_key: str) -> list[dict]:
            if "京东方" not in query:
                return []
            if city_key == "chengdu":
                return [lookup_candidate("成都京东方光电科技有限公司", "四川省成都市郫都区合作路1188号", "公司企业;公司", 30.76, 103.94)]
            return [lookup_candidate("绵阳京东方光电科技有限公司", "四川省绵阳市涪城区科发大道中段198号", "公司企业;公司", 31.4675, 104.5637)]

        geocoder._search = fake_search  # type: ignore[method-assign]
        result = geocoder.lookup_unit("京东方", "chengdu", only_preferred=True)
        self.assertEqual({item["city"] for item in result["candidates"]}, {"chengdu"})


class ReviewAndRankingTests(unittest.TestCase):
    def test_review_decision_order(self) -> None:
        self.assertEqual(review_decision({"score": 4.4, "review_count": 999}, 4.5, 30), "rating")
        self.assertEqual(review_decision({"score": 4.8, "review_count": 20}, 4.5, 30), "reviews")
        self.assertIsNone(review_decision({"score": 4.8, "review_count": 30}, 4.5, 30))
        self.assertEqual(review_decision({"score": None, "review_count": 999}, 4.5, 30), "rating")

    def test_filter_happens_before_route_and_results_are_sorted_by_total(self) -> None:
        units = [unit("A", 30.67, 104.06), unit("B", 30.57, 104.10)]
        hotels = [
            hotel("low", 4.2, 999, 30.66, 104.06),      # 评分低，离得近
            hotel("thin", 4.9, 10, 30.66, 104.06),      # 点评少，离得近
            hotel("near", 4.5, 100, 30.67, 104.06),
            hotel("far", 4.9, 100, 30.90, 104.06),
        ]
        route = {
            "source": "osrm",
            "distances_km": [[4.0, 15.0], [30.0, 40.0]],
            "durations_min": [[10.0, 30.0], [50.0, 60.0]],
        }
        seen = {}

        def fake_route(origins, destinations):
            seen["origins"] = origins
            seen["destinations"] = destinations
            return route

        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=fake_route)
        self.assertEqual(len(seen["origins"]), 2)  # 两家不达标酒店没有进入路网请求
        self.assertEqual([row["id"] for row in result["ranked"]], ["near", "far"])
        first = result["ranked"][0]
        self.assertEqual(first["total_km"], 19.0)
        self.assertEqual(first["max_km"], 15.0)
        self.assertEqual(first["total_round_trip_km"], 38.0)
        self.assertEqual(first["duration_min_total"], 40.0)
        self.assertEqual(first["rank"], 1)
        self.assertEqual(result["stats"]["excluded_rating"], 1)
        self.assertEqual(result["stats"]["excluded_reviews"], 1)
        self.assertEqual(result["stats"]["route_source"], "osrm")

    def test_route_failure_falls_back_to_haversine_and_labels_source(self) -> None:
        units = [unit("A", 30.67, 104.06)]
        hotels = [
            hotel("far", 4.8, 100, 31.00, 104.06),
            hotel("near", 4.8, 100, 30.68, 104.06),
        ]

        def broken_route(origins, destinations):
            raise RuntimeError("offline")

        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=broken_route)
        self.assertEqual(result["stats"]["route_source"], "haversine")
        self.assertEqual(result["ranked"][0]["id"], "near")
        self.assertIn("durations_min", result["ranked"][0])
        self.assertIsNone(result["ranked"][0]["durations_min"])
        self.assertGreater(result["ranked"][0]["total_km"], 0)

    def test_node_weights_change_ranking_and_preserve_raw_metrics(self) -> None:
        units = [
            {**unit("A", 30.67, 104.06), "weight": 3.0},
            {**unit("B", 30.57, 104.10), "weight": 0.5},
        ]
        hotels = [
            hotel("nearA", 4.8, 100, 30.66, 104.06),
            hotel("nearB", 4.8, 100, 30.80, 104.06),
        ]

        def fake_route(origins, destinations):
            return {
                "source": "osrm",
                "distances_km": [[1.0, 20.0], [6.0, 2.0]],
                "durations_min": [[10.0, 30.0], [20.0, 20.0]],
            }

        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=fake_route)
        self.assertEqual([row["id"] for row in result["ranked"]], ["nearA", "nearB"])
        weighted = result["ranked"][0]
        self.assertEqual(weighted["total_km"], 13.0)
        self.assertEqual(weighted["weighted_total_km"], 13.0)
        self.assertEqual(weighted["raw_total_km"], 21.0)
        self.assertEqual(weighted["max_km"], 20.0)
        self.assertEqual(weighted["total_round_trip_km"], 26.0)
        self.assertEqual(weighted["duration_min_total"], 40.0)
        # 未加权时 nearB 的合计更短（8 km < 21 km）；权重改变后排序反转。
        self.assertEqual(result["ranked"][1]["raw_total_km"], 8.0)
        self.assertEqual(result["ranked"][1]["total_km"], 19.0)

    def test_zero_weight_point_stays_but_does_not_contribute(self) -> None:
        units = [
            {**unit("A", 30.67, 104.06), "weight": 0.0},
            {**unit("B", 30.57, 104.10), "weight": 1.0},
        ]
        hotels = [
            hotel("nearA", 4.8, 100, 30.66, 104.06),
            hotel("nearB", 4.8, 100, 30.80, 104.06),
        ]

        def fake_route(origins, destinations):
            return {
                "source": "osrm",
                "distances_km": [[1.0, 20.0], [6.0, 2.0]],
                "durations_min": [[10.0, 30.0], [20.0, 20.0]],
            }

        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=fake_route)
        self.assertEqual([row["id"] for row in result["ranked"]], ["nearB", "nearA"])
        near_a = next(row for row in result["ranked"] if row["id"] == "nearA")
        self.assertEqual(near_a["total_km"], 20.0)
        self.assertEqual(near_a["raw_total_km"], 21.0)

    def test_ties_prefer_higher_score_then_more_reviews(self) -> None:
        units = [unit("A", 30.67, 104.06)]
        hotels = [
            hotel("a", 4.6, 100, 30.70, 104.06),
            hotel("b", 4.8, 100, 30.70, 104.06),
            hotel("c", 4.8, 500, 30.70, 104.06),
        ]

        def equal_route(origins, destinations):
            return {
                "source": "osrm",
                "distances_km": [[5.0] for _ in origins],
                "durations_min": [[10.0] for _ in origins],
            }

        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=equal_route)
        self.assertEqual([row["id"] for row in result["ranked"]], ["c", "b", "a"])

    def test_prefilter_and_top_n(self) -> None:
        units = [unit("A", 30.67, 104.06)]
        hotels = [hotel(f"h{i}", 4.8, 100, 30.50 + i * 0.01, 104.06) for i in range(8)]

        def fake_route(origins, destinations):
            n = len(origins)
            return {
                "source": "osrm",
                "distances_km": [[float(20 - i) if i < 5 else float(10 + i)] for i in range(n)],
                "durations_min": [[10.0] for _ in range(n)],
            }

        result = rank_hotels(hotels, units, 4.5, 30, 3, route_fn=fake_route, prefilter_limit=4)
        self.assertTrue(result["stats"]["used_prefilter"])
        self.assertEqual(result["stats"]["route_evaluated"], 4)
        self.assertEqual(len(result["ranked"]), 3)
        totals = [row["total_km"] for row in result["ranked"]]
        self.assertEqual(totals, sorted(totals))

    def test_no_eligible_hotel(self) -> None:
        units = [unit("A", 30.67, 104.06)]
        hotels = [hotel("a", 4.1, 10, 30.67, 104.06)]
        result = rank_hotels(hotels, units, 4.5, 30, 10, route_fn=None)
        self.assertEqual(result["ranked"], [])
        self.assertEqual(result["stats"]["eligible_count"], 0)
        self.assertFalse(result["stats"]["used_prefilter"])


class ServiceFallbackTests(unittest.TestCase):
    def test_snapshot_is_used_when_live_hotel_source_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copytree(ROOT / "data", root / "data")
            service = HotelService(root)

            def fail_fetch(city, pages=8):
                raise RuntimeError("simulated offline")

            service.ctrip.fetch = fail_fetch  # type: ignore[method-assign]
            entry, source_type, note = service._get_hotels("chengdu", 8, force_refresh=True)
            self.assertEqual(source_type, "snapshot")
            self.assertGreater(len(entry["hotels"]), 100)
            self.assertIn("内置快照", note or "")

    def test_search_groups_by_city_and_keeps_snapshot_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copytree(ROOT / "data", root / "data")
            service = HotelService(root)
            sample = service.sample_payload()["units"]
            units = [sample[0], sample[3]]  # 成都一家，绵阳一家

            def fake_get_hotels(city_key, pages, force_refresh):
                snap = service._snapshot["cities"][city_key]
                return snap, "snapshot", None

            def fake_route(origins, destinations):
                return {
                    "source": "osrm",
                    "distances_km": [[5.0 + i for _ in destinations] for i in range(len(origins))],
                    "durations_min": [[10.0 for _ in destinations] for _ in origins],
                }

            def fake_geometry(origin, destination, timeout=12):
                return {
                    "distance_km": 5.0,
                    "duration_min": 10.0,
                    "geometry": [[origin[0], origin[1]], [destination[0], destination[1]]],
                }

            service._get_hotels = fake_get_hotels  # type: ignore[method-assign]
            with (
                mock.patch("hotel_finder.service.osrm_table", fake_route),
                mock.patch("hotel_finder.service.osrm_route", fake_geometry),
            ):
                result = service.search(units, {"minRating": 4.5, "minReviews": 30, "topN": 2})
            self.assertEqual([group["city"] for group in result["groups"]], ["chengdu", "mianyang"])
            for group in result["groups"]:
                self.assertIsNone(group["error"])
                self.assertEqual(group["hotelSource"]["type"], "snapshot")
                self.assertEqual(group["stats"]["route_source"], "osrm")
                self.assertEqual(group["stats"]["ranked_count"], 2)
                self.assertEqual(len(group["results"]), 2)
                self.assertLessEqual(group["results"][0]["total_km"], group["results"][1]["total_km"])
                self.assertEqual(len(group["topRoutes"]), 1)
                self.assertEqual(group["topRoutes"][0]["unitIndex"], 0)
                self.assertEqual(len(group["topRoutes"][0]["geometry"]), 2)


def named_hotel(
    hid: str,
    name: str,
    score: float | None,
    reviews: int | None,
    lat: float,
    lng: float,
) -> dict:
    return {
        "id": hid,
        "name": name,
        "score": score,
        "review_count": reviews,
        "lat": lat,
        "lng": lng,
        "address": "成都市测试路 88 号",
        "zone": "测试商圈",
        "url": "https://hotels.ctrip.com/hotels/detail/?hotelId=1",
    }


def baidu_hotel(
    name: str,
    tag: str,
    lat: float = 30.65,
    lng: float = 104.06,
    distance: float = 2.0,
) -> dict:
    return {
        "name": name,
        "address": "成都市测试路 99 号",
        "district": "测试区",
        "cityName": "成都",
        "city": "chengdu",
        "tag": tag,
        "precise": True,
        "lat": lat,
        "lng": lng,
        "distanceToCityKm": distance,
    }


class SpecifiedHotelSearchTests(unittest.TestCase):
    def _make_service(self, temp_dir: str) -> HotelService:
        root = Path(temp_dir)
        shutil.copytree(ROOT / "data", root / "data")
        return HotelService(root)

    def test_pool_match_ignores_rating_threshold_and_skips_baidu_when_exact(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            units = [service.sample_payload()["units"][0]]  # 只保留成都一家单位
            pool = [
                named_hotel("exact", "测试酒店(成都中心店)", 4.1, 3, 30.65, 104.06),
                named_hotel("other-brand", "别家酒店(成都中心店)", 4.9, 500, 30.65, 104.06),
                named_hotel("other-branch", "测试酒店(成都南门店)", 4.9, 500, 30.65, 104.06),
            ]
            fetched: list[str] = []

            def fake_get_hotels(city_key: str, pages: int, force_refresh: bool):
                fetched.append(city_key)
                return (
                    {
                        "hotels": pool,
                        "fetched_at": "2026-12-28T00:00:00+08:00",
                        "pages_ok": 1,
                        "pages_requested": 1,
                    },
                    "cache",
                    None,
                )

            def fail_baidu(query: str, city_key: str):
                raise AssertionError("候选池已精确命中时不应再查百度")

            def fake_route(origins, destinations):
                return {
                    "source": "osrm",
                    "distances_km": [[3.0 for _ in destinations] for _ in origins],
                    "durations_min": [[8.0 for _ in destinations] for _ in origins],
                }

            service._get_hotels = fake_get_hotels  # type: ignore[method-assign]
            service.geocoder._search = fail_baidu  # type: ignore[method-assign]
            with mock.patch("hotel_finder.service.osrm_table", fake_route):
                result = service.search_hotel(
                    "测试酒店(成都中心店)",
                    units,
                    {"minRating": 4.5, "minReviews": 30, "topN": 10},
                )
            self.assertEqual(fetched, ["chengdu"])
            group = result["groups"][0]
            self.assertIsNone(group["error"])
            self.assertEqual(len(group["results"]), 1)
            row = group["results"][0]
            self.assertEqual(row["name"], "测试酒店(成都中心店)")
            self.assertEqual(row["dataSource"], "ctrip")
            self.assertEqual(row["total_km"], 3.0)
            self.assertEqual(row["duration_min_total"], 8.0)
            self.assertEqual(row["rank"], 1)
            self.assertIn("低于当前门槛", row["preferenceGap"] or "")
            self.assertFalse(group["stats"]["baidu_used"])
            self.assertEqual(group["stats"]["route_source"], "osrm")
            self.assertEqual(group["stats"]["pool_total"], 3)
            self.assertIn("weightBasis", result["meta"])

    def test_baidu_fallback_adds_hotel_outside_pool_and_filters_non_hotels(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            units = [service.sample_payload()["units"][0]]
            pool = [named_hotel("other-brand", "别家酒店(成都中心店)", 4.9, 500, 30.65, 104.06)]

            def fake_get_hotels(city_key: str, pages: int, force_refresh: bool):
                return (
                    {"hotels": pool, "fetched_at": "2026-12-28T00:00:00+08:00", "pages_ok": 1, "pages_requested": 1},
                    "cache",
                    None,
                )

            def fake_baidu(query: str, city_key: str):
                return [
                    baidu_hotel("测试酒店(成都中心店)", "酒店"),
                    baidu_hotel("测试酒店(成都中心店)停车场", "停车场"),
                    baidu_hotel("测试酒店(成都中心店)", "酒店", 31.47, 104.75, 120.0),
                ]

            def fake_route(origins, destinations):
                return {
                    "source": "osrm",
                    "distances_km": [[5.0 for _ in destinations] for _ in origins],
                    "durations_min": [[11.0 for _ in destinations] for _ in origins],
                }

            service._get_hotels = fake_get_hotels  # type: ignore[method-assign]
            service.geocoder._search = fake_baidu  # type: ignore[method-assign]
            with mock.patch("hotel_finder.service.osrm_table", fake_route):
                result = service.search_hotel("测试酒店(成都中心店)", units, {"minRating": 4.5, "minReviews": 30})
            group = result["groups"][0]
            self.assertEqual(len(group["results"]), 1)
            row = group["results"][0]
            self.assertEqual(row["name"], "测试酒店(成都中心店)")
            self.assertEqual(row["dataSource"], "baidu")
            self.assertTrue(row["ratingMissing"])
            self.assertIsNone(row["score"])
            self.assertIsNone(row["preferenceGap"])
            self.assertEqual(row["total_km"], 5.0)
            self.assertEqual(row["duration_min_total"], 11.0)
            self.assertEqual(row["matchType"], "exact")
            self.assertEqual(group["stats"]["pool_matched"], 0)
            self.assertTrue(group["stats"]["baidu_used"])
            self.assertEqual(group["stats"]["baidu_matched"], 1)

    def test_only_cities_with_units_are_searched_and_route_failure_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            units = [service.sample_payload()["units"][0]]  # 成都
            fetched: list[str] = []

            def fake_get_hotels(city_key: str, pages: int, force_refresh: bool):
                fetched.append(city_key)
                return (
                    {
                        "hotels": [named_hotel("h", "测试酒店", 4.8, 200, 30.68, 104.07)],
                        "fetched_at": "2026-12-28T00:00:00+08:00",
                        "pages_ok": 1,
                        "pages_requested": 1,
                    },
                    "cache",
                    None,
                )

            service._get_hotels = fake_get_hotels  # type: ignore[method-assign]
            with mock.patch("hotel_finder.service.osrm_table", lambda origins, destinations: None):
                result = service.search_hotel("测试酒店", units, {"minRating": 4.5, "minReviews": 30})
            self.assertEqual(fetched, ["chengdu"])
            self.assertEqual([group["city"] for group in result["groups"]], ["chengdu"])
            group = result["groups"][0]
            self.assertEqual(group["stats"]["route_source"], "haversine")
            row = group["results"][0]
            self.assertIsNone(row["durations_min"])
            self.assertIsNone(row["duration_min_total"])
            self.assertGreater(row["total_km"], 0)

    def test_generic_query_and_missing_units_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            units = [service.sample_payload()["units"][0]]
            for query in ("酒店", "成都", " "):
                with self.assertRaises(ValueError):
                    service.search_hotel(query, units)
            with self.assertRaises(ValueError):
                service.search_hotel("测试酒店", [])
            with self.assertRaises(ValueError):
                service.search_hotel("测试酒店", [{"name": "无坐标单位", "city": "chengdu"}])

    def test_name_matcher_avoids_same_building_other_brand_and_cross_city(self) -> None:
        self.assertEqual(
            hotel_name_match("全季酒店(成都金融城双子塔店)", "全季酒店(成都金融城双子塔店)")[1],
            "exact",
        )
        self.assertEqual(hotel_name_match("希尔顿", "成都协信中心希尔顿酒店")[1], "contains")
        self.assertIsNone(
            hotel_name_match("全季酒店(成都金融城双子塔店)", "盛铂仕丹酒店(成都金融城双子塔店)")
        )
        self.assertIsNone(hotel_name_match("绵阳高新智选假日酒店", "成都高新丽笙精选酒店"))
        self.assertIsNotNone(hotel_name_match("成都希尔顿酒店", "成都协信中心希尔顿酒店"))
        self.assertIsNotNone(hotel_name_match("广州希尔顿酒店", "广州希尔顿酒店"))
        self.assertIsNone(hotel_name_match("北京希尔顿酒店", "上海希尔顿酒店"))
        self.assertTrue(looks_like_hotel("酒店", "测试酒店"))
        self.assertFalse(looks_like_hotel("停车场", "测试酒店停车场"))

    def test_specified_hotel_distance_rows_are_weighted(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            units = [
                {"id": "A", "name": "点 A", "city": "chengdu", "lat": 30.67, "lng": 104.06, "weight": 3.0},
                {"id": "B", "name": "点 B", "city": "chengdu", "lat": 30.57, "lng": 104.10, "weight": 0.5},
            ]
            hotels = [
                {"id": "nearA", "name": "近 A", "lat": 30.66, "lng": 104.06},
                {"id": "nearB", "name": "近 B", "lat": 30.80, "lng": 104.06},
            ]

            def fake_route(origins, destinations):
                return {
                    "source": "osrm",
                    "distances_km": [[1.0, 20.0], [6.0, 2.0]],
                    "durations_min": [[10.0, 30.0], [20.0, 20.0]],
                }

            with mock.patch("hotel_finder.service.osrm_table", fake_route):
                rows, source, prefiltered = service._custom_distance_rows(hotels, units)
            self.assertEqual(source, "osrm")
            self.assertFalse(prefiltered)
            near_a = rows[0]
            self.assertEqual(near_a["total_km"], 13.0)
            self.assertEqual(near_a["raw_total_km"], 21.0)
            self.assertEqual(near_a["total_round_trip_km"], 26.0)
            self.assertEqual(near_a["duration_min_total"], 40.0)
            self.assertEqual(rows[1]["raw_total_km"], 8.0)
            self.assertEqual(rows[1]["total_km"], 19.0)


def report_row(hid: str, name: str, rank: int, avg: float, lat: float, lng: float) -> dict:
    return {
        "id": hid,
        "name": name,
        "score": 4.8,
        "review_count": 2000 - rank * 10,
        "address": f"测试大道 {rank} 号",
        "rank": rank,
        "avg_km": avg,
        "total_km": avg * 2,
        "max_km": avg,
        "distances_km": [avg - 0.5, avg + 0.5],
        "durations_min": [10.0, 12.0],
        "duration_min_total": 22.0,
        "url": "https://hotels.ctrip.com/hotels/detail/?hotelId=1",
        "lat": lat,
        "lng": lng,
    }


class CityAndHubTests(unittest.TestCase):
    def _make_service(self, temp_dir: str) -> HotelService:
        root = Path(temp_dir)
        shutil.copytree(ROOT / "data", root / "data")
        return HotelService(root)

    def test_city_catalog_contains_six_cities_and_default_hubs(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            payload = service.cities_payload()
        self.assertEqual(payload["defaultCity"], "chengdu")
        self.assertEqual(
            [city["key"] for city in payload["cities"]],
            ["chengdu", "mianyang", "beijing", "shanghai", "kunming", "guangzhou"],
        )
        by_key = {city["key"]: city for city in payload["cities"]}
        self.assertEqual((by_key["beijing"]["ctripId"], by_key["beijing"]["baiduId"]), (1, "131"))
        self.assertEqual((by_key["shanghai"]["ctripId"], by_key["shanghai"]["baiduId"]), (2, "289"))
        self.assertEqual((by_key["guangzhou"]["ctripId"], by_key["guangzhou"]["baiduId"]), (32, "257"))
        self.assertEqual((by_key["kunming"]["ctripId"], by_key["kunming"]["baiduId"]), (34, "253"))
        self.assertEqual(
            {key: len(city["hubs"]) for key, city in by_key.items()},
            {"chengdu": 6, "mianyang": 2, "beijing": 5, "shanghai": 5, "kunming": 3, "guangzhou": 5},
        )
        for city in payload["cities"]:
            for hub in city["hubs"]:
                self.assertIn(hub["type"], {"airport", "railway"})
                self.assertEqual(hub["city"], city["key"])
                self.assertTrue(hub["name"])
                self.assertTrue(hub["address"])

    def test_prepare_units_preserves_hub_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            prepared = service._prepare_units(
                [
                    {
                        "id": "hub-test-airport", "name": "测试机场", "address": "测试机场路",
                        "city": "beijing", "lat": 40.0, "lng": 116.5, "kind": "hub", "hubType": "airport",
                    },
                    {
                        "id": "visit-1", "name": "测试单位", "address": "测试路 1 号",
                        "city": "beijing", "lat": 39.9, "lng": 116.4,
                    },
                ]
            )
            self.assertEqual(prepared[0]["city"], "beijing")
            self.assertEqual(prepared[0]["kind"], "hub")
            self.assertEqual(prepared[0]["hubType"], "airport")
            self.assertEqual(prepared[1]["kind"], "unit")
            with self.assertRaises(ValueError):
                service._prepare_units(
                    [
                        {
                            "name": "缺少类型的枢纽", "address": "测试路", "city": "beijing",
                            "lat": 39.9, "lng": 116.4, "kind": "hub",
                        }
                    ]
                )

    def test_prepare_units_defaults_rounds_and_validates_weight(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            base = {
                "address": "测试路 1 号",
                "city": "beijing",
                "lat": 39.9,
                "lng": 116.4,
            }
            prepared = service._prepare_units(
                [
                    {**base, "id": "default", "name": "默认权重"},
                    {**base, "id": "zero", "name": "零权重", "weight": 0},
                    {**base, "id": "max", "name": "最大权重", "weight": 5},
                    {**base, "id": "fraction", "name": "小数权重", "weight": 1.25},
                    {**base, "id": "rounded", "name": "保留两位", "weight": 2.346},
                ]
            )
            self.assertEqual(
                [item["weight"] for item in prepared],
                [1.0, 0.0, 5.0, 1.25, 2.35],
            )
            for bad_weight in (-0.01, 5.01, "不是数字", float("nan"), float("inf")):
                with self.subTest(weight=bad_weight):
                    with self.assertRaises(ValueError):
                        service._prepare_units(
                            [
                                {
                                    **base,
                                    "name": "非法权重",
                                    "weight": bad_weight,
                                }
                            ]
                        )


class ReportTests(unittest.TestCase):
    def _make_service(self, temp_dir: str) -> HotelService:
        root = Path(temp_dir)
        shutil.copytree(ROOT / "data", root / "data")
        return HotelService(root)

    def _payload(self) -> dict:
        chengdu_units = [
            {"id": "c1", "name": "成都参访单位甲", "address": "成都测试路 1 号", "city": "chengdu", "cityName": "成都", "lat": 30.67, "lng": 104.06},
            {"id": "c2", "name": "成都参访单位乙", "address": "成都测试路 2 号", "city": "chengdu", "cityName": "成都", "lat": 30.58, "lng": 104.08},
            {
                "id": "hub-c1", "name": "成都测试机场", "address": "成都测试机场路",
                "city": "chengdu", "cityName": "成都", "lat": 30.57, "lng": 103.95,
                "kind": "hub", "hubType": "airport", "hubTypeLabel": "机场",
            },
        ]
        mianyang_units = [
            {"id": "m1", "name": "绵阳参访单位甲", "address": "绵阳测试路 1 号", "city": "mianyang", "cityName": "绵阳", "lat": 31.47, "lng": 104.67},
        ]
        chengdu_hotels = [report_row(f"c{i}", f"成都酒店{i}", i, float(i), 30.66, 104.06) for i in range(1, 11)]
        mianyang_hotels = [report_row(f"m{i}", f"绵阳酒店{i}", i, i + 0.5, 31.46, 104.70) for i in range(1, 11)]
        return {
            "generatedAt": "2026-12-28T19:00:00+08:00",
            "prefs": {"minRating": 4.5, "minReviews": 30, "topN": REPORT_TOP_N, "refresh": False},
            "groups": [
                {
                    "city": "chengdu", "cityName": "成都", "units": chengdu_units, "results": chengdu_hotels,
                    "topRoutes": [], "stats": {"candidate_count": 20, "eligible_count": 12, "ranked_count": 10, "route_source": "osrm"},
                    "hotelSource": {"label": "携程列表 · 本地缓存"}, "error": None,
                },
                {
                    "city": "mianyang", "cityName": "绵阳", "units": mianyang_units, "results": mianyang_hotels,
                    "topRoutes": [], "stats": {"candidate_count": 10, "eligible_count": 8, "ranked_count": 10, "route_source": "osrm"},
                    "hotelSource": {"label": "携程列表 · 本地缓存"}, "error": None,
                },
            ],
        }

    def _searched(self) -> dict:
        return {
            "query": "蓝标搜索酒店",
            "generatedAt": "2026-12-28T19:01:00+08:00",
            "prefs": {"minRating": 4.5, "minReviews": 30},
            "groups": [
                {
                    "city": "chengdu", "cityName": "成都",
                    "units": [
                        {"id": "c1", "name": "成都参访单位甲", "address": "成都测试路 1 号", "city": "chengdu", "cityName": "成都", "lat": 30.67, "lng": 104.06},
                    ],
                    "results": [
                        {
                            "id": "blue", "name": "蓝标搜索酒店", "score": None, "review_count": None,
                            "address": "成都蓝色路 1 号", "lat": 30.65, "lng": 104.07, "rank": 1,
                            "dataSource": "baidu", "dataSourceLabel": "百度地图检索", "ratingMissing": True,
                            "matchLabel": "名称完全一致", "distances_km": [2.5], "total_km": 2.5, "avg_km": 2.5,
                            "max_km": 2.5, "durations_min": [8.0], "duration_min_total": 8.0,
                        },
                    ],
                    "stats": {"route_source": "osrm"}, "error": None,
                },
            ],
        }

    def test_report_has_maps_legend_blue_search_and_top10(self) -> None:
        with mock.patch("hotel_finder.report._load_tiles", lambda zoom, tiles: ({}, [])):
            html = render_report(self._payload(), self._searched())
        self.assertIn("酒店推荐 Top 10", html)
        self.assertIn("成都 · 参访与交通地图", html)
        self.assertIn("绵阳 · 参访与交通地图", html)
        self.assertIn("指定搜索酒店", html)
        self.assertIn("成都测试机场", html)
        self.assertIn("机场交通枢纽", html)
        self.assertIn("金色飞机", html)
        self.assertIn("蓝标搜索酒店", html)
        self.assertIn('fill="#2563eb"', html)
        self.assertIn("静态地图", html)
        self.assertIn("图例", html)
        self.assertIn("打印 / PDF 版本的底图瓦片在生成时不可用", html)
        self.assertIn("window.print()", html)
        self.assertIn('class="report-leaflet"', html)
        self.assertIn('id="report-map-chengdu"', html)
        self.assertIn('data-map-reset="chengdu"', html)
        self.assertIn('id="report-map-data"', html)
        self.assertIn('"kind":"searched"', html)
        self.assertIn('"kind":"hub"', html)
        self.assertIn("function initCityMap", html)
        self.assertIn("report-print-map", html)
        top10_section = html.split('<div class="top10-grid">', 1)[1].split('<p class="footnote">', 1)[0]
        self.assertEqual(top10_section.count("<li>"), REPORT_TOP_N * 2)
        for name in ("成都酒店1", "成都酒店10", "绵阳酒店1", "绵阳酒店10"):
            self.assertIn(name, top10_section)
        self.assertIn("当前城市独立排名", html)

    def test_report_embeds_tile_images_when_available(self) -> None:
        small_png = b"\x89PNG\r\n\x1a\n" + b"0" * 160
        with mock.patch("hotel_finder.report._fetch_tile", lambda *args, **kwargs: (small_png, "image/png")):
            html = render_report(self._payload(), self._searched())
        self.assertIn("data:image/png;base64,", html)
        self.assertNotIn("底图瓦片暂不可用", html)
        self.assertIn("OpenStreetMap", html)
        self.assertIn("打印 / PDF 版本使用生成时内嵌的静态底图瓦片", html)

    def test_report_shows_weighted_totals_and_node_weight_details(self) -> None:
        payload = self._payload()
        units = payload["groups"][0]["units"]
        units[0]["weight"] = 2.0
        units[2]["weight"] = 0.0
        with mock.patch("hotel_finder.report._load_tiles", lambda zoom, tiles: ({}, [])):
            html = render_report(payload, self._searched())
        self.assertIn("加权单程合计", html)
        self.assertIn("km 加权合计", html)
        self.assertIn("节点权重", html)
        self.assertIn("自定义权重 2 项", html)
        self.assertIn("已调整 2 项", html)
        self.assertIn("权重 0 表示该点位不计入距离合计", html)
        self.assertIn("×2.0", html)
        self.assertIn("×0.0", html)
        self.assertIn('"weight":2.0', html)
        self.assertIn('"weight":0.0', html)

    def test_build_report_forces_top10_and_uses_custom_query(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            payload = self._payload()
            captured = {}

            def fake_search(units, prefs=None):
                captured["prefs"] = dict(prefs or {})
                return payload

            def fake_search_hotel(query, units, prefs=None):
                captured["query"] = query
                return self._searched()

            service.search = fake_search  # type: ignore[method-assign]
            service.search_hotel = fake_search_hotel  # type: ignore[method-assign]
            service.lookup_hotel_prices = lambda hotels: {  # type: ignore[method-assign]
                "results": {},
                "checkIn": "2026-12-28",
                "checkOut": "2026-12-29",
                "source": "测试来源",
                "basis": "测试口径",
            }
            with mock.patch("hotel_finder.service.render_report", lambda *args, **kwargs: "<!DOCTYPE html>"):
                result = service.build_report(
                    service.sample_payload()["units"],
                    {"minRating": 4.6, "minReviews": 50, "topN": 5},
                    "蓝标搜索酒店",
                )
            self.assertEqual(result, "<!DOCTYPE html>")
            self.assertEqual(captured["prefs"]["topN"], REPORT_TOP_N)
            self.assertEqual(captured["query"], "蓝标搜索酒店")

    def test_report_includes_tonight_prices_when_provided(self) -> None:
        prices = {
            "checkIn": "2026-12-28",
            "checkOut": "2026-12-29",
            "source": "百度地图 · 去哪儿等公开参考价",
            "basis": "1 间 1 晚公开最低参考价；2 人入住、含早与税费以预订页为准。",
            "results": {
                "chengdu|成都酒店1": {
                    "ok": True,
                    "price": 561.0,
                    "source": "百度地图 · 去哪儿参考价",
                },
                "chengdu|蓝标搜索酒店": {
                    "ok": True,
                    "price": 368.0,
                    "source": "百度地图 · 去哪儿参考价",
                },
            },
        }
        with mock.patch("hotel_finder.report._load_tiles", lambda zoom, tiles: ({}, [])):
            html = render_report(self._payload(), self._searched(), prices=prices)
        self.assertIn("今晚 2 人 / 1 晚", html)
        self.assertIn("¥561 起", html)
        self.assertIn("¥368 起", html)
        self.assertIn("去哪儿参考价", html)
        self.assertIn("房价口径", html)


class HotelPriceTests(unittest.TestCase):
    def test_extract_baidu_hotel_price_info(self) -> None:
        item = {
            "uid": "uid-1",
            "_hotelBookUrl": "/mobile/webapp/place/hotelbook/qt=otaroom&uid=uid-1",
            "ext": {
                "detail_info": {
                    "hotelprice": {
                        "pc_price": {
                            "20261228": {"price": 561, "bookable": 1, "fullroom": 0}
                        }
                    },
                    "pc_price_src": "qunar",
                    "pc_bookable": 1,
                    "pc_fullroom": 0,
                }
            },
        }
        info = extract_baidu_hotel_price_info(item)
        self.assertEqual(info["priceDates"]["20261228"]["price"], 561.0)
        self.assertEqual(info["priceSource"], "qunar")
        self.assertEqual(info["priceBookUrl"], "https://map.baidu.com/mobile/webapp/place/hotelbook/qt=otaroom&uid=uid-1")
        self.assertEqual(info["mapUid"], "uid-1")

    def test_lookup_hotel_prices_caches_success_and_reports_no_price(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            date_key = datetime.now(CST).strftime("%Y%m%d")
            calls: list[tuple[str, str]] = []

            def fake_search(name: str, city_key: str):
                calls.append((city_key, name))
                if name == "测试酒店":
                    return (
                        [
                            {
                                "name": "测试酒店",
                                "address": "成都市测试路 1 号",
                                "lat": 30.6,
                                "lng": 104.06,
                                "priceDates": {
                                    date_key: {"price": 561, "bookable": True, "fullroom": False}
                                },
                                "priceSource": "qunar",
                                "priceBookable": True,
                                "priceFullRoom": False,
                                "priceBookUrl": "https://map.baidu.com/mobile/webapp/place/hotelbook/qt=otaroom&uid=test",
                            }
                        ],
                        None,
                    )
                return [], None

            service._search_baidu_hotels = fake_search  # type: ignore[method-assign]
            hotels = [
                {"key": "chengdu|测试酒店", "name": "测试酒店", "city": "chengdu"},
                {"key": "chengdu|没有报价酒店", "name": "没有报价酒店", "city": "chengdu"},
            ]
            result = service.lookup_hotel_prices(hotels)
            self.assertEqual(result["adults"], 2)
            self.assertEqual(result["rooms"], 1)
            self.assertEqual(result["nights"], 1)
            self.assertEqual(result["total"], 2)
            self.assertEqual(result["found"], 1)
            first = result["results"]["chengdu|测试酒店"]
            self.assertTrue(first["ok"])
            self.assertEqual(first["price"], 561.0)
            self.assertIn("去哪儿", first["source"])
            missing = result["results"]["chengdu|没有报价酒店"]
            self.assertFalse(missing["ok"])
            self.assertTrue(missing["error"])
            self.assertEqual(len(calls), 2)
            second = service.lookup_hotel_prices(hotels)
            self.assertTrue(second["results"]["chengdu|测试酒店"]["cached"])
            self.assertEqual(len(calls), 3)

    def _make_service(self, temp_dir: str) -> HotelService:
        root = Path(temp_dir)
        shutil.copytree(ROOT / "data", root / "data")
        return HotelService(root)

    def test_lookup_hotel_prices_validates_input(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = self._make_service(temp_dir)
            with self.assertRaises(ValueError):
                service.lookup_hotel_prices([])
            with self.assertRaises(ValueError):
                service.lookup_hotel_prices([{"name": "测试酒店", "city": "unknown"}])
            with self.assertRaises(ValueError):
                service.lookup_hotel_prices([{"name": "x", "city": "chengdu"}])


if __name__ == "__main__":
    unittest.main()

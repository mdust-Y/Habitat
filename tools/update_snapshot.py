#!/usr/bin/env python3
"""手动更新内置酒店快照。

用法（在项目目录执行）：
    python tools/update_snapshot.py
    python tools/update_snapshot.py --city beijing --pages beijing=10
    python tools/update_snapshot.py --city all --pages=6
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hotel_finder.geo import CITIES  # noqa: E402
from hotel_finder.sources import CtripHotelSource, now_iso  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="更新栖点的内置酒店快照")
    parser.add_argument("--city", choices=["all", *CITIES.keys()], default="all", help="要更新的城市，默认全部")
    parser.add_argument("--pages", default="", help="按城市覆盖抓取页数，如 beijing=10,shanghai=8，或 all=6")
    parser.add_argument("--pages-chengdu", type=int, default=None, help="兼容旧参数：覆盖成都页数")
    parser.add_argument("--pages-mianyang", type=int, default=None, help="兼容旧参数：覆盖绵阳页数")
    args = parser.parse_args()

    snapshot_path = ROOT / "data" / "hotels_snapshot.json"
    try:
        previous = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        previous = {"cities": {}}
    snapshot = {
        "generated_at": previous.get("generated_at"),
        "source": "https://hotels.ctrip.com/hotels/list",
        "cities": dict(previous.get("cities") or {}),
    }
    source = CtripHotelSource(ROOT / "data" / "ctrip_request_template.json")
    requested = list(CITIES.keys()) if args.city == "all" else [args.city]
    pages_by_city = {
        key: int(city.get("default_pages") or 5)
        for key, city in CITIES.items()
    }
    if args.pages_chengdu is not None:
        pages_by_city["chengdu"] = args.pages_chengdu
    if args.pages_mianyang is not None:
        pages_by_city["mianyang"] = args.pages_mianyang
    if args.pages.strip():
        for chunk in args.pages.split(","):
            if "=" not in chunk:
                parser.error("--pages 格式应为 beijing=10,shanghai=8 或 all=6")
            key, value = (part.strip() for part in chunk.split("=", 1))
            if key != "all" and key not in CITIES:
                parser.error(f"未知城市：{key}")
            try:
                pages = int(value)
            except ValueError:
                parser.error(f"页数不是整数：{value}")
            if not 1 <= pages <= 15:
                parser.error("页数需在 1 到 15 之间")
            if key == "all":
                for city_key in requested:
                    pages_by_city[city_key] = pages
            else:
                pages_by_city[key] = pages
    failed = False
    for city_key in requested:
        city = CITIES[city_key]
        pages = pages_by_city[city_key]
        try:
            data = source.fetch(city, pages=pages)
        except Exception as exc:
            print(f"{city['name']} 更新失败：{exc}")
            failed = True
            continue
        if not data["hotels"]:
            print(f"{city['name']} 更新失败：接口未返回酒店")
            failed = True
            continue
        snapshot["cities"][city_key] = {
            "fetched_at": data["fetched_at"],
            "pages_requested": data["pages_requested"],
            "pages_ok": data["pages_ok"],
            "partial": data["partial"],
            "hotels": data["hotels"],
        }
        print(f"{city['name']}：{len(data['hotels'])} 家酒店，抓取 {data['pages_ok']}/{pages} 页")
    if not failed:
        snapshot["generated_at"] = now_iso()
        snapshot_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print(f"快照已写入：{snapshot_path}")
    else:
        print("部分城市更新失败；未改动已有快照文件。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

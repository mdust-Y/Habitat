#!/usr/bin/env python3
"""栖点 · 酒店行程助手（本地 Web 服务）。

用法：
    python app.py --open
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import posixpath
import re
import socket
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from hotel_finder import __version__
from hotel_finder.service import HotelService
from hotel_finder.sources import SourceError

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
MAX_BODY_BYTES = 1024 * 1024


class HotelRequestHandler(BaseHTTPRequestHandler):
    server_version = "QidianHotelFinder/1.3"
    protocol_version = "HTTP/1.1"

    @property
    def service(self) -> HotelService:
        return self.server.service  # type: ignore[attr-defined]

    # --------------------------------------------------------------- responses
    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        cache_control: str = "no-cache",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", cache_control="no-store")

    def _send_error_json(self, status: int, message: str, **extra: Any) -> None:
        self._send_json(status, {"ok": False, "error": message, **extra})

    def _json_body(self) -> dict[str, Any]:
        length_text = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_text)
        except ValueError as exc:
            raise ValueError("请求长度无效") from exc
        if length <= 0:
            raise ValueError("请求内容为空")
        if length > MAX_BODY_BYTES:
            raise ValueError("请求内容过大")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("请求不是有效的 JSON") from exc
        if not isinstance(body, dict):
            raise ValueError("请求格式不正确")
        return body

    # -------------------------------------------------------------------- HTTP
    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "version": __version__, **self.service.health()})
            return
        if path == "/api/sample":
            self._send_json(HTTPStatus.OK, {"ok": True, **self.service.sample_payload()})
            return
        if path == "/api/cities":
            self._send_json(HTTPStatus.OK, {"ok": True, **self.service.cities_payload()})
            return
        if path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")
            return
        self._serve_static(path)

    def do_HEAD(self) -> None:  # noqa: N802
        if self.path.startswith("/api/"):
            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._serve_static(urllib.parse.urlparse(self.path).path, head_only=True)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._json_body()
            if path == "/api/geocode":
                result = self.service.geocode(str(body.get("query") or ""), str(body.get("city") or ""))
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            if path == "/api/lookup-unit":
                result = self.service.lookup_unit(
                    str(body.get("query") or ""),
                    str(body.get("city") or "chengdu"),
                )
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            if path == "/api/search":
                result = self.service.search(body.get("units") or [], body.get("prefs") or {})
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            if path == "/api/search-hotel":
                result = self.service.search_hotel(
                    str(body.get("query") or ""),
                    body.get("units") or [],
                    body.get("prefs") or {},
                )
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            if path == "/api/report":
                html = self.service.build_report(
                    body.get("units") or [],
                    body.get("prefs") or {},
                    str(body.get("hotelQuery") or ""),
                )
                self._send_bytes(
                    HTTPStatus.OK,
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    cache_control="no-store",
                )
                return
            if path == "/api/hotel-prices":
                result = self.service.lookup_hotel_prices(
                    body.get("hotels") or [],
                    refresh=bool(body.get("refresh")),
                )
                self._send_json(HTTPStatus.OK, {"ok": True, **result})
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")
        except ValueError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except SourceError as exc:
            self._send_error_json(HTTPStatus.BAD_GATEWAY, str(exc))
        except Exception as exc:  # pragma: no cover - 最后的保护性日志
            traceback.print_exc()
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"服务器内部错误：{exc}")

    # ------------------------------------------------------------------- static
    def _public_base_url(self) -> str:
        """返回当前请求对外的站点地址，用于生成 https 分享卡片元数据。"""
        host = (
            self.headers.get("X-Forwarded-Host")
            or self.headers.get("Host")
            or "127.0.0.1:8765"
        ).split(",")[0].strip()
        scheme = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if not scheme:
            local_host = host.startswith(("127.0.0.1", "localhost", "[::1]", "::1"))
            scheme = "http" if local_host else "https"
        if scheme not in ("http", "https") or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host):
            scheme, host = "http", "127.0.0.1:8765"
        return f"{scheme}://{host}"

    def _serve_static(self, url_path: str, *, head_only: bool = False) -> None:
        raw_path = urllib.parse.unquote(url_path)
        normalized = posixpath.normpath(raw_path).lstrip("/")
        if normalized in ("", "."):
            normalized = "index.html"
        if normalized.startswith("../") or normalized == "..":
            self._send_bytes(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain; charset=utf-8")
            return
        target = (WEB_DIR / normalized).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._send_bytes(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain; charset=utf-8")
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._send_bytes(HTTPStatus.NOT_FOUND, b"404 - Not found", "text/plain; charset=utf-8")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
            "image/svg+xml",
        ):
            content_type += "; charset=utf-8"
        try:
            content = target.read_bytes()
        except OSError:
            self._send_bytes(HTTPStatus.INTERNAL_SERVER_ERROR, b"Cannot read file", "text/plain; charset=utf-8")
            return
        if normalized == "index.html":
            try:
                text = content.decode("utf-8").replace("__PUBLIC_BASE_URL__", self._public_base_url())
                content = text.encode("utf-8")
            except UnicodeDecodeError:
                pass
        self._send_bytes(HTTPStatus.OK, content, content_type, cache_control="no-cache")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if self.path.startswith("/api/"):
            sys.stderr.write(f"[{self.log_date_time_string()}] {format % args}\n")


class QidianServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], service: HotelService):
        super().__init__(server_address, HotelRequestHandler)
        self.service = service


def _choose_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    raise RuntimeError("找不到可用端口")


def main() -> int:
    parser = argparse.ArgumentParser(description="栖点 · 多城市企业参访酒店决策工具")
    parser.add_argument("--host", default=os.environ.get("HOST") or "127.0.0.1", help="监听地址（默认仅本机）")
    try:
        env_port = int(os.environ.get("PORT") or "8765")
    except ValueError:
        env_port = 8765
    parser.add_argument("--port", type=int, default=env_port, help="起始端口（默认 8765）")
    parser.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

    # 云端平台会注入固定 PORT，必须原样监听；本地启动仍自动避让占用端口。
    port = args.port if os.environ.get("PORT") else _choose_port(args.host, args.port)
    service = HotelService(BASE_DIR)
    server = QidianServer((args.host, port), service)
    url = f"http://{args.host}:{port}/"
    print("")
    print("  栖点 · 酒店行程助手")
    print(f"  已启动：{url}")
    print("  数据：携程公开酒店列表 + 百度地图地址定位 + OSRM 驾车路网")
    print("  按 Ctrl+C 结束服务。")
    print("")
    if args.open:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n已停止服务。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

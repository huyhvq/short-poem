"""Chạy API local: `python -m pipeline.api [--host 127.0.0.1] [--port 8000]`.

Mặc định bind localhost, không auth, không multi-tenant (spec §API và UI).
"""
from __future__ import annotations

import argparse
import os

import uvicorn

from .app import create_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pipeline.api",
        description="Console local: render Bài thơ qua HTTP + SSE.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument(
        "--proxy-headers",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("PROXY_HEADERS", "true").lower() not in ("0", "false", "no"),
        help="Tin X-Forwarded-Proto/For từ reverse proxy (cần khi chạy sau TLS proxy cho Pocket ID).",
    )
    parser.add_argument(
        "--forwarded-allow-ips",
        default=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        help="Danh sách IP reverse proxy được phép gửi X-Forwarded-*.",
    )
    args = parser.parse_args(argv)

    uvicorn.run(
        create_app(),
        host=args.host,
        port=args.port,
        proxy_headers=args.proxy_headers,
        forwarded_allow_ips=args.forwarded_allow_ips,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

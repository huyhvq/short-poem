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
    args = parser.parse_args(argv)

    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

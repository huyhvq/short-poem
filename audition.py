#!/usr/bin/env python3
"""Entry wrapper: `python -m audition` → pipeline.audition.main()."""
from __future__ import annotations

from pipeline.audition import main

if __name__ == "__main__":
    raise SystemExit(main())

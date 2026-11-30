"""API package: FastAPI app + in-process render worker + SSE."""
from .app import create_app

__all__ = ["create_app"]

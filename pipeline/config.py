"""Config — đọc .env + presets/providers.yaml.

Ưu tiên biến môi trường thật (os.environ) hơn file .env. Không log/không trả key ra ngoài.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .constants import DEFAULT_STYLE

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def load_providers(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


@dataclass
class Config:
    gemini_api_key: str = ""
    tts_provider: str = "gemini"
    tts_model: str = "gemini-3.8-flash-tts"
    tts_voice: str = ""
    tts_style: str = DEFAULT_STYLE
    tts_concurrency: int = 2
    asr_provider: str = "gemini"
    asr_model: str = "gemini-3.5-transcribe"
    text_provider: str = "gemini"
    text_model: str = "gemini-3.5-flash-lite"
    takes_default: int = 3
    takes_max: int = 5
    music_path: str = "music/default.m4a"
    providers: dict = field(default_factory=dict)
    voices: dict = field(default_factory=dict)

    @classmethod
    def load(
        cls,
        env_path: Path | None = None,
        providers_path: Path | None = None,
    ) -> "Config":
        env_path = env_path or REPO_ROOT / ".env"
        providers_path = providers_path or REPO_ROOT / "presets" / "providers.yaml"
        merged = {**load_env_file(env_path), **os.environ}
        providers = load_providers(providers_path)
        voices = load_providers(REPO_ROOT / "presets" / "voices.yaml")
        return cls(
            gemini_api_key=merged.get("GEMINI_API_KEY", ""),
            tts_provider=merged.get("TTS_PROVIDER", "gemini"),
            tts_model=merged.get("TTS_MODEL", "gemini-3.8-flash-tts"),
            tts_voice=merged.get("TTS_VOICE", ""),
            tts_style=merged.get("TTS_STYLE", DEFAULT_STYLE),
            tts_concurrency=int(merged.get("TTS_CONCURRENCY", "2")),
            asr_provider=merged.get("ASR_PROVIDER", "gemini"),
            asr_model=merged.get("ASR_MODEL", "gemini-3.5-transcribe"),
            text_provider=merged.get("TEXT_PROVIDER", "gemini"),
            text_model=merged.get("TEXT_MODEL", "gemini-3.5-flash-lite"),
            takes_default=int(merged.get("TAKES_DEFAULT", "3")),
            takes_max=int(merged.get("TAKES_MAX", "5")),
            music_path=merged.get("MUSIC_PATH", "music/default.m4a"),
            providers=providers,
            voices=voices,
        )

    def gemini(self, stage: str = "tts") -> dict:
        return self.providers.get("gemini", {}).get(stage, {})

    def gemini_pricing(self, stage: str = "tts") -> dict:
        return self.gemini(stage).get("pricing", {})

    def tts_pricing(self) -> dict:
        """Pricing theo model đang chọn: `tts_lite` nếu model có 'lite', ngược lại `tts`."""
        stage = "tts_lite" if "lite" in self.tts_model else "tts"
        pricing = self.gemini(stage).get("pricing", {})
        return pricing or self.gemini_pricing("tts")

    def text_pricing(self) -> dict:
        """Pricing của text model đang chọn trong `providers.yaml`."""
        return self.gemini("text").get("pricing", {})

    def gemini_base_url(self) -> str:
        return self.providers.get("gemini", {}).get(
            "base_url", "https://generativelanguage.googleapis.com"
        )

    def voice_id(self) -> str:
        """Giọng đã chốt: ưu tiên TTS_VOICE trong env, sau đó `selected` trong voices.yaml."""
        return self.tts_voice or self.voices.get("selected") or ""

    def voice_entry(self) -> dict:
        vid = self.voice_id()
        for entry in self.voices.get("voices", []):
            if entry.get("voice_id") == vid:
                return entry
        return {}

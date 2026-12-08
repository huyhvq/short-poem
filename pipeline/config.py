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
DEFAULT_CHAT_MAX_TOOL_ROUNDS = 12


def _parse_positive_int(raw: object, name: str) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"{name} phải là số nguyên >= 1 (nhận được {raw!r})")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        try:
            value = int(raw.strip())
        except ValueError as exc:
            raise ValueError(
                f"{name} phải là số nguyên >= 1 (nhận được {raw!r})"
            ) from exc
    else:
        raise ValueError(f"{name} phải là số nguyên >= 1 (nhận được {raw!r})")
    if value < 1:
        raise ValueError(f"{name} phải >= 1 (nhận được {value})")
    return value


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
    text_max_output_tokens: int = 65536
    text_temperature: float | None = None
    chat_provider: str = "gemini"
    chat_model: str = ""
    chat_max_output_tokens: int = 65536
    chat_temperature: float | None = None
    chat_max_tool_rounds: int = DEFAULT_CHAT_MAX_TOOL_ROUNDS
    takes_default: int = 3
    takes_max: int = 5
    music_path: str = "music/default.m4a"
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_session_secret: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_allowed_groups: tuple[str, ...] = ()
    oidc_session_ttl_sec: int = 604800
    app_base_url: str = ""
    providers: dict = field(default_factory=dict)
    voices: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.chat_max_tool_rounds = _parse_positive_int(
            self.chat_max_tool_rounds, "chat_max_tool_rounds"
        )

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer_url.strip())

    def resolved_oidc_scopes(self) -> str:
        scopes = [s for s in self.oidc_scopes.split() if s]
        for required in ("openid",):
            if required not in scopes:
                scopes.insert(0, required)
        if self.oidc_allowed_groups and "groups" not in scopes:
            scopes.append("groups")
        return " ".join(scopes)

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
        gemini_cfg = providers.get("gemini") or {}
        tts_cfg = gemini_cfg.get("tts") or {}
        asr_cfg = gemini_cfg.get("asr") or {}
        text_cfg = gemini_cfg.get("text") or {}
        chat_cfg = gemini_cfg.get("chat") or {}
        raw_temp = merged.get("TEXT_TEMPERATURE", "")
        if raw_temp != "":
            text_temperature: float | None = float(raw_temp)
        elif text_cfg.get("temperature") is not None:
            text_temperature = float(text_cfg["temperature"])
        else:
            text_temperature = None
        raw_max_tokens = merged.get("TEXT_MAX_OUTPUT_TOKENS", "")
        text_max_output_tokens = int(
            raw_max_tokens
            if raw_max_tokens != ""
            else text_cfg.get("max_output_tokens", 65536)
        )
        text_model = merged.get("TEXT_MODEL") or str(
            text_cfg.get("model") or "gemini-3.5-flash-lite"
        )
        raw_chat_temp = merged.get("CHAT_TEMPERATURE", "")
        if raw_chat_temp != "":
            chat_temperature: float | None = float(raw_chat_temp)
        elif chat_cfg.get("temperature") is not None:
            chat_temperature = float(chat_cfg["temperature"])
        else:
            chat_temperature = text_temperature
        raw_chat_max_tokens = merged.get("CHAT_MAX_OUTPUT_TOKENS", "")
        if raw_chat_max_tokens != "":
            chat_max_output_tokens = int(raw_chat_max_tokens)
        elif chat_cfg.get("max_output_tokens") is not None:
            chat_max_output_tokens = int(chat_cfg["max_output_tokens"])
        else:
            chat_max_output_tokens = text_max_output_tokens
        chat_model = (
            merged.get("CHAT_MODEL")
            or str(chat_cfg.get("model") or "")
            or text_model
        )
        raw_chat_max_tool_rounds = merged.get("CHAT_MAX_TOOL_ROUNDS", "").strip()
        if raw_chat_max_tool_rounds != "":
            chat_max_tool_rounds = _parse_positive_int(
                raw_chat_max_tool_rounds, "CHAT_MAX_TOOL_ROUNDS"
            )
        elif chat_cfg.get("max_tool_rounds") is not None:
            chat_max_tool_rounds = _parse_positive_int(
                chat_cfg["max_tool_rounds"], "gemini.chat.max_tool_rounds"
            )
        else:
            chat_max_tool_rounds = DEFAULT_CHAT_MAX_TOOL_ROUNDS
        raw_allowed_groups = merged.get("OIDC_ALLOWED_GROUPS", "")
        oidc_allowed_groups = tuple(
            item.strip() for item in raw_allowed_groups.split(",") if item.strip()
        )
        raw_session_ttl = merged.get("OIDC_SESSION_TTL_SEC", "").strip()
        oidc_session_ttl_sec = int(raw_session_ttl) if raw_session_ttl else 604800
        return cls(
            gemini_api_key=merged.get("GEMINI_API_KEY", ""),
            tts_provider=merged.get("TTS_PROVIDER", "gemini"),
            tts_model=merged.get("TTS_MODEL")
            or str(tts_cfg.get("model") or "gemini-3.8-flash-tts"),
            tts_voice=merged.get("TTS_VOICE", ""),
            tts_style=merged.get("TTS_STYLE") or DEFAULT_STYLE,
            tts_concurrency=int(merged.get("TTS_CONCURRENCY", "2")),
            asr_provider=merged.get("ASR_PROVIDER", "gemini"),
            asr_model=merged.get("ASR_MODEL")
            or str(asr_cfg.get("model") or "gemini-3.5-transcribe"),
            text_provider=merged.get("TEXT_PROVIDER", "gemini"),
            text_model=text_model,
            text_max_output_tokens=text_max_output_tokens,
            text_temperature=text_temperature,
            chat_provider=merged.get("CHAT_PROVIDER") or "gemini",
            chat_model=chat_model,
            chat_max_output_tokens=chat_max_output_tokens,
            chat_temperature=chat_temperature,
            chat_max_tool_rounds=chat_max_tool_rounds,
            takes_default=int(merged.get("TAKES_DEFAULT", "3")),
            takes_max=int(merged.get("TAKES_MAX", "5")),
            music_path=merged.get("MUSIC_PATH", "music/default.m4a"),
            oidc_issuer_url=merged.get("OIDC_ISSUER_URL", "").strip().rstrip("/"),
            oidc_client_id=merged.get("OIDC_CLIENT_ID", "").strip(),
            oidc_client_secret=merged.get("OIDC_CLIENT_SECRET", "").strip(),
            oidc_session_secret=merged.get("OIDC_SESSION_SECRET", "").strip(),
            oidc_scopes=(merged.get("OIDC_SCOPES") or "openid profile email").strip(),
            oidc_allowed_groups=oidc_allowed_groups,
            oidc_session_ttl_sec=oidc_session_ttl_sec,
            app_base_url=merged.get("APP_BASE_URL", "").strip().rstrip("/"),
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
        """Pricing của text model đang chọn (ưu tiên map theo model, fallback `gemini.text`)."""
        text_cfg = self.gemini("text")
        per_model = (text_cfg.get("models") or {}).get(self.text_model) or {}
        return per_model.get("pricing") or text_cfg.get("pricing", {})

    def chat_pricing(self) -> dict:
        """Pricing của chat model đang chọn (ưu tiên map theo model, fallback `gemini.chat` rồi `gemini.text`)."""
        chat_cfg = self.gemini("chat")
        effective_model = self.chat_model or self.text_model
        per_model = (chat_cfg.get("models") or {}).get(effective_model) or {}
        pricing = per_model.get("pricing") or chat_cfg.get("pricing")
        if pricing:
            return pricing
        text_cfg = self.gemini("text")
        text_per_model = (text_cfg.get("models") or {}).get(effective_model) or {}
        return text_per_model.get("pricing") or text_cfg.get("pricing", {})

    def gemini_base_url(self) -> str:
        return self.providers.get("gemini", {}).get(
            "base_url", "https://generativelanguage.googleapis.com"
        )

    def voice_id(self) -> str:
        """Giọng đã chốt: ưu tiên TTS_VOICE trong env, sau đó `selected` trong voices.yaml."""
        return self.tts_voice or self.voices.get("selected") or ""

    def voice_entry(self, voice_id: str | None = None) -> dict:
        """Tra cứu metadata + `f0_band` theo `voice_id` (mặc định là giọng selected)."""
        vid = voice_id if voice_id is not None else self.voice_id()
        for entry in self.voices.get("voices", []):
            if entry.get("voice_id") == vid:
                return entry
        return {}

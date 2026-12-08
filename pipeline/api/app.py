"""FastAPI app cho console local (spec §API và UI).

Chỉ bind localhost ở `main.py`; không auth, không multi-tenant. Manifest vẫn là
source of truth — API chỉ đọc/ghi qua `JobStore` và worker.
"""
from __future__ import annotations

import secrets
import shutil
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..chat import build_chat_provider
from ..config import REPO_ROOT, Config
from ..constants import normalize_style_prompt
from ..jobstore import JobStore, ManifestError
from ..mix import MixPresetError, load_mix_book, resolve_mix_padding
from ..music import MusicPathError, normalize_music_choice
from ..normalize import validate_poem_limits
from ..recent import load_recent
from ..render import build_provider
from ..respell import DEFAULT_RESPELL_PATH, validate_respell_entries
from ..rhythm import RhythmPreset, load_rhythm_book
from ..rhythm_suggest import MARKUP_TAG_GUIDE, parse_emphasis_payload
from ..score import load_thresholds
from ..score_job import build_asr_provider
from ..spell import validate_angle_tags
from ..text import build_text_provider
from ..voices import (
    DEFAULT_AUDITION_DIR,
    DEFAULT_VOICES_PATH,
    decorate_voices_payload,
    load_voices_data,
)
from .auth import (
    PocketIDOIDCClient,
    SignedCookieCodec,
    build_auth_router,
    register_auth_middleware,
    validate_oidc_config,
)
from .controls_routes import router as controls_router
from .events import event_stream
from .paths import resolve_job_file
from .payload import enrich_job_payload
from .schemas import RenderRequest
from .worker import RenderWorker

MEDIA_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".json": "application/json",
    ".txt": "text/plain",
}
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _build_missing_providers(
    config: Config,
    tts_provider,
    asr_provider,
    text_provider,
    chat_provider=None,
):
    """Tạo provider từ Config khi không được inject; fail-fast nếu thiếu key."""
    if tts_provider is not None and asr_provider is not None and text_provider is not None:
        if chat_provider is None:
            if config.gemini_api_key:
                try:
                    chat_provider = build_chat_provider(config)
                except Exception as exc:  # noqa: BLE001 - ChatConfigError
                    raise RuntimeError(f"không tạo được chat provider: {exc}") from exc
            else:
                from ..fakes import FakeChatProvider

                chat_provider = FakeChatProvider()
        return tts_provider, asr_provider, text_provider, chat_provider

    if not config.gemini_api_key:
        raise RuntimeError(
            "thiếu GEMINI_API_KEY: inject provider giả cho test hoặc set "
            "GEMINI_API_KEY trong .env / biến môi trường để chạy provider Gemini."
        )

    if tts_provider is None:
        try:
            tts_provider = build_provider(config)
        except (ValueError, KeyError) as exc:
            raise RuntimeError(f"không tạo được TTS provider: {exc}") from exc
    if asr_provider is None:
        try:
            asr_provider = build_asr_provider(config)
        except Exception as exc:  # noqa: BLE001 - ASRConfigError/ValueError
            raise RuntimeError(f"không tạo được ASR provider: {exc}") from exc
    if text_provider is None:
        try:
            text_provider = build_text_provider(config)
        except Exception as exc:  # noqa: BLE001 - TextConfigError
            raise RuntimeError(f"không tạo được text provider: {exc}") from exc
    if chat_provider is None:
        try:
            chat_provider = build_chat_provider(config)
        except Exception as exc:  # noqa: BLE001 - ChatConfigError
            raise RuntimeError(f"không tạo được chat provider: {exc}") from exc
    return tts_provider, asr_provider, text_provider, chat_provider


def create_app(
    *,
    config: Config | None = None,
    tts_provider=None,
    asr_provider=None,
    text_provider=None,
    chat_provider=None,
    jobs_root: str | Path = "jobs",
    cache_root: str | Path = "cache",
    mix_book=None,
    thresholds: dict | None = None,
    music_path: str | Path | None = None,
    music_dir: str | Path | None = None,
    audition_dir: str | Path | None = None,
    voices_path: str | Path | None = None,
    respell_path: str | Path | None = None,
    voice_catalog_fetcher=None,
    oidc_http_client=None,
    start_worker: bool = True,
) -> FastAPI:
    config = config or Config.load()
    validate_oidc_config(config)
    from ..chat_store import attach_session_to_job, validate_session_id
    from .chat_routes import router as chat_router
    voices_path_p = Path(voices_path) if voices_path is not None else DEFAULT_VOICES_PATH
    if voices_path is not None:
        config = replace(config, voices=load_voices_data(voices_path_p))

    tts_provider, asr_provider, text_provider, chat_provider = _build_missing_providers(
        config, tts_provider, asr_provider, text_provider, chat_provider
    )
    mix_book = mix_book or load_mix_book()
    rhythm_book = load_rhythm_book()
    thresholds = thresholds or load_thresholds()
    jobs_root = Path(jobs_root)
    cache_root = Path(cache_root)
    music = str(music_path if music_path is not None else config.music_path)
    music_dir_p = Path(music_dir) if music_dir is not None else (REPO_ROOT / "music")
    audition_dir_p = Path(audition_dir) if audition_dir is not None else DEFAULT_AUDITION_DIR
    respell_path_p = Path(respell_path) if respell_path is not None else DEFAULT_RESPELL_PATH

    worker = RenderWorker(
        config=config,
        tts_provider=tts_provider,
        asr_provider=asr_provider,
        jobs_root=jobs_root,
        cache_root=cache_root,
        mix_book=mix_book,
        rhythm_book=rhythm_book,
        thresholds=thresholds,
        music_path=music,
        music_dir=music_dir_p,
        respell_path=respell_path_p,
    )

    oidc_client = PocketIDOIDCClient(config, http_client=oidc_http_client)
    cookie_codec = (
        SignedCookieCodec(config.oidc_session_secret)
        if config.oidc_enabled
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            await worker.start()
        try:
            yield
        finally:
            if start_worker:
                await worker.stop()
            await oidc_client.aclose()
            for provider in (tts_provider, asr_provider, text_provider, chat_provider):
                aclose = getattr(provider, "aclose", None)
                if callable(aclose):
                    await aclose()

    app = FastAPI(title="short-poem", lifespan=lifespan)
    register_auth_middleware(app, config, cookie_codec)

    app.state.config = config
    app.state.tts_provider = tts_provider
    app.state.asr_provider = asr_provider
    app.state.text_provider = text_provider
    app.state.chat_provider = chat_provider
    app.state.jobs_root = jobs_root
    app.state.cache_root = cache_root
    app.state.mix_book = mix_book
    app.state.rhythm_book = rhythm_book
    app.state.thresholds = thresholds
    app.state.music_path = music
    app.state.music_dir = music_dir_p
    app.state.audition_dir = audition_dir_p
    app.state.voices_path = voices_path_p
    app.state.respell_path = respell_path_p
    app.state.voice_catalog_fetcher = voice_catalog_fetcher
    app.state.oidc_client = oidc_client
    app.state.worker = worker

    def _job_store(job_id: str) -> JobStore:
        return JobStore(jobs_root / job_id)

    @app.post("/api/render", status_code=202)
    async def render(body: RenderRequest, request: Request):
        if not body.poem or not body.poem.strip():
            raise HTTPException(status_code=400, detail="poem không được rỗng")
        try:
            respell_map = validate_respell_entries(body.respell)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"respell không hợp lệ: {exc}") from exc
        try:
            validate_poem_limits(body.poem, respell_map=respell_map)
            validate_angle_tags(body.poem)
            if body.speech_text and body.speech_text.strip():
                validate_angle_tags(body.speech_text)
                validate_poem_limits(body.speech_text)
            if body.intro and body.intro_text:
                validate_angle_tags(body.intro_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        takes = worker.resolve_takes(body)
        if takes < 1 or takes > config.takes_max:
            raise HTTPException(
                status_code=400,
                detail=f"takes phải trong 1..{config.takes_max}, nhận {takes}",
            )
        if body.rhythm is not None and body.rhythm not in rhythm_book.presets:
            raise HTTPException(
                status_code=400,
                detail=f"không có Preset nhịp {body.rhythm!r} "
                f"(đã có: {sorted(rhythm_book.presets)})",
            )
        if body.rhythm_config is not None:
            try:
                RhythmPreset.from_dict(
                    str(body.rhythm_config.get("name") or body.rhythm or "custom"),
                    body.rhythm_config,
                )
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"rhythm_config không hợp lệ: {exc}") from exc
        if body.emphasis is not None:
            try:
                parse_emphasis_payload(body.emphasis)
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"emphasis không hợp lệ: {exc}") from exc
        if body.mix_preset is not None and body.mix_preset not in mix_book.presets:
            raise HTTPException(
                status_code=400,
                detail=f"không có Preset mix {body.mix_preset!r} "
                f"(đã có: {sorted(mix_book.presets)})",
            )
        mix_preset = body.mix_preset or mix_book.selected
        selected_mix_preset = mix_book.get(mix_preset)
        try:
            intro_delay_sec, outro_tail_sec, _ = resolve_mix_padding(
                selected_mix_preset,
                intro_delay_sec=body.intro_delay_sec,
                outro_tail_sec=body.outro_tail_sec,
            )
        except MixPresetError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            job_music, _disk_music = normalize_music_choice(
                body.music, music_dir=music_dir_p, default_music=music
            )
        except (MusicPathError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=f"nhạc nền không hợp lệ: {exc}") from exc

        if body.chat_session_id is not None:
            try:
                validate_session_id(body.chat_session_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        job_id = f"job-{secrets.token_hex(4)}"
        while (jobs_root / job_id).exists():
            job_id = f"job-{secrets.token_hex(4)}"
        job_dir = jobs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        active_config = app.state.config
        voice = worker.resolve_voice(body)
        style = normalize_style_prompt(
            body.style,
            fallback=active_config.tts_style,
        )
        rhythm = body.rhythm or rhythm_book.selected

        user = getattr(request.state, "user", None)
        owner_fields = {"created_by": user.to_owner_dict()} if user is not None else {}

        store = JobStore(job_dir)
        store.create(
            job_id=job_id,
            title=body.title,
            author=body.author,
            voice=voice,
            style=style,
            takes_requested=takes,
            rhythm=rhythm,
            rhythm_config=body.rhythm_config,
            respell=respell_map,
            apply_global_respell=bool(body.apply_global_respell),
            speech_text_edited=bool(body.speech_text and body.speech_text.strip()),
            emphasis=body.emphasis,
            mix_preset=mix_preset,
            music=job_music,
            intro_delay_sec=intro_delay_sec,
            outro_tail_sec=outro_tail_sec,
            intro={
                "enabled": bool(body.intro),
                "text": body.intro_text or "",
                "style": normalize_style_prompt(body.intro_style, fallback="")
                if body.intro_style and body.intro_style.strip()
                else "",
                "audio": None,
                "cost": 0.0,
                "cost_usd": 0.0,
            },
            worker_finished=False,
            state="queued",
            **owner_fields,
        )
        store.write_text("poem.txt", body.poem)
        chat_session_attached: bool | None = None
        if body.chat_session_id is not None:
            try:
                chat_session_attached = attach_session_to_job(
                    jobs_root,
                    body.chat_session_id,
                    job_id,
                    expected_owner_sub=user.sub if user is not None else None,
                )
            except PermissionError as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except ValueError as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        queued_body = body.model_copy(
            update={
                "music": job_music,
                "respell": respell_map,
                "intro_delay_sec": intro_delay_sec,
                "outro_tail_sec": outro_tail_sec,
            }
        )
        await worker.submit(job_id, queued_body)

        response_content = {
            "job_id": job_id,
            "state": "queued",
            "events_url": f"/api/jobs/{job_id}/events",
            "self_url": f"/api/jobs/{job_id}",
        }
        if chat_session_attached is not None:
            response_content["chat_session_attached"] = chat_session_attached

        return JSONResponse(status_code=202, content=response_content)

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        store = _job_store(job_id)
        if not store.exists:
            raise HTTPException(status_code=404, detail=f"không có Job {job_id!r}")
        try:
            manifest = store.read()
        except ManifestError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        return enrich_job_payload(job_id, manifest)

    @app.get("/api/jobs/{job_id}/events")
    async def get_events(job_id: str):
        store = _job_store(job_id)
        if not store.exists:
            raise HTTPException(status_code=404, detail=f"không có Job {job_id!r}")
        return StreamingResponse(
            event_stream(store),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/jobs")
    async def list_jobs(
        limit: int = Query(20, ge=0),
        q: str = Query(""),
        state: str = Query(""),
    ):
        entries = load_recent(jobs_root, limit=limit, query=q, state=state)
        jobs = []
        for entry in entries:
            item = {
                "job_id": entry.job_id,
                "state": entry.state,
                "title": entry.title,
                "author": entry.author,
                "voice": entry.voice,
                "mix_preset": entry.mix_preset,
                "music": entry.music,
                "selected_mode": entry.selected_mode,
                "cost_usd": entry.cost_usd,
                "created_at": entry.created_at,
                "url": f"/api/jobs/{entry.job_id}",
            }
            if entry.error:
                item["error"] = entry.error
            if entry.created_by:
                item["created_by"] = entry.created_by
            jobs.append(item)
        return {"jobs": jobs}

    @app.get("/api/presets")
    async def get_presets():
        active_config = app.state.config
        rhythm_presets = []
        for preset in rhythm_book.presets.values():
            rhythm_presets.append(
                {
                    "name": preset.name,
                    "label": preset.label,
                    "caesura": {
                        meter: {key: list(values) for key, values in table.items()}
                        for meter, table in preset.caesura.items()
                    },
                    "pause_seconds": dict(preset.pause_seconds),
                }
            )
        mix_presets = [
            {
                "name": preset.name,
                "label": preset.label,
                "music_db": preset.music_db,
                "intro_delay_sec": preset.intro_delay_sec,
                "outro_tail_sec": preset.outro_tail_sec,
            }
            for preset in mix_book.presets.values()
        ]
        return {
            "rhythm": {
                "selected": rhythm_book.selected,
                "presets": rhythm_presets,
            },
            "markup_guide": MARKUP_TAG_GUIDE,
            "mix": {"selected": mix_book.selected, "presets": mix_presets},
            "voices": decorate_voices_payload(
                active_config.voices,
                selected_voice=active_config.voice_id(),
                audition_dir=audition_dir_p,
            ),
            "takes": {
                "default": active_config.takes_default,
                "max": active_config.takes_max,
            },
            "capabilities": {
                "tts": asdict(tts_provider.capabilities),
                "asr": asdict(asr_provider.capabilities),
                "text": asdict(text_provider.capabilities),
            },
        }

    @app.get("/api/health")
    async def get_health(request: Request):
        ffmpeg_ready = bool(shutil.which("ffmpeg"))
        music_ready = Path(music).exists()
        provider_key = bool(config.gemini_api_key)
        status = "ok" if (ffmpeg_ready and music_ready and provider_key) else "degraded"
        if config.oidc_enabled and getattr(request.state, "user", None) is None:
            return {"status": status}
        return {
            "ffmpeg": ffmpeg_ready,
            "music_ready": music_ready,
            "provider_key": provider_key,
            "status": status,
        }

    @app.get("/api/jobs/{job_id}/files/{filename:path}")
    async def get_job_file(job_id: str, filename: str):
        try:
            target = resolve_job_file(jobs_root, job_id, filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
        return FileResponse(target, media_type=media_type)

    app.include_router(build_auth_router(oidc_client, cookie_codec, config))
    app.include_router(controls_router)
    app.include_router(chat_router)

    @app.get("/", include_in_schema=False)
    async def get_console_index(request: Request):
        if config.oidc_enabled and getattr(request.state, "user", None) is None:
            return FileResponse(
                STATIC_DIR / "login.html",
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-store"},
            )
        if config.oidc_enabled:
            return FileResponse(
                STATIC_DIR / "index.html",
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-store"},
            )
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app

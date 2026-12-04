"""Route điều khiển **Job** (ticket #09): preview, Dẫn thơ, append Take, chọn Take.

Logic nằm ở `pipeline/controls.py`; module này chỉ map HTTP ↔ controls và giữ
cùng một shape Job payload với `GET /api/jobs/{id}`.
"""
from __future__ import annotations

from dataclasses import replace
from email import policy as email_policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..audition import SAMPLE_LINE, filter_candidates, list_voices, synthesize_audition_samples
from ..cache import TTSCache
from ..controls import (
    ControlsError,
    JobBusyError,
    append_takes,
    delete_job,
    job_preview,
    preview_poem,
    remix_job,
    replace_intro_audio,
    replace_take_audio,
    retry_intro_and_mix,
    retry_score_and_mix,
    select_take,
    suggest_intro_draft,
    suggest_intro_for_job,
    suggest_rhythm_draft,
)
from ..intro import IntroJobError, IntroSuggestionError
from ..jobstore import JobStore
from ..manual_audio import (
    MAX_UPLOAD_BYTES as MAX_AUDIO_UPLOAD_BYTES,
    AudioEditError,
    AudioTooLargeError,
)
from ..mix import MixPresetError, validate_padding_sec
from ..music import (
    MAX_MUSIC_UPLOAD_BYTES,
    MUSIC_MEDIA_TYPES,
    MusicConflictError,
    MusicPathError,
    delete_music_track,
    list_music_tracks,
    normalize_music_choice,
    resolve_disk_music_path,
    resolve_music_file,
    unique_music_path,
)
from ..respell import load_global_respell, save_global_respell
from ..retry import ProviderHTTPError
from ..rhythm_suggest import RhythmSuggestionError
from ..voices import (
    decorate_voices_payload,
    resolve_voice_sample_file,
    upsert_voice_entry,
    validate_voice_id,
)
from .paths import resolve_job_dir
from .payload import enrich_job_payload

router = APIRouter(prefix="/api")


class PreviewRequest(BaseModel):
    poem: str
    title: str = ""
    author: str = ""
    rhythm: str | None = None
    rhythm_config: dict | None = None
    respell: dict[str, str] | None = None
    apply_global_respell: bool = True
    speech_text: str | None = None
    emphasis: list[dict] | None = None
    takes: int = 1


class RhythmSuggestRequest(BaseModel):
    poem: str
    title: str = ""
    author: str = ""
    respell: dict[str, str] | None = None
    apply_global_respell: bool = True
    takes: int = 1


class IntroSuggestRequest(BaseModel):
    poem: str
    title: str = ""
    author: str = ""
    style: str = ""


class JobPreviewRequest(BaseModel):
    poem: str | None = None
    title: str | None = None
    author: str | None = None
    rhythm: str | None = None
    rhythm_config: dict | None = None
    respell: dict[str, str] | None = None
    apply_global_respell: bool | None = None
    speech_text: str | None = None
    emphasis: list[dict] | None = None
    takes: int | None = None


class JobIntroSuggestRequest(BaseModel):
    poem: str | None = None
    title: str | None = None
    author: str | None = None
    style: str | None = None


class IntroRetryRequest(BaseModel):
    text: str | None = None
    intro_style: str | None = None
    mix_preset: str | None = None
    music: str | None = None
    intro_delay_sec: float | None = None
    outro_tail_sec: float | None = None


class SelectRequest(BaseModel):
    take_index: int
    mix_preset: str | None = None
    music: str | None = None
    intro_delay_sec: float | None = None
    outro_tail_sec: float | None = None


class RemixRequest(BaseModel):
    mix_preset: str | None = None
    music: str | None = None
    intro_delay_sec: float | None = None
    outro_tail_sec: float | None = None


class RetryScoreRequest(BaseModel):
    force_asr: bool = False


class RespellUpdateRequest(BaseModel):
    entries: dict[str, str]


class VoiceAuditionRequest(BaseModel):
    voice_id: str
    style: str | None = None
    sample: str | None = None


class VoiceSaveRequest(BaseModel):
    voice_id: str
    label: str
    f0_band: list[float]
    gender: str = ""
    pitch: str = ""
    notes: str = ""
    model: str | None = None
    select: bool = False


class AppendTakesRequest(BaseModel):
    count: int = 1
    bypass_cache: bool = False


# ---------------------------------------------------------------- helpers


def _state(request: Request):
    return request.app.state


def _price_info(state) -> dict:
    config = state.config
    return {"model": config.tts_model, "pricing": config.tts_pricing()}


def _capabilities(state):
    return getattr(state.tts_provider, "capabilities", None)


def _job_dir(request: Request, job_id: str) -> Path:
    try:
        return resolve_job_dir(_state(request).jobs_root, job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _job_payload(request: Request, job_id: str, manifest: dict) -> dict:
    return enrich_job_payload(job_id, manifest)


def _validate_takes(state, takes: int, *, total: int = 0) -> int:
    maximum = state.config.takes_max
    if takes < 1 or total + takes > maximum:
        raise HTTPException(
            status_code=400,
            detail=(
                f"số Take phải >= 1 và tổng không vượt {maximum}, "
                f"nhận thêm {takes} trên tổng {total}"
            ),
        )
    return takes


def _validate_mix_preset(state, name: str | None) -> None:
    if name is not None and name not in state.mix_book.presets:
        raise HTTPException(
            status_code=400,
            detail=(
                f"không có Preset mix {name!r} "
                f"(đã có: {sorted(state.mix_book.presets)})"
            ),
        )


def _validate_mix_padding(
    intro_delay_sec: float | None, outro_tail_sec: float | None
) -> None:
    try:
        if intro_delay_sec is not None:
            validate_padding_sec(intro_delay_sec, "intro_delay_sec")
        if outro_tail_sec is not None:
            validate_padding_sec(outro_tail_sec, "outro_tail_sec")
    except MixPresetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validate_rhythm(state, name: str | None) -> None:
    if name is not None and name not in state.rhythm_book.presets:
        raise HTTPException(
            status_code=400,
            detail=(
                f"không có Preset nhịp {name!r} "
                f"(đã có: {sorted(state.rhythm_book.presets)})"
            ),
        )


def _raise_http(exc: Exception, *, request: Request | None = None, job_id: str | None = None):
    """Map exception của controls/provider sang HTTP rõ ràng cho UI."""
    if isinstance(exc, JobBusyError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, ControlsError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, (IntroSuggestionError, RhythmSuggestionError)):
        detail: dict = {"message": str(exc)}
        if exc.result is not None and exc.result.cost is not None:
            detail["cost_usd"] = exc.result.cost.usd
        raise HTTPException(status_code=422, detail=detail) from exc
    if isinstance(exc, IntroJobError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, ProviderHTTPError):
        status = int(getattr(exc, "status", 0) or 0)
        code = 429 if status == 429 else (504 if status == 0 else 502)
        detail = {"message": str(exc), "provider_status": status}
        if request is not None and job_id is not None:
            try:
                manifest = JobStore(_state(request).jobs_root / job_id).read()
                detail["job"] = _job_payload(request, job_id, manifest)
            except Exception:  # noqa: BLE001 - payload lỗi không che lỗi gốc
                pass
        raise HTTPException(status_code=code, detail=detail) from exc
    if isinstance(exc, AudioTooLargeError):
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if isinstance(exc, AudioEditError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, (KeyError, ValueError)):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


def _resolve_job_music(
    state, manifest: dict, requested_music: str | None
) -> tuple[str | None, str]:
    """Giữ `manifest["music"]` nếu không truyền nhạc mới; validate mọi nhạc mới trong `music_dir`."""
    saved_music = manifest.get("music")
    fallback = saved_music or state.music_path
    if requested_music is None or not str(requested_music).strip():
        disk_path = resolve_disk_music_path(
            fallback, music_dir=state.music_dir, fallback=state.music_path
        )
        return (str(saved_music) if saved_music else None), disk_path
    try:
        manifest_value, disk_path = normalize_music_choice(
            requested_music, music_dir=state.music_dir, default_music=state.music_path
        )
    except (MusicPathError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return manifest_value, disk_path


_MULTIPART_OVERHEAD_BYTES = 1024 * 1024


async def _read_upload_body(request: Request, max_bytes: int) -> bytes:
    """Đọc raw multipart body với trần `max_bytes` + overhead header."""
    limit = max_bytes + _MULTIPART_OVERHEAD_BYTES
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > limit:
                raise HTTPException(
                    status_code=413,
                    detail=f"file upload vượt quá giới hạn {max_bytes // (1024 * 1024)} MB",
                )
        except ValueError:
            pass
    raw_body = await request.body()
    if len(raw_body) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"file upload vượt quá giới hạn {max_bytes // (1024 * 1024)} MB",
        )
    return raw_body


def _extract_uploaded_part(
    content_type: str,
    raw_body: bytes,
    *,
    max_bytes: int,
    kind: str,
) -> tuple[str, bytes]:
    if "multipart/form-data" not in content_type.lower():
        raise HTTPException(
            status_code=400, detail="cần multipart/form-data với field `file`"
        )
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
    message = BytesParser(policy=email_policy.default).parsebytes(header + raw_body)
    if not message.is_multipart():
        raise HTTPException(status_code=400, detail="dữ liệu multipart không hợp lệ")

    chosen = None
    for part in message.iter_parts():
        if part.get_filename():
            chosen = part
            if part.get_param("name", header="content-disposition") == "file":
                break
    if chosen is None:
        raise HTTPException(status_code=400, detail=f"thiếu file {kind} upload")

    filename = chosen.get_filename() or ""
    payload = chosen.get_payload(decode=True)
    if not payload:
        raise HTTPException(status_code=400, detail=f"file {kind} upload rỗng")
    if len(payload) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"file {kind} vượt quá giới hạn {max_bytes // (1024 * 1024)} MB",
        )
    return filename, payload


def _extract_uploaded_music(content_type: str, raw_body: bytes) -> tuple[str, bytes]:
    return _extract_uploaded_part(
        content_type, raw_body, max_bytes=MAX_MUSIC_UPLOAD_BYTES, kind="nhạc"
    )


def _extract_uploaded_audio(content_type: str, raw_body: bytes) -> tuple[str, bytes]:
    return _extract_uploaded_part(
        content_type, raw_body, max_bytes=MAX_AUDIO_UPLOAD_BYTES, kind="audio"
    )


# ---------------------------------------------------------------- preview (0đ) & Respell


@router.get("/respell")
async def get_global_respell(request: Request):
    entries = load_global_respell(_state(request).respell_path)
    return {
        "entries": entries,
        "items": [{"source": k, "target": v} for k, v in entries.items()],
    }


@router.put("/respell")
async def put_global_respell(body: RespellUpdateRequest, request: Request):
    try:
        entries = save_global_respell(body.entries, _state(request).respell_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "entries": entries,
        "items": [{"source": k, "target": v} for k, v in entries.items()],
    }


@router.post("/preview")
async def post_preview(body: PreviewRequest, request: Request):
    state = _state(request)
    if not body.poem or not body.poem.strip():
        raise HTTPException(status_code=400, detail="poem không được rỗng")
    _validate_takes(state, body.takes)
    _validate_rhythm(state, body.rhythm)
    try:
        return preview_poem(
            body.poem,
            title=body.title,
            author=body.author,
            rhythm=body.rhythm,
            rhythm_config=body.rhythm_config,
            respell=body.respell,
            apply_global_respell=body.apply_global_respell,
            global_respell_path=state.respell_path,
            speech_text=body.speech_text,
            emphasis=body.emphasis,
            takes=body.takes,
            capabilities=_capabilities(state),
            price_info=_price_info(state),
        )
    except Exception as exc:  # noqa: BLE001 - map lỗi normalize/preset
        _raise_http(exc)


@router.post("/rhythm/suggest")
async def post_rhythm_suggest(body: RhythmSuggestRequest, request: Request):
    state = _state(request)
    if not body.poem or not body.poem.strip():
        raise HTTPException(status_code=400, detail="poem không được rỗng")
    _validate_takes(state, body.takes)
    try:
        return await suggest_rhythm_draft(
            state.text_provider,
            body.poem,
            title=body.title,
            author=body.author,
            rhythm_book=state.rhythm_book,
            respell=body.respell,
            apply_global_respell=body.apply_global_respell,
            global_respell_path=state.respell_path,
            takes=body.takes,
            capabilities=_capabilities(state),
            price_info=_price_info(state),
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)


@router.post("/jobs/{job_id}/normalize-preview")
async def post_job_preview(job_id: str, body: JobPreviewRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    if body.takes is not None:
        _validate_takes(state, body.takes)
    _validate_rhythm(state, body.rhythm)
    try:
        return job_preview(
            job_dir,
            poem=body.poem,
            title=body.title,
            author=body.author,
            rhythm=body.rhythm,
            rhythm_config=body.rhythm_config,
            respell=body.respell,
            apply_global_respell=body.apply_global_respell,
            global_respell_path=state.respell_path,
            speech_text=body.speech_text,
            emphasis=body.emphasis,
            takes=body.takes,
            capabilities=_capabilities(state),
            price_info=_price_info(state),
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)


# ---------------------------------------------------------------- Dẫn thơ


@router.post("/intro/suggest")
async def post_intro_suggest(body: IntroSuggestRequest, request: Request):
    state = _state(request)
    if not body.poem or not body.poem.strip():
        raise HTTPException(status_code=400, detail="poem không được rỗng")
    try:
        return await suggest_intro_draft(
            state.text_provider,
            body.poem,
            title=body.title,
            author=body.author,
            style=body.style,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)


@router.post("/jobs/{job_id}/intro/suggest")
async def post_job_intro_suggest(
    job_id: str, body: JobIntroSuggestRequest, request: Request
):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    try:
        result = await suggest_intro_for_job(
            job_dir,
            state.text_provider,
            poem=body.poem,
            title=body.title,
            author=body.author,
            style=body.style,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {
        "draft": result["draft"],
        "intro_style": result["intro_style"],
        "cost_usd": result["cost_usd"],
        "job": _job_payload(request, job_id, result["job"]),
    }


@router.post("/jobs/{job_id}/intro/retry")
async def post_intro_retry(job_id: str, body: IntroRetryRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    _validate_mix_preset(state, body.mix_preset)
    _validate_mix_padding(body.intro_delay_sec, body.outro_tail_sec)
    manifest_before = JobStore(job_dir).read()
    music_manifest, disk_music = _resolve_job_music(state, manifest_before, body.music)
    try:
        manifest = await retry_intro_and_mix(
            job_dir,
            tts_provider=state.tts_provider,
            text=body.text,
            intro_style=body.intro_style,
            preset=body.mix_preset,
            music_manifest=music_manifest,
            music_path=disk_music,
            intro_delay_sec=body.intro_delay_sec,
            outro_tail_sec=body.outro_tail_sec,
            cache=TTSCache(state.cache_root),
            bypass_cache=True,
        )
    except Exception as exc:  # noqa: BLE001 - Dẫn thơ lỗi vẫn giữ Takes
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


@router.post("/jobs/{job_id}/intro/audio")
async def post_intro_audio(job_id: str, request: Request):
    """Thay `intro.wav` bằng file người dùng sửa tay (multipart field `file`)."""
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    manifest_before = JobStore(job_dir).read()
    _music_manifest, disk_music = _resolve_job_music(state, manifest_before, None)
    raw_body = await _read_upload_body(request, MAX_AUDIO_UPLOAD_BYTES)
    filename, payload = _extract_uploaded_audio(
        request.headers.get("content-type", ""), raw_body
    )
    try:
        manifest = await replace_intro_audio(
            job_dir,
            data=payload,
            filename=filename,
            music_path=disk_music,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


# ---------------------------------------------------------------- Takes, Score, Remix & Delete Job


@router.post("/jobs/{job_id}/takes")
async def post_append_takes(job_id: str, body: AppendTakesRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    try:
        manifest = JobStore(job_dir).read()
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    existing = len(manifest.get("takes") or [])
    _validate_takes(state, body.count, total=existing)
    try:
        updated = await append_takes(
            job_dir,
            tts_provider=state.tts_provider,
            count=body.count,
            cache=TTSCache(state.cache_root),
            bypass_cache=bool(body.bypass_cache),
            concurrency=state.config.tts_concurrency,
            asr_provider=state.asr_provider,
            voice_entry=state.config.voice_entry(manifest.get("voice")),
            thresholds=state.thresholds,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, updated)}


@router.post("/jobs/{job_id}/takes/{take_index}/audio")
async def post_take_audio(job_id: str, take_index: int, request: Request):
    """Thay `takeN.wav` bằng file người dùng sửa tay (multipart field `file`)."""
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    manifest_before = JobStore(job_dir).read()
    _music_manifest, disk_music = _resolve_job_music(state, manifest_before, None)
    raw_body = await _read_upload_body(request, MAX_AUDIO_UPLOAD_BYTES)
    filename, payload = _extract_uploaded_audio(
        request.headers.get("content-type", ""), raw_body
    )
    try:
        manifest = await replace_take_audio(
            job_dir,
            take_index=take_index,
            data=payload,
            filename=filename,
            music_path=disk_music,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


@router.post("/jobs/{job_id}/select")
async def post_select_take(job_id: str, body: SelectRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    _validate_mix_preset(state, body.mix_preset)
    _validate_mix_padding(body.intro_delay_sec, body.outro_tail_sec)
    manifest_before = JobStore(job_dir).read()
    music_manifest, disk_music = _resolve_job_music(state, manifest_before, body.music)
    try:
        manifest = await select_take(
            job_dir,
            take_index=body.take_index,
            preset=body.mix_preset,
            music_manifest=music_manifest,
            music_path=disk_music,
            intro_delay_sec=body.intro_delay_sec,
            outro_tail_sec=body.outro_tail_sec,
        )
    except Exception as exc:  # noqa: BLE001 - mix lỗi đã ghi vào stage mix
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


@router.post("/jobs/{job_id}/mix")
async def post_remix_job(job_id: str, body: RemixRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    _validate_mix_preset(state, body.mix_preset)
    _validate_mix_padding(body.intro_delay_sec, body.outro_tail_sec)
    manifest_before = JobStore(job_dir).read()
    music_manifest, disk_music = _resolve_job_music(state, manifest_before, body.music)
    try:
        manifest = await remix_job(
            job_dir,
            preset=body.mix_preset,
            music_manifest=music_manifest,
            music_path=disk_music,
            intro_delay_sec=body.intro_delay_sec,
            outro_tail_sec=body.outro_tail_sec,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


@router.post("/jobs/{job_id}/score")
async def post_retry_score(job_id: str, body: RetryScoreRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    manifest_before = JobStore(job_dir).read()
    _music_manifest, disk_music = _resolve_job_music(state, manifest_before, None)
    try:
        manifest = await retry_score_and_mix(
            job_dir,
            asr_provider=state.asr_provider,
            voice_entry=state.config.voice_entry(manifest_before.get("voice")),
            thresholds=state.thresholds,
            force_asr=bool(body.force_asr),
            music_path=disk_music,
            cache=TTSCache(state.cache_root),
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


@router.delete("/jobs/{job_id}")
async def delete_job_route(job_id: str, request: Request):
    state = _state(request)
    try:
        job_dir = resolve_job_dir(state.jobs_root, job_id, require_manifest=False)
        deleted_id = delete_job(job_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    return {"deleted": True, "job_id": deleted_id}


# ---------------------------------------------------------------- Kho nhạc nền (0đ)


@router.get("/music")
async def get_music_library(request: Request):
    state = _state(request)
    tracks = list_music_tracks(state.music_dir, default_music=state.music_path)
    return {"default": state.music_path, "tracks": tracks}


@router.post("/music", status_code=201)
async def upload_music_track(request: Request):
    state = _state(request)
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_MUSIC_UPLOAD_BYTES + 1024 * 1024:
                raise HTTPException(
                    status_code=413,
                    detail=f"file nhạc vượt quá giới hạn {MAX_MUSIC_UPLOAD_BYTES // (1024 * 1024)} MB",
                )
        except ValueError:
            pass
    raw_body = await request.body()
    if len(raw_body) > MAX_MUSIC_UPLOAD_BYTES + 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail=f"file nhạc vượt quá giới hạn {MAX_MUSIC_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    filename, payload = _extract_uploaded_music(
        request.headers.get("content-type", ""), raw_body
    )
    try:
        target = unique_music_path(state.music_dir, filename)
    except MusicPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    target.write_bytes(payload)
    return {
        "track": {
            "name": target.name,
            "path": f"music/{target.name}",
            "size_bytes": len(payload),
            "url": f"/api/music/{quote(target.name)}",
            "is_default": False,
        }
    }


@router.get("/music/{filename}")
async def get_music_file(filename: str, request: Request):
    state = _state(request)
    try:
        target = resolve_music_file(state.music_dir, filename)
    except MusicPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media_type = MUSIC_MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(target, media_type=media_type)


@router.delete("/music/{filename}")
async def delete_music_route(filename: str, request: Request):
    state = _state(request)
    try:
        deleted_name = delete_music_track(
            state.music_dir, filename, default_music=state.music_path
        )
    except MusicPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MusicConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"deleted": True, "name": deleted_name}


# ---------------------------------------------------------------- Đa Giọng & Audition


@router.get("/voices/catalog")
async def get_voice_catalog(
    request: Request,
    gender: str | None = Query(None),
    pitch: str | None = Query(None),
):
    state = _state(request)
    if state.voice_catalog_fetcher is not None:
        raw_voices = await state.voice_catalog_fetcher(gender=gender, pitch=pitch)
    else:
        if not state.config.gemini_api_key:
            raise HTTPException(
                status_code=400,
                detail="thiếu GEMINI_API_KEY để tải catalog giọng từ provider",
            )
        try:
            raw_voices = await list_voices(state.config, gender=gender, pitch=pitch)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"lỗi tải catalog giọng: {exc}") from exc

    filtered = filter_candidates(raw_voices, gender=gender, pitch=pitch)
    saved_ids = {
        str(v.get("voice_id") or "") for v in (state.config.voices.get("voices") or [])
    }
    out = []
    for item in filtered:
        vid = str(item.get("id") or item.get("voice_id") or "")
        out.append({**item, "id": vid, "saved": vid in saved_ids})
    return {"voices": out}


@router.post("/voices/audition")
async def post_voice_audition(body: VoiceAuditionRequest, request: Request):
    state = _state(request)
    try:
        voice_id = validate_voice_id(body.voice_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    sample_text = (body.sample or SAMPLE_LINE).strip() or SAMPLE_LINE
    style_text = (body.style or state.config.tts_style).strip() or state.config.tts_style
    results = await synthesize_audition_samples(
        state.tts_provider,
        [{"id": voice_id}],
        state.audition_dir,
        style=style_text,
        sample=sample_text,
        cache=TTSCache(state.cache_root),
    )
    entry = results[0] if results else {}
    if entry.get("error"):
        raise HTTPException(status_code=502, detail=str(entry["error"]))

    return {
        "voice_id": voice_id,
        "audio_url": f"/api/voices/samples/{quote(voice_id)}.wav",
        "duration_s": entry.get("duration_s"),
        "f0_median_hz": entry.get("f0_median_hz"),
        "suggested_f0_band": entry.get("suggested_f0_band"),
        "cost_usd": entry.get("cost_usd") or 0.0,
    }


@router.post("/voices")
async def post_save_voice(body: VoiceSaveRequest, request: Request):
    state = _state(request)
    try:
        updated_voices = upsert_voice_entry(
            {
                "voice_id": body.voice_id,
                "label": body.label,
                "f0_band": body.f0_band,
                "gender": body.gender,
                "pitch": body.pitch,
                "notes": body.notes,
                "model": body.model or state.config.tts_model,
            },
            path=state.voices_path,
            default_model=state.config.tts_model,
            select=body.select,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Hot-reload cấu hình giọng trên API + worker đang chạy (ADR-0011).
    state.config = replace(state.config, voices=updated_voices)
    state.worker.config = state.config
    return {
        "voices": decorate_voices_payload(
            updated_voices,
            selected_voice=state.config.voice_id(),
            audition_dir=state.audition_dir,
        )
    }


@router.get("/voices/samples/{filename}")
async def get_voice_sample(filename: str, request: Request):
    state = _state(request)
    try:
        target = resolve_voice_sample_file(state.audition_dir, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(target, media_type="audio/wav")

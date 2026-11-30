"""Route điều khiển **Job** (ticket #09): preview, Dẫn thơ, append Take, chọn Take.

Logic nằm ở `pipeline/controls.py`; module này chỉ map HTTP ↔ controls và giữ
cùng một shape Job payload với `GET /api/jobs/{id}`.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..cache import TTSCache
from ..controls import (
    ControlsError,
    JobBusyError,
    append_takes,
    job_preview,
    preview_poem,
    retry_intro_and_mix,
    select_take,
    suggest_intro_draft,
    suggest_intro_for_job,
)
from ..intro import IntroJobError, IntroSuggestionError
from ..jobstore import JobStore
from ..retry import ProviderHTTPError
from .paths import resolve_job_dir
from .payload import enrich_job_payload

router = APIRouter(prefix="/api")


class PreviewRequest(BaseModel):
    poem: str
    title: str = ""
    author: str = ""
    rhythm: str | None = None
    takes: int = 1


class IntroSuggestRequest(BaseModel):
    poem: str
    title: str = ""
    author: str = ""


class JobPreviewRequest(BaseModel):
    poem: str | None = None
    title: str | None = None
    author: str | None = None
    rhythm: str | None = None
    takes: int | None = None


class JobIntroSuggestRequest(BaseModel):
    poem: str | None = None
    title: str | None = None
    author: str | None = None


class IntroRetryRequest(BaseModel):
    text: str | None = None
    mix_preset: str | None = None
    music: str | None = None


class SelectRequest(BaseModel):
    take_index: int
    mix_preset: str | None = None
    music: str | None = None


class AppendTakesRequest(BaseModel):
    count: int = 1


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
    if isinstance(exc, IntroSuggestionError):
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
    if isinstance(exc, (KeyError, ValueError)):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


# ---------------------------------------------------------------- preview (0đ)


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
            takes=body.takes,
            capabilities=_capabilities(state),
            price_info=_price_info(state),
        )
    except Exception as exc:  # noqa: BLE001 - map lỗi normalize/preset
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
            state.text_provider, body.poem, title=body.title, author=body.author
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
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {
        "draft": result["draft"],
        "cost_usd": result["cost_usd"],
        "job": _job_payload(request, job_id, result["job"]),
    }


@router.post("/jobs/{job_id}/intro/retry")
async def post_intro_retry(job_id: str, body: IntroRetryRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    _validate_mix_preset(state, body.mix_preset)
    try:
        manifest = await retry_intro_and_mix(
            job_dir,
            tts_provider=state.tts_provider,
            text=body.text,
            preset=body.mix_preset,
            music_path=body.music or state.music_path,
        )
    except Exception as exc:  # noqa: BLE001 - Dẫn thơ lỗi vẫn giữ Takes
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}


# ---------------------------------------------------------------- Takes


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
            concurrency=state.config.tts_concurrency,
            asr_provider=state.asr_provider,
            voice_entry=state.config.voice_entry(),
            thresholds=state.thresholds,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, updated)}


@router.post("/jobs/{job_id}/select")
async def post_select_take(job_id: str, body: SelectRequest, request: Request):
    state = _state(request)
    job_dir = _job_dir(request, job_id)
    _validate_mix_preset(state, body.mix_preset)
    try:
        manifest = await select_take(
            job_dir,
            take_index=body.take_index,
            preset=body.mix_preset,
            music_path=body.music or state.music_path,
        )
    except Exception as exc:  # noqa: BLE001 - mix lỗi đã ghi vào stage mix
        _raise_http(exc, request=request, job_id=job_id)
    return {"job": _job_payload(request, job_id, manifest)}

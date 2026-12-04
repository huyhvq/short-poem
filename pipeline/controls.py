"""Lớp điều khiển dùng lại cho API — preview, append Take, chọn Take, Dẫn thơ.

Mọi thao tác đọc/ghi manifest qua `JobStore`; chỉ stage được yêu cầu mới gọi provider.
Preview và remix là 0đ; append Take gọi đúng số TTS được yêu cầu; retry Dẫn thơ chỉ
render lại intro và giữ nguyên Take (ADR-0001, ADR-0005).
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
from pathlib import Path

from .intro import IntroSuggestionError, retry_intro, suggest_intro
from .audio import pcm_to_wav_bytes, wav_duration_s
from .jobstore import (
    JobStore,
    ManifestError,
    cost_breakdown,
    infer_state,
    new_stage,
    stage_finished,
    utc_now,
)
from .manual_audio import (
    CANONICAL_CHANNELS,
    CANONICAL_SAMPLE_RATE,
    CANONICAL_SAMPWIDTH,
    atomic_write_bytes,
    backup_original,
    decode_to_canonical_pcm,
    intro_audio_filename,
    take_audio_filename,
)
from .mix import mix_job, validate_padding_sec
from .preview import build_preview
from .render import render_takes, take_manifest_entry, write_take_wav
from .respell import validate_respell_entries
from .rhythm import RhythmPreset, load_rhythm_book
from .rhythm_suggest import (
    MARKUP_TAG_GUIDE,
    format_markup_tags_payload,
    parse_emphasis_payload,
    suggest_rhythm,
)
from .score_job import score_job
from .types import TextResult, attempt_cost_usd, make_attempt_entries

BUSY_STATES = ("queued", "running")


class ControlsError(RuntimeError):
    """Job/Take/request không hợp lệ cho thao tác điều khiển."""


class JobBusyError(ControlsError):
    """Job đang queued/running; không thể điều khiển cho tới khi render xong."""


# ---------------------------------------------------------------- helpers


def _read_manifest(job_dir: Path) -> tuple[JobStore, dict]:
    store = JobStore(job_dir)
    try:
        return store, store.read()
    except ManifestError as exc:
        raise ControlsError(str(exc)) from exc


def _ensure_idle(manifest: dict, job_dir: Path) -> None:
    state = manifest.get("state")
    if state in BUSY_STATES:
        raise JobBusyError(
            f"Job {job_dir} đang {state}; chờ render xong rồi thao tác."
        )


def _resolve_poem(job_dir: Path, poem: str | None) -> str:
    if poem is not None:
        return poem
    path = job_dir / "poem.txt"
    if not path.exists():
        raise ControlsError(f"thiếu poem.txt trong Job: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ControlsError(f"không đọc được poem.txt: {exc}") from exc


def _provider_identity(provider) -> tuple[str, str]:
    """(provider name, model) của một adapter, dùng cho cost log."""
    return (
        str(getattr(provider, "name", "") or ""),
        str(getattr(provider, "model", "") or ""),
    )


def _take_provider_context(manifest: dict) -> tuple[str, str | None, str, str]:
    """Giọng/Style/Provider/model của Job, ưu tiên Take đã có rồi tới manifest."""
    takes = manifest.get("takes") or []
    first = (takes[0].get("provider") or {}) if takes else {}
    voice = first.get("voice") or manifest.get("voice") or ""
    style = first.get("style") if "style" in first else manifest.get("style")
    provider_name = first.get("name") or manifest.get("provider") or "gemini"
    model = first.get("model") or manifest.get("model") or ""
    return str(voice), style, str(provider_name), str(model)


def _record_text_result(
    store: JobStore,
    result: TextResult,
    *,
    provider_name: str,
    model: str,
    draft: str | None = None,
    intro_style: str | None = None,
) -> dict:
    """Cộng cost text vào manifest + cost log; tuỳ chọn lưu draft & intro_style vào intro."""
    billed = result.cost.usd if result.cost else 0.0
    attempt_cost = attempt_cost_usd(result.attempts, billed)
    entries = make_attempt_entries(
        result.attempts,
        stage="text",
        provider=provider_name,
        model=model,
        fallback_cost=billed,
        fallback_request_id=result.request_id,
    )

    def apply(current: dict) -> dict:
        cost = current.get("cost") or {}
        current["cost"] = cost_breakdown(
            tts=float(cost.get("tts") or 0.0),
            asr=float(cost.get("asr") or 0.0),
            text=float(cost.get("text") or 0.0) + billed,
            attempt_tts=float(cost.get("attempt_tts") or 0.0),
            attempt_asr=float(cost.get("attempt_asr") or 0.0),
            attempt_text=float(cost.get("attempt_text") or 0.0) + attempt_cost,
        )
        current["cost_usd"] = current["cost"]["cost_usd"]
        current["attempt_cost_usd"] = current["cost"]["attempt_cost_usd"]
        if draft is not None:
            intro = current.setdefault("intro", {})
            intro["text"] = draft
            intro["enabled"] = True
            if intro_style:
                intro["style"] = intro_style
        return current

    updated = store.update(apply)
    store.append_cost_log(entries)
    return updated


# ---------------------------------------------------------------- preview (0đ)


def preview_poem(
    poem: str,
    *,
    title: str = "",
    author: str = "",
    rhythm=None,
    rhythm_config: dict | None = None,
    respell: dict[str, str] | None = None,
    apply_global_respell: bool = True,
    global_respell_path: Path | str | None = None,
    speech_text: str | None = None,
    emphasis: list[dict] | None = None,
    takes: int = 1,
    capabilities=None,
    price_info: dict | None = None,
) -> dict:
    """Preview **Văn bản đọc**/**Pause plan**/cost; không gọi provider."""
    resolved_rhythm = (
        RhythmPreset.from_dict(
            str(rhythm_config.get("name") or rhythm or "custom"), rhythm_config
        )
        if rhythm_config is not None
        else rhythm
    )
    respell_map = validate_respell_entries(respell)
    return build_preview(
        poem,
        title=title,
        author=author,
        rhythm=resolved_rhythm,
        respell_map=respell_map,
        apply_global_respell=apply_global_respell,
        global_respell_path=global_respell_path,
        speech_text_override=speech_text,
        emphasis_spans=parse_emphasis_payload(emphasis),
        takes=takes,
        capabilities=capabilities,
        price_info=price_info,
    )


def job_preview(
    job_dir: Path | str,
    *,
    poem: str | None = None,
    title: str | None = None,
    author: str | None = None,
    rhythm=None,
    rhythm_config: dict | None = None,
    respell: dict[str, str] | None = None,
    apply_global_respell: bool | None = None,
    global_respell_path: Path | str | None = None,
    speech_text: str | None = None,
    emphasis: list[dict] | None = None,
    takes: int | None = None,
    capabilities=None,
    price_info: dict | None = None,
) -> dict:
    """Preview cho Job đã có; fallback từ `poem.txt` và manifest."""
    job_dir = Path(job_dir)
    _, manifest = _read_manifest(job_dir)
    poem_text = _resolve_poem(job_dir, poem)
    if title is None:
        title = manifest.get("title") or ""
    if author is None:
        author = manifest.get("author") or ""
    if rhythm_config is not None:
        resolved_rhythm = RhythmPreset.from_dict(
            str(rhythm_config.get("name") or rhythm or "custom"), rhythm_config
        )
    elif rhythm is None:
        saved_cfg = manifest.get("rhythm_config")
        resolved_rhythm = (
            RhythmPreset.from_dict(
                str(saved_cfg.get("name") or manifest.get("rhythm") or "custom"),
                saved_cfg,
            )
            if isinstance(saved_cfg, dict)
            else manifest.get("rhythm")
        )
    else:
        resolved_rhythm = rhythm
    emphasis_items = emphasis if emphasis is not None else manifest.get("emphasis")
    respell_map = validate_respell_entries(
        respell if respell is not None else manifest.get("respell")
    )
    use_global = (
        manifest.get("apply_global_respell", True)
        if apply_global_respell is None
        else apply_global_respell
    )
    if speech_text is None and manifest.get("speech_text_edited"):
        speech_text = manifest.get("speech_text")
    if takes is None:
        takes = (
            manifest.get("takes_requested")
            or len(manifest.get("takes") or [])
            or 1
        )
    return build_preview(
        poem_text,
        title=title,
        author=author,
        rhythm=resolved_rhythm,
        respell_map=respell_map,
        apply_global_respell=bool(use_global),
        global_respell_path=global_respell_path,
        speech_text_override=speech_text,
        emphasis_spans=parse_emphasis_payload(emphasis_items),
        takes=takes,
        capabilities=capabilities,
        price_info=price_info,
    )


async def suggest_rhythm_draft(
    text_provider,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    rhythm_book=None,
    respell: dict[str, str] | None = None,
    apply_global_respell: bool = True,
    global_respell_path: Path | str | None = None,
    takes: int = 1,
    capabilities=None,
    price_info: dict | None = None,
) -> dict:
    """Gợi ý Preset nhịp + ngắt dòng tự nhiên qua text model (0đ TTS)."""
    suggestion, result = await suggest_rhythm(
        text_provider,
        poem,
        title=title,
        author=author,
        rhythm_book=rhythm_book,
    )
    billed = result.cost.usd if result.cost else 0.0
    emphasis_payload = (
        [
            {
                "line_index": span.line_index,
                "syllable_positions": list(span.syllable_positions),
            }
            for span in suggestion.emphasis_spans
        ]
        if suggestion.emphasis_spans is not None
        else None
    )
    preview = build_preview(
        poem,
        title=title,
        author=author,
        rhythm=suggestion.rhythm,
        respell_map=validate_respell_entries(respell),
        apply_global_respell=apply_global_respell,
        global_respell_path=global_respell_path,
        emphasis_spans=suggestion.emphasis_spans,
        takes=takes,
        capabilities=capabilities,
        price_info=price_info,
    )
    return {
        "preset": suggestion.preset_name,
        "rhythm_config": suggestion.rhythm.to_dict(),
        "markup_tags": format_markup_tags_payload(suggestion.rhythm),
        "markup_guide": MARKUP_TAG_GUIDE,
        "emphasis": emphasis_payload,
        "style_hint": suggestion.style_hint,
        "reason": suggestion.reason,
        "preview": preview,
        "cost_usd": billed,
        "request_id": result.request_id,
    }


# ---------------------------------------------------------------- Dẫn thơ


async def suggest_intro_draft(
    text_provider,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    style: str = "",
) -> dict:
    """Gợi ý draft **Dẫn thơ** và `intro_style` (chỉ text provider, không TTS)."""
    result = await suggest_intro(
        text_provider, poem, title=title, author=author, style=style
    )
    billed = result.cost.usd if result.cost else 0.0
    return {
        "draft": result.text,
        "intro_style": result.intro_style,
        "cost_usd": billed,
        "request_id": result.request_id,
    }


async def suggest_intro_for_job(
    job_dir: Path | str,
    text_provider,
    *,
    poem: str | None = None,
    title: str | None = None,
    author: str | None = None,
    style: str | None = None,
) -> dict:
    """Gợi ý Dẫn thơ cho Job rồi lưu draft + intro_style + cost text vào manifest."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    # Gợi ý khi Job đang render có thể bị reset manifest giữa chừng; chỉ chạy khi idle.
    _ensure_idle(manifest, job_dir)
    poem_text = _resolve_poem(job_dir, poem)
    if title is None:
        title = manifest.get("title") or ""
    if author is None:
        author = manifest.get("author") or ""
    poem_style = style if style is not None else (manifest.get("style") or "")
    provider_name, model = _provider_identity(text_provider)

    try:
        result = await suggest_intro(
            text_provider, poem_text, title=title, author=author, style=poem_style
        )
    except IntroSuggestionError as exc:
        # Lời gọi đã bill: ghi cost text/attempt rồi vẫn báo lỗi cho caller.
        if exc.result is not None:
            _record_text_result(
                store, exc.result, provider_name=provider_name, model=model
            )
        raise

    billed = result.cost.usd if result.cost else 0.0
    updated = _record_text_result(
        store,
        result,
        provider_name=provider_name,
        model=model,
        draft=result.text,
        intro_style=result.intro_style,
    )
    return {
        "draft": result.text,
        "intro_style": result.intro_style,
        "cost_usd": billed,
        "job": updated,
    }


def _drop_stale_final(store: JobStore, previous_index: int | None) -> dict:
    """Bỏ Final cũ khi append làm Auto-pick đổi Take; tránh Final lệch selection."""

    def apply(current: dict) -> dict:
        if current.get("final") is None:
            return current
        if current.get("selected_take") == previous_index:
            return current
        current["final"] = None
        current.setdefault("stages", {})["mix"] = new_stage("pending")
        current["errors"] = [
            error
            for error in current.get("errors") or []
            if error.get("stage") != "mix"
        ]
        return current

    return store.update(apply)


def _resolve_segment_gap_s(manifest: dict) -> float:
    """Lấy `nghi_kho` từ `rhythm_config` / Preset nhịp của Job khi ghép Phân khúc."""
    rhythm_cfg = manifest.get("rhythm_config")
    if isinstance(rhythm_cfg, dict):
        pause_cfg = rhythm_cfg.get("pause_seconds")
        if isinstance(pause_cfg, dict) and pause_cfg.get("nghi_kho") is not None:
            return float(pause_cfg["nghi_kho"])
    book = load_rhythm_book()
    preset = book.get(manifest.get("rhythm"))
    return float(preset.pause_seconds["nghi_kho"])


def _reapply_override_if_needed(
    store: JobStore,
    updated: dict,
    *,
    was_override: bool,
    override_index: int | None,
    override_reason: str,
) -> dict:
    """Giữ selection `override` sau khi `score_job` chạy lại Auto-pick."""
    if (
        not was_override
        or override_index is None
        or not any(
            int(take["index"]) == int(override_index)
            for take in updated.get("takes") or []
        )
    ):
        return updated

    def reapply(current: dict) -> dict:
        current["selected_take"] = int(override_index)
        current["selected_mode"] = "override"
        current["selected_reason"] = override_reason
        for take in current.get("takes") or []:
            take["selected"] = int(take["index"]) == int(override_index)
        return current

    return store.update(reapply)


# ---------------------------------------------------------------- append Take


async def append_takes(
    job_dir: Path | str,
    *,
    tts_provider,
    count: int,
    cache=None,
    concurrency: int = 2,
    provider_name: str = "",
    model: str = "",
    asr_provider=None,
    voice_entry: dict | None = None,
    thresholds: dict | None = None,
    run_nonce: str | None = None,
    bypass_cache: bool = False,
) -> dict:
    """Render thêm đúng `count` Take vào Job hiện tại; không làm lại phần đã xong."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    if count < 1:
        raise ControlsError("count phải >= 1 để render thêm Take.")

    takes = manifest.get("takes") or []
    if not takes:
        raise ControlsError(
            f"Job {job_dir} chưa có Take nào; hãy render Bài thơ trước."
        )
    speech_path = job_dir / "speech_text.txt"
    if not speech_path.exists():
        raise ControlsError(f"thiếu speech_text.txt trong Job: {speech_path}")
    speech_text = speech_path.read_text(encoding="utf-8")

    voice, style, inferred_name, inferred_model = _take_provider_context(manifest)
    provider_name = provider_name or inferred_name
    model = model or inferred_model
    segment_gap_s = _resolve_segment_gap_s(manifest)
    start_index = max(int(take.get("index", -1)) for take in takes) + 1
    run_nonce = run_nonce or secrets.token_hex(8)

    def begin(current: dict) -> dict:
        current["state"] = "running"
        return current

    store.update(begin)

    cost_log: list = []
    try:
        records = await render_takes(
            tts_provider,
            speech_text,
            voice=voice,
            style=style,
            takes=count,
            concurrency=concurrency,
            cache=cache,
            run_nonce=run_nonce,
            provider_name=provider_name,
            model=model,
            cost_log=cost_log,
            start_index=start_index,
            segment_gap_s=segment_gap_s,
            bypass_cache=bypass_cache,
        )
    except Exception:
        # Attempt fail vẫn phải nằm trong cost log (spec §Cost meter).
        store.append_cost_log(cost_log)

        def restore(current: dict) -> dict:
            current["state"] = infer_state(current)
            return current

        store.update(restore)
        raise

    new_takes: list[dict] = []
    for record in records:
        index = start_index + record.index
        write_take_wav(job_dir, index, record)
        new_takes.append(
            take_manifest_entry(
                record,
                index=index,
                provider_name=provider_name,
                model=model,
                voice=voice,
                style=style,
            )
        )

    def finish(current: dict) -> dict:
        current["takes"] = (current.get("takes") or []) + new_takes
        # SSE `done/total` của stage takes đọc `takes_requested`; append phải tăng nó.
        current["takes_requested"] = max(
            int(current.get("takes_requested") or 0), len(current["takes"])
        )
        cost = current.get("cost") or {}
        current["cost"] = cost_breakdown(
            tts=float(cost.get("tts") or 0.0)
            + sum(take["cost_usd"] for take in new_takes),
            asr=float(cost.get("asr") or 0.0),
            text=float(cost.get("text") or 0.0),
            attempt_tts=float(cost.get("attempt_tts") or 0.0)
            + sum(take["attempt_cost_usd"] for take in new_takes),
            attempt_asr=float(cost.get("attempt_asr") or 0.0),
            attempt_text=float(cost.get("attempt_text") or 0.0),
        )
        current["cost_usd"] = current["cost"]["cost_usd"]
        current["attempt_cost_usd"] = current["cost"]["attempt_cost_usd"]
        current["state"] = infer_state(current)
        return current

    updated = store.update(finish)
    selection_before = updated.get("selected_take")
    store.append_cost_log(cost_log)

    if asr_provider is not None:
        was_override = updated.get("selected_mode") == "override"
        override_index = updated.get("selected_take")
        override_reason = updated.get("selected_reason", "")
        await score_job(
            job_dir,
            asr_provider=asr_provider,
            voice_entry=voice_entry or {},
            thresholds=thresholds or {},
            cache=cache,
        )
        updated = _reapply_override_if_needed(
            store,
            store.read(),
            was_override=was_override,
            override_index=override_index,
            override_reason=override_reason,
        )

    return _drop_stale_final(store, selection_before)


# ---------------------------------------------------------------- select / remix


def _apply_mix_options(
    current: dict,
    *,
    mix_preset: str | None,
    music_manifest: str | None,
    intro_delay_sec: float | None,
    outro_tail_sec: float | None,
    preset_changed: bool = False,
) -> None:
    """Cập nhật Preset mix / nhạc / padding lên manifest; xoá padding cũ nếu đổi preset."""
    if mix_preset is not None:
        current["mix_preset"] = mix_preset
    if music_manifest is not None:
        current["music"] = music_manifest
    if intro_delay_sec is not None:
        current["intro_delay_sec"] = intro_delay_sec
    elif preset_changed:
        current.pop("intro_delay_sec", None)
    if outro_tail_sec is not None:
        current["outro_tail_sec"] = outro_tail_sec
    elif preset_changed:
        current.pop("outro_tail_sec", None)


def _resolve_controls_padding(
    manifest: dict,
    *,
    requested_preset: str | None,
    intro_delay_sec: float | None,
    outro_tail_sec: float | None,
) -> tuple[float | None, float | None, bool]:
    """Giữ padding tuỳ chỉnh của Job khi giữ nguyên preset; reset về preset mới khi đổi preset."""
    preset_changed = (
        requested_preset is not None
        and requested_preset != manifest.get("mix_preset")
    )
    resolved_intro = (
        validate_padding_sec(intro_delay_sec, "intro_delay_sec")
        if intro_delay_sec is not None
        else (None if preset_changed else manifest.get("intro_delay_sec"))
    )
    resolved_outro = (
        validate_padding_sec(outro_tail_sec, "outro_tail_sec")
        if outro_tail_sec is not None
        else (None if preset_changed else manifest.get("outro_tail_sec"))
    )
    return resolved_intro, resolved_outro, preset_changed


async def select_take(
    job_dir: Path | str,
    *,
    take_index: int,
    preset: str | None = None,
    music_manifest: str | None = None,
    music_path: Path | str | None = None,
    intro_delay_sec: float | None = None,
    outro_tail_sec: float | None = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    """Lưu lựa chọn Take (override) rồi remix từ cache; không gọi TTS."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    take_index = int(take_index)
    if take_index not in {int(take["index"]) for take in manifest.get("takes") or []}:
        raise ControlsError(f"Job {job_dir} không có Take index {take_index}.")

    resolved_intro, resolved_outro, preset_changed = _resolve_controls_padding(
        manifest,
        requested_preset=preset,
        intro_delay_sec=intro_delay_sec,
        outro_tail_sec=outro_tail_sec,
    )
    mix_preset = preset or manifest.get("mix_preset")

    def apply(current: dict) -> dict:
        current["selected_take"] = take_index
        current["selected_mode"] = "override"
        current["selected_reason"] = f"người dùng chọn take {take_index + 1}"
        # Preset/nhạc đã chọn phải sống sót để thao tác sau không quay về cấu hình cũ.
        _apply_mix_options(
            current,
            mix_preset=mix_preset,
            music_manifest=music_manifest,
            intro_delay_sec=resolved_intro,
            outro_tail_sec=resolved_outro,
            preset_changed=preset_changed,
        )
        for take in current.get("takes") or []:
            take["selected"] = int(take["index"]) == take_index
        return current

    # Lưu lựa chọn trước: mix lỗi vẫn phải giữ Take người dùng đã chọn.
    store.update(apply)

    try:
        await asyncio.to_thread(
            mix_job,
            job_dir,
            preset=mix_preset,
            music_path=music_path,
            take_index=take_index,
            intro_delay_sec=resolved_intro,
            outro_tail_sec=resolved_outro,
            ffmpeg=ffmpeg,
        )
    except Exception:
        # mix_job đã ghi stage mix failed + final=None; selection vẫn giữ nguyên.
        pass
    return store.read()


async def remix_job(
    job_dir: Path | str,
    *,
    preset: str | None = None,
    music_manifest: str | None = None,
    music_path: Path | str | None = None,
    intro_delay_sec: float | None = None,
    outro_tail_sec: float | None = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    """Remix **Final** với Preset mix / nhạc mới mà vẫn giữ nguyên `selected_mode` (0đ TTS)."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    takes = manifest.get("takes") or []
    if not takes:
        raise ControlsError(f"Job {job_dir} chưa có Take nào để remix.")

    resolved_intro, resolved_outro, preset_changed = _resolve_controls_padding(
        manifest,
        requested_preset=preset,
        intro_delay_sec=intro_delay_sec,
        outro_tail_sec=outro_tail_sec,
    )
    mix_preset = preset or manifest.get("mix_preset")
    selected_take = manifest.get("selected_take")
    take_index = int(selected_take) if selected_take is not None else int(takes[0]["index"])

    def remember(current: dict) -> dict:
        _apply_mix_options(
            current,
            mix_preset=mix_preset,
            music_manifest=music_manifest,
            intro_delay_sec=resolved_intro,
            outro_tail_sec=resolved_outro,
            preset_changed=preset_changed,
        )
        return current

    if (
        mix_preset is not None
        or music_manifest is not None
        or resolved_intro is not None
        or resolved_outro is not None
        or preset_changed
    ):
        store.update(remember)

    try:
        await asyncio.to_thread(
            mix_job,
            job_dir,
            preset=mix_preset,
            music_path=music_path,
            take_index=take_index,
            intro_delay_sec=resolved_intro,
            outro_tail_sec=resolved_outro,
            ffmpeg=ffmpeg,
        )
    except Exception:
        pass
    return store.read()


async def retry_intro_and_mix(
    job_dir: Path | str,
    *,
    tts_provider,
    text: str | None = None,
    intro_style: str | None = None,
    preset: str | None = None,
    music_manifest: str | None = None,
    music_path: Path | str | None = None,
    intro_delay_sec: float | None = None,
    outro_tail_sec: float | None = None,
    ffmpeg: str = "ffmpeg",
    cache=None,
    bypass_cache: bool = True,
) -> dict:
    """Retry Dẫn thơ (không render lại Take) rồi resume mix."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    if not manifest.get("takes"):
        raise ControlsError(
            f"Job {job_dir} chưa có Take nào; hãy render Bài thơ trước."
        )
    resolved_intro, resolved_outro, preset_changed = _resolve_controls_padding(
        manifest,
        requested_preset=preset,
        intro_delay_sec=intro_delay_sec,
        outro_tail_sec=outro_tail_sec,
    )
    mix_preset = preset or manifest.get("mix_preset")
    if (
        preset is not None
        or music_manifest is not None
        or resolved_intro is not None
        or resolved_outro is not None
        or preset_changed
    ):
        def remember_preset(current: dict) -> dict:
            _apply_mix_options(
                current,
                mix_preset=mix_preset if preset is not None else None,
                music_manifest=music_manifest,
                intro_delay_sec=resolved_intro,
                outro_tail_sec=resolved_outro,
                preset_changed=preset_changed,
            )
            return current

        store.update(remember_preset)

    await retry_intro(
        job_dir,
        tts_provider=tts_provider,
        text=text,
        intro_style=intro_style,
        cache=cache,
        bypass_cache=bypass_cache,
    )

    updated = store.read()
    if updated.get("takes"):
        try:
            await asyncio.to_thread(
                mix_job,
                job_dir,
                preset=mix_preset,
                music_path=music_path,
                intro_delay_sec=resolved_intro,
                outro_tail_sec=resolved_outro,
                ffmpeg=ffmpeg,
            )
        except Exception:
            # Lỗi mix đã ghi vào stage mix; Dẫn thơ/Take vẫn được giữ.
            pass
    return store.read()


def _write_edited_audio(
    job_dir: Path,
    audio_name: str,
    data: bytes,
    filename: str,
    ffmpeg: str,
) -> tuple[float, str]:
    """Decode + backup + ghi đè file canonical (chạy trong thread để không chặn SSE)."""
    pcm = decode_to_canonical_pcm(data, filename=filename, ffmpeg=ffmpeg)
    duration = wav_duration_s(
        pcm, CANONICAL_SAMPLE_RATE, CANONICAL_CHANNELS, CANONICAL_SAMPWIDTH
    )
    backup_name = backup_original(job_dir, audio_name)
    atomic_write_bytes(
        job_dir / audio_name,
        pcm_to_wav_bytes(
            pcm, CANONICAL_SAMPLE_RATE, CANONICAL_CHANNELS, CANONICAL_SAMPWIDTH
        ),
    )
    return duration, backup_name


async def _remix_after_manual_edit(
    store: JobStore,
    job_dir: Path,
    *,
    take_index: int | None = None,
    music_path: Path | str | None = None,
    ffmpeg: str = "ffmpeg",
) -> None:
    """Remix Final sau khi sửa audio; mix lỗi giữ Takes và để stage mix tự ghi lỗi."""
    manifest = store.read()
    takes = manifest.get("takes") or []
    if not takes:
        return
    selected = manifest.get("selected_take")
    if selected is None:
        if len(takes) != 1:
            return
        selected = int(takes[0]["index"])
    else:
        selected = int(selected)
    if take_index is not None and selected != int(take_index):
        return
    try:
        await asyncio.to_thread(
            mix_job,
            job_dir,
            preset=manifest.get("mix_preset"),
            music_path=music_path,
            take_index=selected,
            intro_delay_sec=manifest.get("intro_delay_sec"),
            outro_tail_sec=manifest.get("outro_tail_sec"),
            ffmpeg=ffmpeg,
        )
    except Exception:
        # mix_job đã ghi stage mix failed; Take/Dẫn thơ vừa sửa vẫn được giữ.
        pass


async def replace_take_audio(
    job_dir: Path | str,
    *,
    take_index: int,
    data: bytes,
    filename: str,
    music_path: Path | str | None = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    """Thay `takeN.wav` bằng audio người dùng sửa tay, backup bản gốc lần đầu, remix nếu đang chọn."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    take_index = int(take_index)
    take = next(
        (
            item
            for item in manifest.get("takes") or []
            if int(item["index"]) == take_index
        ),
        None,
    )
    if take is None:
        raise ControlsError(f"Job {job_dir} không có Take index {take_index}.")

    audio_name = take_audio_filename(take_index)
    duration, backup_name = await asyncio.to_thread(
        _write_edited_audio, job_dir, audio_name, data, filename, ffmpeg
    )

    def apply(current: dict) -> dict:
        for item in current.get("takes") or []:
            if int(item["index"]) == take_index:
                item["audio"] = audio_name
                item["manual_edit"] = {
                    "at": utc_now(),
                    "original_file": backup_name,
                    "duration_s": duration,
                }
                item["duration_s"] = duration
                # Score cũ vẫn giữ để đối chiếu, nhưng UI phải báo là đã lỗi thời.
                item["score_status"] = "stale"
        current["state"] = infer_state(current)
        return current

    store.update(apply)
    await _remix_after_manual_edit(
        store, job_dir, take_index=take_index, music_path=music_path, ffmpeg=ffmpeg
    )
    return store.read()


async def replace_intro_audio(
    job_dir: Path | str,
    *,
    data: bytes,
    filename: str,
    music_path: Path | str | None = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    """Thay `intro.wav` bằng audio người dùng sửa tay rồi remix Final (không gọi TTS)."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)

    audio_name = intro_audio_filename()
    duration, backup_name = await asyncio.to_thread(
        _write_edited_audio, job_dir, audio_name, data, filename, ffmpeg
    )

    def apply(current: dict) -> dict:
        intro = dict(current.get("intro") or {})
        intro.update(
            {
                "enabled": True,
                "audio": audio_name,
                "manual_edit": {
                    "at": utc_now(),
                    "original_file": backup_name,
                    "duration_s": duration,
                },
                "duration_s": duration,
            }
        )
        current["intro"] = intro
        # Audio sửa tay thay thế Dẫn thơ TTS lỗi: đánh dấu stage intro đã xong.
        stage_finished(current, "intro")
        current["errors"] = [
            error
            for error in current.get("errors") or []
            if error.get("stage") != "intro"
        ]
        current["state"] = infer_state(current)
        return current

    store.update(apply)
    updated = store.read()
    if updated.get("takes"):
        await _remix_after_manual_edit(
            store, job_dir, music_path=music_path, ffmpeg=ffmpeg
        )
    return store.read()


async def retry_score_and_mix(
    job_dir: Path | str,
    *,
    asr_provider,
    voice_entry: dict | None = None,
    thresholds: dict | None = None,
    force_asr: bool = False,
    music_path: Path | str | None = None,
    ffmpeg: str = "ffmpeg",
    cache=None,
) -> dict:
    """Chấm lại **Score** (tái sử dụng transcript sẵn có trừ khi `force_asr=True`) rồi đồng bộ **Final**."""
    job_dir = Path(job_dir)
    store, manifest = _read_manifest(job_dir)
    _ensure_idle(manifest, job_dir)
    if not manifest.get("takes"):
        raise ControlsError(f"Job {job_dir} chưa có Take nào để chấm Score.")

    prev_selected = manifest.get("selected_take")
    was_override = manifest.get("selected_mode") == "override"
    override_reason = manifest.get("selected_reason", "")
    had_final = manifest.get("final") is not None

    await score_job(
        job_dir,
        asr_provider=asr_provider,
        voice_entry=voice_entry or {},
        thresholds=thresholds or {},
        force_asr=force_asr,
        cache=cache,
    )

    updated = _reapply_override_if_needed(
        store,
        store.read(),
        was_override=was_override,
        override_index=prev_selected,
        override_reason=override_reason,
    )

    selected_take = updated.get("selected_take")
    selected_entry = next(
        (
            take
            for take in updated.get("takes") or []
            if selected_take is not None and int(take["index"]) == int(selected_take)
        ),
        None,
    )
    selected_repaired = bool(
        ((selected_entry or {}).get("score") or {})
        .get("metrics", {})
        .get("pause_repair")
    )
    intro_status = (updated.get("stages") or {}).get("intro", {}).get("status")
    needs_mix = (not had_final) or (selected_take != prev_selected) or selected_repaired

    # ADR-0005: Dẫn thơ đang failed thì giữ Job failed và không mix.
    if selected_take is not None and intro_status != "failed" and needs_mix:
        try:
            await asyncio.to_thread(
                mix_job,
                job_dir,
                preset=updated.get("mix_preset"),
                music_path=music_path,
                take_index=int(selected_take),
                intro_delay_sec=updated.get("intro_delay_sec"),
                outro_tail_sec=updated.get("outro_tail_sec"),
                ffmpeg=ffmpeg,
            )
        except Exception:
            pass
    return store.read()


def delete_job(job_dir: Path | str) -> str:
    """Xoá hẳn thư mục **Job** cũ (chặn nếu đang chạy; giữ cache TTS dùng chung)."""
    job_dir = Path(job_dir)
    if not job_dir.is_dir():
        raise FileNotFoundError(f"không có Job {job_dir.name!r}")
    store = JobStore(job_dir)
    try:
        manifest = store.read()
    except ManifestError:
        manifest = None
    if manifest is not None:
        _ensure_idle(manifest, job_dir)
    shutil.rmtree(job_dir)
    return job_dir.name

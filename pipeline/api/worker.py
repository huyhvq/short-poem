"""Render worker in-process: hàng đợi asyncio + một vòng lặp nền (spec §API và UI).

Không Redis/Celery: mỗi **Job** chạy tuần tự normalize → Dẫn thơ → Takes → Score →
Mix. Stage tự ghi lỗi vào manifest; worker chỉ ghi thêm lỗi "worker" cho lỗi ngoài
dự kiến và luôn đánh dấu các stage chưa chạy là `skipped` + `worker_finished`.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..cache import TTSCache
from ..constants import normalize_style_prompt
from ..fakes import FakeTTSProvider
from ..jobstore import (
    JobStore,
    infer_state,
    record_error,
    stage_finished,
)
from ..mix import MixBook, mix_job, resolve_mix_padding
from ..music import resolve_disk_music_path
from ..render import run_job
from ..respell import validate_respell_entries
from ..rhythm import RhythmBook, RhythmPreset
from ..rhythm_suggest import parse_emphasis_payload
from ..score_job import score_job
from .schemas import RenderRequest


class RenderWorker:
    """Chạy render tuần tự trong process; API chỉ đẩy job vào queue."""

    def __init__(
        self,
        *,
        config,
        tts_provider,
        asr_provider,
        jobs_root: Path | str,
        cache_root: Path | str,
        mix_book: MixBook,
        rhythm_book: RhythmBook,
        thresholds: dict,
        music_path: str,
        music_dir: Path | str | None = None,
        respell_path: Path | str | None = None,
    ):
        self.config = config
        self.tts_provider = tts_provider
        self.asr_provider = asr_provider
        self.jobs_root = Path(jobs_root)
        self.cache_root = Path(cache_root)
        self.mix_book = mix_book
        self.rhythm_book = rhythm_book
        self.thresholds = thresholds
        self.music_path = music_path
        self.music_dir = Path(music_dir) if music_dir is not None else Path("music")
        self.respell_path = Path(respell_path) if respell_path is not None else None
        self.is_fake = isinstance(tts_provider, FakeTTSProvider)

        self._queue: asyncio.Queue | None = None
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        if self._task is not None:
            return
        self._queue = asyncio.Queue()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        if self._queue is not None:
            await self._queue.put(None)
        if self._task is not None:
            task, self._task = self._task, None
            try:
                await task
            except asyncio.CancelledError:  # pragma: no cover - shutdown race
                pass

    async def submit(self, job_id: str, request: RenderRequest) -> None:
        if self._queue is None:
            self._queue = asyncio.Queue()
        await self._queue.put((job_id, request))

    # ------------------------------------------------------------------ worker loop

    async def _run_loop(self) -> None:
        assert self._queue is not None
        while True:
            item = await self._queue.get()
            try:
                if item is None:
                    return
                job_id, request = item
                try:
                    await self._run_one(job_id, request)
                except Exception:  # noqa: BLE001 - một Job lỗi không được giết worker
                    pass
            finally:
                self._queue.task_done()

    def _provider_identity(self) -> tuple[str, str]:
        if self.is_fake:
            return "fake", "fake-model"
        return self.config.tts_provider, self.config.tts_model

    def resolve_voice(self, request: RenderRequest) -> str:
        voice = request.voice or self.config.voice_id()
        if not voice and self.is_fake:
            voice = "fake-voice"
        return voice

    def resolve_takes(self, request: RenderRequest) -> int:
        return request.takes if request.takes is not None else self.config.takes_default

    async def _run_one(self, job_id: str, request: RenderRequest) -> None:
        job_dir = self.jobs_root / job_id
        store = JobStore(job_dir)
        worker_failed = False
        try:
            takes = self.resolve_takes(request)
            voice = self.resolve_voice(request)
            style = normalize_style_prompt(request.style, fallback=self.config.tts_style)
            provider_name, model = self._provider_identity()
            music = request.music or self.music_path
            disk_music = resolve_disk_music_path(
                music, music_dir=self.music_dir, fallback=self.music_path
            )
            mix_preset = request.mix_preset or self.mix_book.selected
            intro_delay_sec, outro_tail_sec, _ = resolve_mix_padding(
                self.mix_book.get(mix_preset),
                intro_delay_sec=request.intro_delay_sec,
                outro_tail_sec=request.outro_tail_sec,
            )
            rhythm_name = request.rhythm or self.rhythm_book.selected
            rhythm_arg = (
                RhythmPreset.from_dict(
                    str(request.rhythm_config.get("name") or rhythm_name),
                    request.rhythm_config,
                )
                if request.rhythm_config is not None
                else rhythm_name
            )
            emphasis_spans = parse_emphasis_payload(request.emphasis)
            respell_map = validate_respell_entries(request.respell)

            await run_job(
                request.poem,
                provider=self.tts_provider,
                voice=voice,
                style=style,
                takes=takes,
                job_dir=job_dir,
                title=request.title,
                author=request.author,
                cache=TTSCache(self.cache_root),
                provider_name=provider_name,
                model=model,
                concurrency=self.config.tts_concurrency,
                intro_enabled=bool(request.intro),
                intro_text=request.intro_text,
                intro_style=request.intro_style,
                rhythm=rhythm_arg,
                respell_map=respell_map,
                apply_global_respell=bool(request.apply_global_respell),
                global_respell_path=self.respell_path,
                speech_text_override=request.speech_text,
                emphasis_spans=emphasis_spans,
                bypass_cache=bool(request.bypass_cache),
                manifest_extra={
                    "takes_requested": takes,
                    "rhythm": rhythm_name,
                    "rhythm_config": request.rhythm_config,
                    "emphasis": request.emphasis,
                    "respell": respell_map,
                    "apply_global_respell": bool(request.apply_global_respell),
                    "mix_preset": mix_preset,
                    "music": music,
                    "intro_delay_sec": intro_delay_sec,
                    "outro_tail_sec": outro_tail_sec,
                    "voice": voice,
                    "style": style,
                },
            )

            current = store.read()
            if current.get("takes"):
                try:
                    await score_job(
                        job_dir,
                        asr_provider=self.asr_provider,
                        voice_entry=self.config.voice_entry(voice),
                        thresholds=self.thresholds,
                        cache=TTSCache(self.cache_root),
                    )
                except Exception:  # noqa: BLE001 - score_job đã ghi stage failed
                    pass

                current = store.read()
                intro_status = (current.get("stages") or {}).get("intro", {}).get(
                    "status"
                )
                # ADR-0005: Dẫn thơ lỗi thì Job failed và không mix, nhưng giữ Takes.
                if intro_status != "failed":
                    try:
                        await asyncio.to_thread(
                            mix_job,
                            job_dir,
                            preset=mix_preset,
                            music_path=disk_music,
                            intro_delay_sec=intro_delay_sec,
                            outro_tail_sec=outro_tail_sec,
                        )
                    except Exception:  # noqa: BLE001 - mix_job đã ghi stage failed
                        pass
        except Exception as exc:  # noqa: BLE001 - lỗi ngoài dự kiến của worker
            worker_failed = True

            def fail_worker(current: dict) -> dict:
                failed_stages = [
                    name
                    for name, stage in (current.get("stages") or {}).items()
                    if stage.get("status") == "failed"
                ]
                if not failed_stages:
                    record_error(current, "worker", exc)
                current["state"] = "failed"
                return current

            try:
                store.update(fail_worker)
            except Exception:  # pragma: no cover - manifest không đọc được
                pass
        finally:
            def finish_worker(current: dict) -> dict:
                for name, stage in (current.get("stages") or {}).items():
                    if stage.get("status") == "pending":
                        stage_finished(current, name, status="skipped")
                current["worker_finished"] = True
                current["state"] = "failed" if worker_failed else infer_state(current)
                return current

            store.update(finish_worker)

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Turns a 4–8 line Vietnamese poem into slow, solemn recitation audio: normalize → optional **Dẫn thơ** → multiple TTS **Takes** → ASR transcript → **Score** → **Auto-pick** → **Preset mix** + **Final**. The local console API (`pipeline.api`) is implemented; the UI is the remaining milestone. Phase 1 uses Gemini direct for TTS/ASR/text only. Source of truth is `docs/spec.md`; domain vocabulary is `GLOSSARY.md`.

Read `GLOSSARY.md` before naming domain concepts and use its terms verbatim (e.g. **Bài thơ**, **Dòng**, **Tiếng**, **Văn bản đọc**, **Take**, **Attempt**, **Hard-fail**, **Auto-pick**). It explicitly lists avoided synonyms. Architectural decisions are in `docs/adr/` (0001–0009); surface conflicts rather than overriding them silently.

## Commands

Docker is the primary workflow (image has Python 3.14 + ffmpeg; source is mounted, `.env` is not baked in):

```sh
cp .env.example .env            # fill GEMINI_API_KEY
docker compose build
dc() { docker compose run --rm --user "$(id -u):$(id -g)" app "$@"; }

dc pytest
dc pipeline.preview poem.txt
dc pipeline.render poem.txt --takes 3 --fake
dc pipeline.render poem.txt --takes 3 --voice <voice_id>
dc pipeline.render poem.txt --takes 3 --intro-text "Dẫn thơ đã sửa."
dc pipeline.intro suggest poem.txt --title "..." --author "..." --fake
dc pipeline.intro retry jobs/job-<id> --fake
dc pipeline.score_job jobs/job-<id> --fake-asr
dc pipeline.score_job jobs/job-<id>
dc pipeline.mix jobs/job-<id> --preset san_khau
dc pipeline.mix jobs/job-<id> --preset san_khau_kho
dc pipeline.audition --out audition
dc pipeline.recent [--limit 10] [--json]
dc pipeline.api [--host 127.0.0.1] [--port 8000]   # console API + worker + SSE
```

Native (needs Python 3.14 + system ffmpeg/ffprobe):

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
pytest tests/test_score.py::test_hard_fail_on_high_cer   # single test
python -m pipeline.mix jobs/job-<id> --preset san_khau_kho
python -m pipeline.api
```

There is no linter, formatter, or CI configured. Tests never hit the network: provider calls are faked (`pipeline/fakes.py`) or HTTP-mocked with `httpx.MockTransport`. `asyncio_mode = "auto"`, so async tests need no decorator.

## Pipeline architecture

Each CLI entrypoint is an orchestrator over small, mostly pure stage modules:

- `pipeline.preview` — zero-cost CLI: `normalize()` + Pause plan + estimated duration/cost, no provider or network. Rhythm presets come from `presets/rhythm.yaml`.
- `pipeline.render` — `normalize()` → optional intro TTS → `render_takes()` (TTS via provider, semaphore-bounded concurrency) → writes `takeN.wav`/`intro.wav` and manifest via `JobStore`. Intro failure marks the Job `failed` but keeps the Takes.
- `pipeline.intro` — `suggest` (TextProvider only, no TTS), `render`, and `retry` Dẫn thơ; retry re-renders only the intro and never re-calls Take TTS.
- `pipeline.score_job` — reads an existing Job, runs ASR per Take, optionally repairs pauses in the PCM/WAV, computes `score_take()`, then `auto_pick()` and writes results back through `JobStore`. ASR failure makes a Take **Unscored**, not a failed Job.
- `pipeline.mix` — reads the selected Take (+ `intro.wav` joined by 0.9 s silence), runs the preset ffmpeg graph and writes `final.wav`/`final.mp3`. Remix only reads WAVs, so changing **Preset mix** never calls TTS; a failed mix keeps the Takes.
- `pipeline.audition` — voice-catalog audition gate; writes `audition/<voice_id>.wav` and picks `voice_id` + `f0_band` for `presets/voices.yaml`.
- `pipeline.recent` — reads all `jobs/*/manifest.json` through `JobStore`, tolerating legacy/corrupt manifests.
- `pipeline.controls` — Job-scoped control layer shared by the API: 0đ preview (`normalize` only), append Take (renders exactly N, reuses `speech_text.txt`/cache, optionally scores new Takes), select Take + remix (no TTS), intro suggest/retry+resume mix, and manual audio replacement for a Take or Dẫn thơ (`pipeline/manual_audio.py` decodes WAV/MP3 → canonical PCM, keeps a `*.pre_edit.wav` backup, marks the Take's Score stale, and remixes without TTS). Busy Jobs (`queued/running`) raise `JobBusyError`.
- `pipeline.api` — `create_app()` builds a FastAPI app with injected providers (fakes in tests). `RenderWorker` drains an `asyncio.Queue` and runs normalize → intro → takes → score → mix per Job; SSE (`/api/jobs/{id}/events`) polls the manifest until `worker_finished`. Routes cover render/jobs/presets/health/files plus the control endpoints; they return the same enriched Job payload (`urls`, per-Take `audio_url`) and bind localhost by default. Heavy control actions run inline in the handler (ADR-0010); FFmpeg goes through `asyncio.to_thread`.

**JobStore is the only writer of `manifest.json`.** All stage updates go through `JobStore.update()`/`aupdate()`; it normalizes manifest v2, writes atomically (temp file + `os.replace`) and locks per Job (thread lock + `flock` + `asyncio.Lock`). A stage must never read-modify-write the file directly, or it will clobber fields written by another stage. `append_cost_log()` is the only path for `cost_log.jsonl`. `infer_state()` is the shared post-stage state rule: intro failure → `failed`, another stage failing with Takes → `partial`.

Manifest shape: `schema_version: 2`, `state` (`queued/running/partial/done/failed`), `stages` (`normalize/intro/takes/score/mix`, each with `status/started/finished/error`), `takes[]`, aggregated `cost` (single shape from `cost_breakdown()`: `tts/asr/text`, `total`, `cost_usd`, `attempt_*`), `errors[]`, `selected_take/selected_mode/selected_reason`, `intro`, `final`. Take fields include `transcript`, `asr_status` (`ok/unscored/error`), `asr_cost_usd`, `asr_attempt_cost_usd`, `score`, `selected`. `selected_mode` is `auto` / `override` / `best_effort`. API-created Jobs also store `takes_requested`, `rhythm`, `mix_preset`, `music`, and `worker_finished` (SSE termination marker).

**Providers** are registered in a registry (`pipeline/provider.py`); the pipeline receives instances, never imports an SDK directly. Registration happens on module import — `render.py` imports `fakes, tts`, `score_job.py` imports `asr`, `intro.py` imports `fakes, text`. A new adapter must be imported somewhere or `make_tts`/`make_asr`/`make_text` won't see it. All adapters share `pipeline/retry.py` (`post_with_retry`, returning per-Attempt records even on failure) and `pipeline/usage.py` (token shapes from Gemini). Cost is always estimated from usage × `presets/providers.yaml` pricing, with a 25 audio-tokens/second fallback; Gemini returns no USD.

**Audio canonical form** is raw PCM 24 kHz mono 16-bit (`pipeline/audio.py`; `audioop` is gone in Python 3.13+). WAV/MP3 are exports only. Cache (`pipeline/cache.py`) is content-addressed by `take_id` = hash(provider, model, voice, style, speech text, options, slot index) — the run nonce is not part of the key. A new Take comes from appending a slot or setting `bypass_cache`; changing Take/mix reuses cached PCM without calling the provider. A Take is committed to the shared cache only after Score passes (not Hard-fail/Unscored), storing the pause-repaired PCM plus ASR transcript; audio uploaded through the manual-edit path is never written to the cache (ADR-0001, ticket #13).

**Normalize** is deterministic, no LLM (`pipeline/normalize.py`, `spell.py`): NFC, detects **Thể thơ** from **Tiếng** counts (lục bát / thất ngôn / tự do), inserts `<short pause>`/`<long pause>` tags, capitalizes the last **Tiếng** of each **Dòng** as **Nhấn**, spells numbers to Vietnamese words. It preserves user punctuation and only adds final punctuation to the last line (ADR-0006/0007). Missing TTS capabilities (angle tags, caps emphasis) fail fast.

**Score** (`pipeline/score.py`) compares ASR transcript CER against **Văn bản đọc** (tags/punctuation/diacritics stripped), checks pause structure against the mono **Pause plan** using word timestamps, plus tempo, F0 band, clean/LUFS, and integrity. Every weight/threshold comes from `presets/score.yaml`; do not hardcode them. `repair_take_pauses()` inserts silence only when the pause gate is below 80% and shifts timestamps; it never re-calls TTS. All Takes Hard-failing still yields a `best_effort` pick.

**Mix** (`pipeline/mix.py`, `presets/mix.yaml`) turns the selected **Take** (+ **Dẫn thơ**, joined by exactly 0.9 s silence) into **Final**: `final.wav` 48 kHz stereo + `final.mp3` 320 kbps. Every DSP value lives in `presets/mix.yaml` (`san_khau`, `tho_am`, `thien_tram`, `san_khau_kho`); do not hardcode thresholds. Graph order: highpass → temporary loudnorm → music volume/fade → `sidechaincompress` (music main, voice sidechain) → `amix normalize=0` → `aecho` reverb → master loudnorm (−14 LUFS / −1 dBTP ± preset offset) → `alimiter` → fade out. A wet preset with a missing music file fails the `mix` stage with the expected path and keeps the Takes; `san_khau_kho` is the dry export and needs no music. `manifest.final` records wav/mp3/preset/take_index/music/duration_s/lufs/true_peak_db.

**Config** (`pipeline/config.py`): real environment variables override `.env`; provider pricing/models come from `presets/providers.yaml`, the selected voice and `f0_band` from `presets/voices.yaml`. `voice_id()` prefers `TTS_VOICE`, then `voices.selected`.

Runtime artifacts (`jobs/`, `cache/`, `audition/`, `music/`, `.env`) are gitignored; music is intentionally not bundled — wet presets read `MUSIC_PATH` (default `music/default.m4a`).

## Issue tracker and domain docs

This repo uses a local-markdown tracker, as configured in `AGENTS.md` and `docs/agents/`:

- Tickets live at `.scratch/<feature-slug>/issues/NN-<slug>.md` (one ticket per file, numbered from `01`), with a `Status:` line using one of `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`.
- Current feature slug is `short-poem`; blocked tickets use `Blocked by: NN`.
- Conversation/history appends under `## Comments`.
- Domain docs: root `GLOSSARY.md` and `docs/adr/`. Do not invent terminology the glossary avoids.

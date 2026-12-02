"""Preset mix + Final export (spec §Mix).

Nguồn tham số DSP là `presets/mix.yaml`; module này chỉ đọc YAML rồi dựng graph
ffmpeg, không hardcode ngưỡng/thời lượng. Final là export WAV 48 kHz stereo +
MP3 320 kbps; PCM canonical 24 kHz mono của **Take** vẫn là nguồn (ADR-0001).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import yaml

from .audio import (
    pcm_to_wav_bytes,
    stitch_segments_pcm,
    wav_bytes_to_pcm,
    wav_duration_s,
)
from .config import REPO_ROOT, Config
from .intro import INTRO_GAP_S, join_intro_and_poem
from .jobstore import (
    JobStore,
    infer_state,
    record_error,
    stage_finished,
    stage_running,
)
from .loudness import LoudnessMeasurement, measure_ebur128

DEFAULT_MIX_PATH = REPO_ROOT / "presets" / "mix.yaml"


class MixPresetError(ValueError):
    """File preset mix thiếu/hỏng field bắt buộc."""


class MixError(RuntimeError):
    """Không thể mix **Final** (thiếu Take, thiếu nhạc, ffmpeg lỗi)."""


def _require(data: Mapping[str, Any], key: str, where: str) -> Any:
    value = data.get(key)
    if value is None:
        raise MixPresetError(f"Preset mix {where} thiếu `{key}`")
    return value


def _number(data: Mapping[str, Any], key: str, where: str) -> float:
    return float(_require(data, key, where))


@dataclass(frozen=True)
class ExportSettings:
    """Định dạng **Final** (WAV + MP3)."""

    sample_rate: int
    channels: int
    mp3_bitrate: str


@dataclass(frozen=True)
class LoudnessTarget:
    """Tham số `loudnorm`; `offset_db` chỉ dùng cho master của preset."""

    integrated_lufs: float
    true_peak_db: float
    range_lu: float
    offset_db: float = 0.0

    @property
    def target_lufs(self) -> float:
        return self.integrated_lufs + self.offset_db


@dataclass(frozen=True)
class DuckingSettings:
    """Sidechain compressor: music là main, voice là sidechain."""

    threshold: float
    ratio: float
    attack_ms: float
    release_ms: float


@dataclass(frozen=True)
class ReverbSettings:
    """Room impulse response tổng hợp cho `afir` (chỉ áp lên giọng)."""

    wet_db: float
    rt60_s: float
    predelay_ms: float
    damping_hz: float


@dataclass(frozen=True)
class MixPreset:
    """Một **Preset mix** đã load, đủ tham số để dựng graph ffmpeg."""

    name: str
    label: str
    music_db: float | None  # None = preset khô, không cần file nhạc
    highpass_hz: float
    voice_loudnorm: LoudnessTarget
    music_fade_in_s: float
    music_fade_out_s: float
    ducking: DuckingSettings
    reverb: ReverbSettings | None
    master: LoudnessTarget
    limiter_ceiling_db: float
    fade_out_s: float
    export: ExportSettings

    @classmethod
    def from_dict(
        cls,
        name: str,
        data: Mapping[str, Any],
        *,
        export: ExportSettings,
    ) -> "MixPreset":
        where = repr(name)
        if "music_db" not in data:
            raise MixPresetError(f"Preset mix {where} thiếu `music_db`")
        music_db = None if data["music_db"] is None else float(data["music_db"])
        voice_raw = _require(data, "voice_loudnorm", where)
        master_raw = _require(data, "master", where)
        duck_raw = _require(data, "ducking", where)
        reverb_raw = data.get("reverb")
        reverb = None
        if reverb_raw:
            rt60_s = _number(reverb_raw, "rt60_s", where)
            predelay_ms = _number(reverb_raw, "predelay_ms", where)
            damping_hz = _number(reverb_raw, "damping_hz", where)
            if rt60_s <= 0 or predelay_ms < 0 or damping_hz <= 0:
                raise MixPresetError(
                    f"Preset mix {where}: `reverb.rt60_s` > 0, `predelay_ms` >= 0, "
                    "`damping_hz` > 0"
                )
            reverb = ReverbSettings(
                wet_db=_number(reverb_raw, "wet_db", where),
                rt60_s=rt60_s,
                predelay_ms=predelay_ms,
                damping_hz=damping_hz,
            )
        return cls(
            name=name,
            label=str(data.get("label") or name),
            music_db=music_db,
            highpass_hz=_number(data, "highpass_hz", where),
            voice_loudnorm=LoudnessTarget(
                integrated_lufs=_number(voice_raw, "integrated_lufs", where),
                true_peak_db=_number(voice_raw, "true_peak_db", where),
                range_lu=_number(voice_raw, "range_lu", where),
            ),
            music_fade_in_s=_number(data, "music_fade_in_s", where),
            music_fade_out_s=_number(data, "music_fade_out_s", where),
            ducking=DuckingSettings(
                threshold=_number(duck_raw, "threshold", where),
                ratio=_number(duck_raw, "ratio", where),
                attack_ms=_number(duck_raw, "attack_ms", where),
                release_ms=_number(duck_raw, "release_ms", where),
            ),
            reverb=reverb,
            master=LoudnessTarget(
                integrated_lufs=_number(master_raw, "integrated_lufs", where),
                true_peak_db=_number(master_raw, "true_peak_db", where),
                range_lu=_number(master_raw, "range_lu", where),
                offset_db=_number(master_raw, "offset_db", where),
            ),
            limiter_ceiling_db=_number(data, "limiter_ceiling_db", where),
            fade_out_s=_number(data, "fade_out_s", where),
            export=export,
        )


@dataclass(frozen=True)
class MixBook:
    """Toàn bộ file preset mix: preset đang chọn, các preset có tên, export settings."""

    selected: str
    export: ExportSettings
    presets: dict[str, MixPreset] = field(default_factory=dict)

    def get(self, name: str | None = None) -> MixPreset:
        key = name or self.selected
        try:
            return self.presets[key]
        except KeyError:
            raise KeyError(
                f"không có Preset mix {key!r} (đã có: {sorted(self.presets)})"
            ) from None


def _load_export(raw: Mapping[str, Any], path: Path) -> ExportSettings:
    if not raw:
        raise MixPresetError(f"Preset mix {path} thiếu `export`")
    return ExportSettings(
        sample_rate=int(_require(raw, "sample_rate", str(path))),
        channels=int(_require(raw, "channels", str(path))),
        mp3_bitrate=str(_require(raw, "mp3_bitrate", str(path))),
    )


def load_mix_book(path: Path | str | None = None) -> MixBook:
    """Đọc `presets/mix.yaml` (hoặc file chỉ định) thành `MixBook`."""
    p = Path(path) if path is not None else DEFAULT_MIX_PATH
    if not p.exists():
        raise FileNotFoundError(f"thiếu Preset mix: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    export = _load_export(raw.get("export") or {}, p)
    presets = {
        str(name): MixPreset.from_dict(str(name), data or {}, export=export)
        for name, data in (raw.get("presets") or {}).items()
    }
    if not presets:
        raise MixPresetError(f"Preset mix rỗng: {p}")
    selected = str(raw.get("selected") or "")
    if selected not in presets:
        raise MixPresetError(
            f"Preset mix {p}: `selected` phải là một trong {sorted(presets)}, "
            f"nhận {selected!r}"
        )
    return MixBook(selected=selected, export=export, presets=presets)


def load_mix_preset(
    name: str | None = None, path: Path | str | None = None
) -> MixPreset:
    """Load một preset theo tên; `None` dùng preset `selected` trong YAML."""
    return load_mix_book(path).get(name)


def _num(value: float) -> str:
    return f"{float(value):g}"


def _loudnorm(target: LoudnessTarget) -> str:
    return (
        f"loudnorm=I={_num(target.target_lufs)}"
        f":TP={_num(target.true_peak_db)}"
        f":LRA={_num(target.range_lu)}"
    )


def _channel_layout(channels: int) -> str:
    if channels == 1:
        return "mono"
    if channels == 2:
        return "stereo"
    raise MixPresetError(f"export.channels phải là 1 hoặc 2, nhận {channels}")


def _fade_start(duration_s: float, fade_s: float) -> float:
    return max(0.0, float(duration_s) - float(fade_s))


def synthesize_room_ir(
    reverb: ReverbSettings, export: ExportSettings, *, seed: int = 42
) -> bytes:
    """Sinh WAV room impulse response mượt (không comb-filter/slapback) cho `afir`."""
    rate = export.sample_rate
    channels = export.channels
    _channel_layout(channels)
    n = max(1, int(round(rate * max(0.2, reverb.rt60_s * 1.2))))
    t = np.arange(n, dtype=np.float64) / rate
    pre_s = reverb.predelay_ms * 0.001
    pre_n = min(n, int(round(pre_s * rate)))

    # -60 dB tại rt60_s: exp(-ln(1000) * t / rt60_s)
    env = np.exp(-6.907755 * np.maximum(0.0, t - pre_s) / reverb.rt60_s)
    fade_n = min(n - pre_n, int(round(0.015 * rate)))
    ramp = np.zeros(n, dtype=np.float64)
    if pre_n < n:
        ramp[pre_n:] = 1.0
        if fade_n > 0:
            ramp[pre_n : pre_n + fade_n] = np.linspace(0.0, 1.0, fade_n)

    alpha = 1.0 - float(np.exp(-2.0 * np.pi * reverb.damping_hz / rate))
    rng = np.random.default_rng(seed)
    ir = np.zeros((n, channels), dtype=np.float64)
    for ch in range(channels):
        noise = rng.standard_normal(n)
        filtered = np.empty(n, dtype=np.float64)
        acc = 0.0
        for idx in range(n):
            acc += alpha * (noise[idx] - acc)
            filtered[idx] = acc
        shaped = filtered * env * ramp
        peak = float(np.max(np.abs(shaped)))
        if peak > 0:
            ir[:, ch] = (shaped / peak) * 0.9

    pcm = np.clip(ir * 32767.0, -32767.0, 32767.0).astype(np.int16).tobytes()
    return pcm_to_wav_bytes(pcm, rate, channels, 2)


def build_filter_complex(
    preset: MixPreset, *, voice_duration_s: float, has_music: bool
) -> str:
    """Dựng `-filter_complex` cho Final mix.

    highpass voice → voice loudnorm → resample về export rate → asplit
    → room reverb (`afir`, chỉ trên voice) → music volume/fade
    → sidechaincompress (music là main, voice là sidechain) → amix normalize=0
    → master loudnorm → limiter → fade out.
    """
    if voice_duration_s <= 0:
        raise ValueError("voice_duration_s phải > 0")
    if has_music and preset.music_db is None:
        raise MixPresetError(
            f"Preset mix {preset.name!r} không có nhạc (music_db=null); "
            "không thể mix với music."
        )

    dur = _num(voice_duration_s)
    rate = preset.export.sample_rate
    layout = _channel_layout(preset.export.channels)
    has_reverb = preset.reverb is not None

    # loudnorm nâng sample rate nội bộ lên 192 kHz; resample về `rate` ngay sau
    # đó để sidechain/afir/amix chạy đồng bộ ở `rate` và đúng layout.
    voice_prep = (
        f"[0:a]aresample={rate},aformat=channel_layouts={layout},"
        f"highpass=f={_num(preset.highpass_hz)},"
        f"{_loudnorm(preset.voice_loudnorm)},"
        f"aresample={rate},aformat=channel_layouts={layout}"
    )

    chain: list[str] = []
    voice_outputs: list[str] = []
    if has_music:
        voice_outputs.append("[v_sc]")
    if has_reverb:
        voice_outputs.extend(["[v_dry]", "[v_wet_in]"])
    else:
        voice_outputs.append("[voice]")

    if len(voice_outputs) == 1:
        chain.append(f"{voice_prep}{voice_outputs[0]}")
    else:
        chain.append(f"{voice_prep},asplit={len(voice_outputs)}{''.join(voice_outputs)}")

    if has_reverb:
        reverb = preset.reverb
        ir_idx = 2 if has_music else 1
        chain.append(
            f"[v_wet_in][{ir_idx}:a]afir=irnorm=2,volume={_num(reverb.wet_db)}dB[v_wet]"
        )
        chain.append("[v_dry][v_wet]amix=inputs=2:duration=first:normalize=0[voice]")

    current = "voice"
    if has_music:
        music_fade_start = _fade_start(voice_duration_s, preset.music_fade_out_s)
        chain.append(
            (
                f"[1:a]aresample={rate},aformat=channel_layouts={layout},"
                f"volume={_num(preset.music_db)}dB,"
                f"afade=t=in:st=0:d={_num(preset.music_fade_in_s)},"
                f"apad,atrim=0:{dur},asetpts=N/SR/TB,"
                f"afade=t=out:st={_num(music_fade_start)}"
                f":d={_num(preset.music_fade_out_s)}[music]"
            )
        )
        duck = preset.ducking
        chain.append(
            (
                f"[music][v_sc]sidechaincompress="
                f"threshold={_num(duck.threshold)}"
                f":ratio={_num(duck.ratio)}"
                f":attack={_num(duck.attack_ms)}"
                f":release={_num(duck.release_ms)}[ducked]"
            )
        )
        chain.append(
            (
                f"[ducked][voice]amix=inputs=2:duration=longest:normalize=0,"
                f"atrim=0:{dur},asetpts=N/SR/TB[mixed]"
            )
        )
        current = "mixed"

    chain.append(
        f"[{current}]{_loudnorm(preset.master)},aresample={rate},aformat=channel_layouts={layout}[master]"
    )

    limit = 10 ** (preset.limiter_ceiling_db / 20.0)
    chain.append(f"[master]alimiter=limit={limit:.6f}:level=false[limited]")

    fade_start = _fade_start(voice_duration_s, preset.fade_out_s)
    chain.append(
        (
            f"[limited]afade=t=out:st={_num(fade_start)}"
            f":d={_num(preset.fade_out_s)}[final]"
        )
    )
    return ";".join(chain)


def _resolve_preset(
    preset: MixPreset | str | None, preset_path: Path | str | None
) -> MixPreset:
    if isinstance(preset, MixPreset):
        return preset
    return load_mix_preset(preset, path=preset_path)


def _select_take(manifest: dict, take_index: int | None) -> dict:
    takes = manifest.get("takes") or []
    if not takes:
        raise MixError("Job chưa có Take nào; hãy render Bài thơ trước rồi mix.")
    index = take_index if take_index is not None else manifest.get("selected_take")
    if index is None:
        if len(takes) == 1:
            index = takes[0]["index"]
        else:
            raise MixError(
                "Job chưa chọn Take; chạy score_job để Auto-pick hoặc truyền --take."
            )
    take = next((t for t in takes if int(t["index"]) == int(index)), None)
    if take is None:
        raise MixError(f"Job không có Take index {index}.")
    return take


def _read_pcm(path: Path) -> tuple[bytes, int, int, int]:
    if not path.exists():
        raise MixError(f"thiếu file audio: {path}")
    return wav_bytes_to_pcm(path.read_bytes())


def _load_voice(
    job_dir: Path, manifest: dict, take: dict
) -> tuple[bytes, int, int, int, float]:
    """Take của Bài thơ, ghép Dẫn thơ + 0,9 giây im lặng phía trước nếu có."""
    take_path = job_dir / (take.get("audio") or f"take{int(take['index']) + 1}.wav")
    pcm, rate, channels, sampwidth = _read_pcm(take_path)

    intro = manifest.get("intro") or {}
    if intro.get("enabled") and intro.get("audio"):
        intro_pcm, intro_rate, intro_channels, intro_sampwidth = _read_pcm(
            job_dir / str(intro["audio"])
        )
        if (intro_rate, intro_channels, intro_sampwidth) != (
            rate,
            channels,
            sampwidth,
        ):
            raise MixError(
                "Dẫn thơ và Take khác định dạng canonical "
                f"({intro_rate} Hz/{intro_channels}ch vs {rate} Hz/{channels}ch); "
                "hãy render lại Dẫn thơ trước khi mix."
            )
        if channels == 1 and sampwidth == 2:
            pcm = stitch_segments_pcm(
                [intro_pcm, pcm],
                [INTRO_GAP_S],
                sample_rate=rate,
                trim_silence=True,
                match_levels=True,
            )
        else:
            pcm = join_intro_and_poem(
                intro_pcm,
                pcm,
                INTRO_GAP_S,
                sample_rate=rate,
                channels=channels,
                sampwidth=sampwidth,
            )
    elif intro.get("enabled"):
        raise MixError(
            "Dẫn thơ đang bật nhưng chưa có intro.wav; chạy `pipeline.intro retry` "
            "trước khi mix."
        )

    duration = wav_duration_s(pcm, rate, channels, sampwidth)
    if duration <= 0:
        raise MixError("Take rỗng (0 giây); không thể mix.")
    return pcm, rate, channels, sampwidth, duration


def _is_digital_silence(pcm: bytes) -> bool:
    if not pcm:
        return True
    return not np.any(np.frombuffer(pcm, dtype=np.int16))


def _temp_path(job_dir: Path, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix=".mix-", suffix=suffix, dir=job_dir)
    os.close(fd)
    return Path(name)


def _run_ffmpeg(ffmpeg: str, args: list[str]) -> None:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tail = "\n".join(
            (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        )
        raise MixError(f"ffmpeg mix thất bại (exit {proc.returncode}):\n{tail}")


def _encode_mp3(
    ffmpeg: str, wav_path: Path, mp3_path: Path, export: ExportSettings
) -> None:
    _run_ffmpeg(
        ffmpeg,
        [
            "-i",
            str(wav_path),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            export.mp3_bitrate,
            str(mp3_path),
        ],
    )


def _write_silent_final(
    wav_path: Path,
    mp3_path: Path,
    export: ExportSettings,
    duration_s: float,
    ffmpeg: str,
) -> None:
    frames = int(round(duration_s * export.sample_rate))
    silence = b"\x00" * (frames * export.channels * 2)
    wav_path.write_bytes(
        pcm_to_wav_bytes(silence, export.sample_rate, export.channels, 2)
    )
    _encode_mp3(ffmpeg, wav_path, mp3_path, export)


def _render_final(
    *,
    job_dir: Path,
    preset: MixPreset,
    voice_pcm: bytes,
    rate: int,
    channels: int,
    sampwidth: int,
    duration_s: float,
    music: Path | None,
    take_index: int,
    ffmpeg: str,
) -> dict[str, Any]:
    export = preset.export
    wav_path = job_dir / "final.wav"
    mp3_path = job_dir / "final.mp3"
    tmp_voice = _temp_path(job_dir, ".wav")
    tmp_ir = _temp_path(job_dir, ".wav") if preset.reverb is not None else None
    tmp_wav = _temp_path(job_dir, ".wav")
    tmp_mp3 = _temp_path(job_dir, ".mp3")
    try:
        tmp_voice.write_bytes(pcm_to_wav_bytes(voice_pcm, rate, channels, sampwidth))

        if music is None and _is_digital_silence(voice_pcm):
            # alimiter sau loudnorm tạo noise trên input toàn số 0; im lặng thì
            # không có gì để mix, xuất im lặng đúng định dạng.
            _write_silent_final(tmp_wav, tmp_mp3, export, duration_s, ffmpeg)
        else:
            graph = build_filter_complex(
                preset, voice_duration_s=duration_s, has_music=music is not None
            )
            args = ["-i", str(tmp_voice)]
            if music is not None:
                args += ["-i", str(music)]
            if tmp_ir is not None and preset.reverb is not None:
                tmp_ir.write_bytes(synthesize_room_ir(preset.reverb, export))
                args += ["-i", str(tmp_ir)]
            args += [
                "-filter_complex",
                graph,
                "-map",
                "[final]",
                "-ar",
                str(export.sample_rate),
                "-ac",
                str(export.channels),
                "-c:a",
                "pcm_s16le",
                str(tmp_wav),
            ]
            _run_ffmpeg(ffmpeg, args)
            _encode_mp3(ffmpeg, tmp_wav, tmp_mp3, export)

        final_pcm, final_rate, final_channels, final_sampwidth = wav_bytes_to_pcm(
            tmp_wav.read_bytes()
        )
        final_duration = wav_duration_s(
            final_pcm, final_rate, final_channels, final_sampwidth
        )
        measurement: LoudnessMeasurement = measure_ebur128(
            final_pcm, final_rate, final_channels, final_sampwidth
        )
        os.replace(tmp_wav, wav_path)
        os.replace(tmp_mp3, mp3_path)
    finally:
        for path in (tmp_voice, tmp_ir, tmp_wav, tmp_mp3):
            if path is not None:
                path.unlink(missing_ok=True)

    return {
        "wav": wav_path.name,
        "mp3": mp3_path.name,
        "preset": preset.name,
        "take_index": int(take_index),
        "music": str(music) if music is not None else None,
        # Reverb/limiter có thể nhả thêm đuôi sau `atrim`; báo độ dài file thật.
        "duration_s": round(final_duration, 3),
        "sample_rate": export.sample_rate,
        "channels": export.channels,
        "lufs": measurement.integrated_lufs,
        "true_peak_db": measurement.true_peak_db,
    }


def mix_job(
    job_dir: Path | str,
    *,
    preset: MixPreset | str | None = None,
    preset_path: Path | str | None = None,
    music_path: Path | str | None = None,
    take_index: int | None = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    """Mix **Take** đã chọn (+ **Dẫn thơ**) thành **Final** WAV/MP3.

    Chỉ đọc file trong Job, không gọi TTS — remix đổi preset không tốn tiền.
    Lỗi giữ nguyên **Take** và đánh dấu stage `mix` failed để remix lại.
    """
    job_dir = Path(job_dir)
    store = JobStore(job_dir)

    def begin(current: dict) -> dict:
        stage_running(current, "mix")
        current["state"] = "running"
        return current

    store.update(begin)

    try:
        resolved = _resolve_preset(preset, preset_path)
        executable = shutil.which(ffmpeg) or (
            ffmpeg if Path(ffmpeg).exists() else ""
        )
        if not executable:
            raise MixError(
                "thiếu ffmpeg/ffprobe (dependency hệ thống). Cài ffmpeg rồi chạy lại."
            )

        music: Path | None = None
        if resolved.music_db is not None:
            music = Path(music_path or Config.load().music_path)

        manifest = store.read()
        take = _select_take(manifest, take_index)
        voice_pcm, rate, channels, sampwidth, duration = _load_voice(
            job_dir, manifest, take
        )
        if music is not None and not music.exists():
            raise MixError(
                f"Preset mix {resolved.name!r} cần nhạc nền nhưng thiếu file: {music} "
                "(đặt file đúng MUSIC_PATH hoặc dùng preset `san_khau_kho`)."
            )
        payload = _render_final(
            job_dir=job_dir,
            preset=resolved,
            voice_pcm=voice_pcm,
            rate=rate,
            channels=channels,
            sampwidth=sampwidth,
            duration_s=duration,
            music=music,
            take_index=int(take["index"]),
            ffmpeg=executable,
        )
    except Exception as exc:
        def fail_mix(current: dict) -> dict:
            stage_finished(current, "mix", error=str(exc))
            record_error(current, "mix", exc)
            # Không quảng cáo Final cũ như thể nó thuộc preset vừa remix lỗi;
            # file cũ vẫn nằm trên đĩa cho tới lần mix thành công kế tiếp.
            current["final"] = None
            current["state"] = infer_state(current)
            return current

        store.update(fail_mix)
        raise

    def finish_mix(current: dict) -> dict:
        current["final"] = payload
        current["errors"] = [
            error
            for error in current.get("errors", [])
            if error.get("stage") != "mix"
        ]
        stage_finished(current, "mix")
        current["state"] = infer_state(current)
        return current

    return store.update(finish_mix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-mix",
        description="Mix Take đã chọn (+ Dẫn thơ) thành Final WAV/MP3.",
    )
    parser.add_argument("job_dir")
    parser.add_argument("--preset", default=None, help="Preset mix trong presets/mix.yaml")
    parser.add_argument(
        "--music", default=None, help="file nhạc nền (mặc định MUSIC_PATH)"
    )
    parser.add_argument("--take", type=int, default=None, help="Take index (0-based)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    config = Config.load()
    try:
        manifest = mix_job(
            args.job_dir,
            preset=args.preset,
            music_path=args.music or config.music_path,
            take_index=args.take,
            ffmpeg=args.ffmpeg,
        )
    except (MixError, MixPresetError, KeyError, FileNotFoundError, ValueError) as exc:
        sys.exit(f"Không mix được Final: {exc}")

    final = manifest["final"]
    print(f"preset={final['preset']} take={final['take_index']}")
    print(f"final_wav={final['wav']}")
    print(f"final_mp3={final['mp3']}")
    print(f"duration_s={final['duration_s']:.2f}")
    print(f"lufs={final['lufs']} true_peak_db={final['true_peak_db']}")
    print(f"state={manifest['state']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

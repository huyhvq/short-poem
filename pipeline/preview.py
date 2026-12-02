"""Preview — xem **Văn bản đọc**, **Pause plan**, Thể thơ, Tiếng, thời lượng, cost 0đ.

CLI: `python -m pipeline.preview <poem.txt> [--title T] [--author A]
      [--rhythm-preset NAME] [--respell SOURCE=TARGET ...]
      [--emphasis LINE:SYLLABLE ...] [--json]`

Module này **không** tạo Provider, không đọc `GEMINI_API_KEY`, không gọi mạng.
Cost chỉ là ước lượng từ `presets/providers.yaml`; nếu không load được pricing thì
hiện unknown/0 thay vì fail.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .normalize import apply_speech_text_override, normalize
from .respell import load_global_respell, merge_respell_maps
from .rhythm import RhythmPreset, load_rhythm_preset
from .types import EmphasisSpan

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROVIDERS_PATH = REPO_ROOT / "presets" / "providers.yaml"

METER_LABELS = {"luc_bat": "lục bát", "that_ngon": "thất ngôn", "tu_do": "tự do"}


@dataclass(frozen=True)
class _PreviewCapabilities:
    """Capability profile tối thiểu, chọn bằng flag (không cần API key)."""

    supports_angle_tags: bool = True
    supports_caps_emphasis: bool = True


def parse_respell_args(items: list[str]) -> dict[str, str]:
    """`["ĐT=điện thoại"]` -> {"ĐT": "điện thoại"} (tách ở dấu `=` đầu tiên)."""
    mapping: dict[str, str] = {}
    for item in items:
        source, sep, target = item.partition("=")
        if not sep or not source:
            raise ValueError(f"--respell cần dạng SOURCE=TARGET, nhận {item!r}")
        mapping[source] = target
    return mapping


def parse_emphasis_args(items: list[str]) -> list[EmphasisSpan]:
    """`["1:2", "1:4", "3:7"]` -> span 0-based, gộp vị trí cùng Dòng.

    CLI dùng số Dòng 1-based và vị trí Tiếng 1-based cho tự nhiên; `EmphasisSpan`
    lưu `line_index` 0-based để khớp `PauseEvent`.
    """
    by_line: dict[int, list[int]] = {}
    for item in items:
        line_s, sep, syl_s = item.partition(":")
        if not sep:
            raise ValueError(f"--emphasis cần dạng LINE:SYLLABLE, nhận {item!r}")
        try:
            line = int(line_s)
            syllable = int(syl_s)
        except ValueError:
            raise ValueError(f"--emphasis cần số nguyên LINE:SYLLABLE, nhận {item!r}") from None
        if line < 1 or syllable < 1:
            raise ValueError(f"--emphasis dùng số 1-based (LINE:SYLLABLE), nhận {item!r}")
        by_line.setdefault(line - 1, []).append(syllable)
    return [
        EmphasisSpan(line_index=line, syllable_positions=tuple(sorted(set(positions))))
        for line, positions in sorted(by_line.items())
    ]


def load_tts_pricing(path: Path | str | None = None) -> dict[str, Any] | None:
    """Đọc pricing TTS từ `presets/providers.yaml`; lỗi/thiếu -> None (không raise)."""
    p = Path(path) if path is not None else DEFAULT_PROVIDERS_PATH
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    tts = (data.get("gemini") or {}).get("tts") or {}
    pricing = tts.get("pricing")
    if not pricing:
        return None
    return {"model": tts.get("model"), "pricing": pricing}


def estimate_cost(
    duration_s: float,
    price_info: dict[str, Any] | None,
    *,
    takes: int = 1,
) -> tuple[float, dict[str, Any], bool]:
    """Ước lượng cost TTS = audio token × output price. Trả (usd, basis, available)."""
    if not price_info:
        return 0.0, {"available": False}, False
    pricing = price_info.get("pricing") or {}
    tokens_per_s = float(pricing.get("audio_tokens_per_second") or 25)
    output_rate = float(pricing.get("output_usd_per_1m") or 0.0)
    tokens = duration_s * tokens_per_s
    usd = tokens / 1_000_000 * output_rate * takes
    basis = {
        "available": True,
        "model": price_info.get("model"),
        "takes": takes,
        "audio_tokens_per_second": tokens_per_s,
        "output_usd_per_1m": output_rate,
        "estimated_audio_tokens": round(tokens, 2),
    }
    return round(usd, 8), basis, True


def build_preview(
    poem_text: str,
    *,
    title: str = "",
    author: str = "",
    rhythm: RhythmPreset | dict | str | None = None,
    respell_map: dict[str, str] | None = None,
    apply_global_respell: bool = True,
    global_respell_path: Path | str | None = None,
    speech_text_override: str | None = None,
    emphasis_spans: list[EmphasisSpan] | None = None,
    capabilities: Any | None = None,
    price_info: dict[str, Any] | None = None,
    takes: int = 1,
) -> dict[str, Any]:
    """Dựng dict preview (JSON-friendly) từ normalize + cost estimate."""
    if isinstance(rhythm, RhythmPreset):
        preset = rhythm
    elif isinstance(rhythm, str):
        preset = load_rhythm_preset(rhythm)
    elif isinstance(rhythm, dict):
        preset = RhythmPreset.from_dict(str(rhythm.get("name") or "custom"), rhythm)
    else:
        preset = load_rhythm_preset()
    global_respell = load_global_respell(global_respell_path)
    job_respell = dict(respell_map or {})
    applied_respell = merge_respell_maps(
        global_respell, job_respell, apply_global=apply_global_respell
    )
    result = normalize(
        poem_text,
        title=title,
        author=author,
        capabilities=capabilities,
        rhythm=preset,
        respell_map=applied_respell,
        emphasis_spans=emphasis_spans,
    )
    effective_speech, speech_edited, override_warn = apply_speech_text_override(
        result, speech_text_override
    )
    warnings = list(result.warnings)
    if override_warn:
        warnings.append(override_warn)
    cost_usd, cost_basis, pricing_available = estimate_cost(
        result.estimated_duration_s, price_info, takes=takes
    )
    return {
        "title": title,
        "author": author,
        "rhythm_preset": preset.name,
        "rhythm_label": preset.label,
        "meter": result.meter,
        "meter_label": METER_LABELS.get(result.meter, result.meter),
        "syllable_counts": list(result.syllable_counts),
        "original_text": result.original_text,
        "normalized_speech_text": result.speech_text,
        "speech_text": effective_speech,
        "speech_text_edited": speech_edited,
        "apply_global_respell": bool(apply_global_respell),
        "respell_global": global_respell if apply_global_respell else {},
        "respell_job": job_respell,
        "respell_applied": applied_respell,
        "lines": [
            {
                "index": i,
                "original": line.original,
                "syllables": line.syllables,
                "stanza_index": line.stanza_index,
            }
            for i, line in enumerate(result.lines)
        ],
        "emphasis": [
            {"line_index": span.line_index, "syllable_positions": list(span.syllable_positions)}
            for span in result.emphasis_spans
        ],
        "pause_plan": [
            {
                "kind": event.kind,
                "line_index": event.line_index,
                "syllable_position": event.syllable_position,
                "target_seconds": event.target_seconds,
            }
            for event in result.pause_plan
        ],
        "estimated_duration_s": result.estimated_duration_s,
        "estimated_cost_usd": cost_usd,
        "pricing_available": pricing_available,
        "cost_basis": cost_basis,
        "warnings": warnings,
    }


def format_human(data: dict[str, Any]) -> str:
    """Định dạng preview dễ đọc cho terminal."""
    out: list[str] = []
    header = " ".join(part for part in (data["title"], data["author"]) if part)
    if header:
        out.append(f"Bài thơ: {header}")
        out.append("")

    out.append("Văn bản gốc:")
    out.append(data["original_text"])
    out.append("")
    out.append("Văn bản đọc:")
    out.append(data["speech_text"])
    out.append("")
    out.append(f"Thể thơ: {data['meter_label']} ({data['meter']})")
    out.append("Số Tiếng mỗi Dòng: " + ", ".join(str(c) for c in data["syllable_counts"]))
    out.append(f"Preset nhịp: {data['rhythm_preset']} — {data['rhythm_label']}")
    out.append("Pause plan:")
    if data["pause_plan"]:
        for event in data["pause_plan"]:
            out.append(
                f"  - {event['kind']}: Dòng {event['line_index'] + 1}, "
                f"sau Tiếng {event['syllable_position']}, "
                f"{event['target_seconds']:.2f}s"
            )
    else:
        out.append("  (trống)")

    out.append(f"Thời lượng ước tính: {data['estimated_duration_s']:.2f}s")
    if data["pricing_available"]:
        basis = data["cost_basis"]
        out.append(
            f"Cost ước tính: {data['estimated_cost_usd']:.6f} USD "
            f"({basis.get('takes', 1)} Take, {basis.get('model') or 'unknown model'})"
        )
    else:
        out.append("Cost ước tính: unknown (không load được pricing)")

    out.append("Cảnh báo:")
    if data["warnings"]:
        out.extend(f"  - {warning}" for warning in data["warnings"])
    else:
        out.append("  (không có)")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="preview",
        description="Xem trước Văn bản đọc + Pause plan + cost ước tính (0đ, không gọi provider).",
    )
    parser.add_argument("poem_file", help="file text bài thơ")
    parser.add_argument("--title", default="")
    parser.add_argument("--author", default="")
    parser.add_argument("--rhythm-preset", default=None, help="tên Preset nhịp trong presets/rhythm.yaml")
    parser.add_argument("--respell", action="append", default=[], metavar="SOURCE=TARGET")
    parser.add_argument("--no-global-respell", action="store_true", help="bỏ qua presets/respell.yaml dùng chung")
    parser.add_argument("--emphasis", action="append", default=[], metavar="LINE:SYLLABLE")
    parser.add_argument("--no-angle-tags", action="store_true", help="giả lập provider thiếu angle tags")
    parser.add_argument("--no-caps-emphasis", action="store_true", help="giả lập provider thiếu caps emphasis")
    parser.add_argument("--json", action="store_true", help="in JSON thay vì text")
    args = parser.parse_args(argv)

    try:
        poem_text = Path(args.poem_file).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"Lỗi: không đọc được file bài thơ: {exc}", file=sys.stderr)
        return 2

    try:
        respell_map = parse_respell_args(args.respell)
        emphasis_spans = parse_emphasis_args(args.emphasis)
        preset = load_rhythm_preset(args.rhythm_preset)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 2

    capabilities = _PreviewCapabilities(
        supports_angle_tags=not args.no_angle_tags,
        supports_caps_emphasis=not args.no_caps_emphasis,
    )

    try:
        data = build_preview(
            poem_text,
            title=args.title,
            author=args.author,
            rhythm=preset,
            respell_map=respell_map,
            apply_global_respell=not args.no_global_respell,
            emphasis_spans=emphasis_spans,
            capabilities=capabilities,
            price_info=load_tts_pricing(),
        )
    except ValueError as exc:
        # Capability thiếu hoặc Bài thơ rỗng: fail-fast, không in preview dở dang.
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(format_human(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

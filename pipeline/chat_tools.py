"""Gemini Chat function declarations, tool executor & multi-turn orchestrator.

Cầu nối giữa `ChatProvider` (SSE streaming + Gemini `functionDeclarations`) và
lớp domain (`controls.preview_poem`, `audition.list_voices`, `music`, `rhythm`,
`mix`, `JobStore`, `ChatStore`).

Nguyên tắc an toàn:
- Server không bao giờ tự gọi TTS hay `/api/render` trong tool loop.
- Mọi thao tác tốn phí / thay đổi audio cuối (`render`, `select_take`, `remix`,
  `retry_intro`) chỉ sinh thẻ `pending_confirmation` để người dùng tự bấm.
- Giới hạn mặc định `MAX_TOOL_ROUNDS = 12` vòng tool mỗi lượt (có thể cấu hình qua
  `Config.chat_max_tool_rounds` / `CHAT_MAX_TOOL_ROUNDS`), kèm 1 lượt tổng hợp cuối
  không truyền `tools` nếu vòng cuối vẫn gọi tool.
"""
from __future__ import annotations

import copy
import inspect
import secrets
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

from .api.paths import resolve_job_dir
from .audition import filter_candidates, list_voices
from .chat import estimate_chat_cost
from .chat_store import ChatStore, build_gemini_contents
from .config import DEFAULT_CHAT_MAX_TOOL_ROUNDS, REPO_ROOT, Config
from .controls import preview_poem
from .jobstore import JobStore, ManifestError
from .mix import MixBook, load_mix_book
from .music import MusicPathError, list_music_tracks, normalize_music_choice
from .normalize import MAX_POEM_LINES, MAX_POEM_SYLLABLES, validate_poem_limits
from .preview import load_tts_pricing
from .provider import ChatProvider
from .respell import DEFAULT_RESPELL_PATH, validate_respell_entries
from .retry import ProviderHTTPError
from .rhythm import RhythmBook, load_rhythm_book
from .spell import validate_angle_tags
from .types import ChatToolCall
from .usage import usage_tokens
from .voices import validate_voice_id

MAX_TOOL_ROUNDS = DEFAULT_CHAT_MAX_TOOL_ROUNDS
CATALOG_RESULT_LIMIT = 25
JOB_ACTION_KINDS = frozenset({"select_take", "remix", "retry_intro"})

CHAT_FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "get_studio_context",
        "description": (
            "Đọc ngữ cảnh hiện tại của Console: form_state đang soạn, danh sách "
            "Preset nhịp, Preset mix, Giọng đã lưu, nhạc nền trong kho, giới hạn Take, "
            "và tóm tắt Job đang mở (nếu có job_id)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "search_voice_catalog",
        "description": (
            "Tìm Giọng đọc tiếng Việt (vi-VN) trong danh mục đã lưu và catalog Provider. "
            "Dùng khi người dùng mô tả chất giọng (nam trầm, nữ ấm, giọng cao...) chưa có sẵn."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "gender": {
                    "type": "STRING",
                    "description": "Lọc giới tính: 'female' hoặc 'male'.",
                    "enum": ["female", "male"],
                },
                "pitch": {
                    "type": "STRING",
                    "description": "Lọc cao độ: 'low', 'medium', hoặc 'high'.",
                    "enum": ["low", "medium", "high"],
                },
                "query": {
                    "type": "STRING",
                    "description": "Từ khoá tìm kiếm theo id, tên hiển thị, mô tả hoặc ghi chú giọng.",
                },
            },
        },
    },
    {
        "name": "preview_poem_settings",
        "description": (
            "Xem trước (0đ) Văn bản đọc, Thể thơ, số Dòng, số Tiếng, thời lượng và "
            "chi phí TTS ước tính; đồng thời kiểm tra giới hạn tối đa 32 Dòng / 280 Tiếng."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "poem": {
                    "type": "STRING",
                    "description": "Toàn bộ văn bản Bài thơ cần kiểm tra và chuẩn hoá.",
                },
                "title": {"type": "STRING", "description": "Tên Bài thơ (tuỳ chọn)."},
                "author": {"type": "STRING", "description": "Tên tác giả (tuỳ chọn)."},
                "rhythm": {
                    "type": "STRING",
                    "description": "Tên Preset nhịp (ví dụ: chuan, tu_nhien, ngat_dai).",
                },
                "respell": {
                    "type": "OBJECT",
                    "description": "Map Respell riêng cho Job dạng {từ_gốc: đọc_thành}.",
                },
                "apply_global_respell": {
                    "type": "BOOLEAN",
                    "description": "Có áp dụng Respell dùng chung hay không (mặc định true).",
                },
                "speech_text": {
                    "type": "STRING",
                    "description": "Văn bản đọc ghi đè thủ công (tuỳ chọn).",
                },
                "takes": {
                    "type": "INTEGER",
                    "description": "Số Take dự kiến để tính chi phí TTS ước tính.",
                },
            },
            "required": ["poem"],
        },
    },
    {
        "name": "update_composer_form",
        "description": (
            "Áp dụng cấu hình tối ưu lên Form soạn thảo trên UI (Bài thơ, Giọng, Style, "
            "Preset nhịp, Preset mix, nhạc nền, Dẫn thơ, Respell, số Take). Chỉ truyền các "
            "trường cần cập nhật."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "poem": {"type": "STRING", "description": "Văn bản Bài thơ."},
                "title": {"type": "STRING", "description": "Tên Bài thơ."},
                "author": {"type": "STRING", "description": "Tác giả Bài thơ."},
                "voice": {
                    "type": "STRING",
                    "description": "voice_id hợp lệ từ voices đã lưu hoặc search_voice_catalog.",
                },
                "voice_label": {
                    "type": "STRING",
                    "description": "Nhãn hiển thị của Giọng (nhất là giọng tạm từ catalog).",
                },
                "voice_gender": {
                    "type": "STRING",
                    "description": "Giới tính Giọng ('female' hoặc 'male').",
                },
                "voice_pitch": {
                    "type": "STRING",
                    "description": "Cao độ Giọng ('low', 'medium', 'high').",
                },
                "style": {
                    "type": "STRING",
                    "description": (
                        "Style tiếng Anh ngắn gọn <= 16 từ mô tả sắc thái cảm xúc và nhịp độ, "
                        "tách bạch đặc điểm nhân khẩu học của Giọng."
                    ),
                },
                "rhythm": {"type": "STRING", "description": "Tên Preset nhịp hợp lệ."},
                "mix_preset": {"type": "STRING", "description": "Tên Preset mix hợp lệ."},
                "music": {"type": "STRING", "description": "Đường dẫn hoặc tên file nhạc nền."},
                "takes": {"type": "INTEGER", "description": "Số Take (1..takes_max)."},
                "intro_enabled": {"type": "BOOLEAN", "description": "Bật/tắt Dẫn thơ."},
                "intro_text": {"type": "STRING", "description": "Lời Dẫn thơ tự sự bằng tiếng Việt."},
                "intro_style": {
                    "type": "STRING",
                    "description": "Style tiếng Anh cho Dẫn thơ (tuỳ chọn).",
                },
                "respell": {
                    "type": "OBJECT",
                    "description": "Map Respell theo Job dạng {từ_gốc: đọc_thành}.",
                },
                "apply_global_respell": {
                    "type": "BOOLEAN",
                    "description": "Có áp dụng Respell dùng chung hay không.",
                },
                "bypass_cache": {
                    "type": "BOOLEAN",
                    "description": "Bỏ qua cache TTS khi Render.",
                },
            },
        },
    },
    {
        "name": "request_render_confirmation",
        "description": (
            "Tạo thẻ xác nhận Render TTS trên UI để người dùng tự bấm kích hoạt. "
            "KHÔNG bao giờ tự ý Render hay nói TTS đã bắt đầu chạy."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "summary": {
                    "type": "STRING",
                    "description": "Tóm tắt ngắn gọn cấu hình sắp Render (Giọng, Style, Preset mix, số Take...).",
                },
                "estimated_cost_usd": {
                    "type": "NUMBER",
                    "description": "Chi phí TTS ước tính (USD) từ preview_poem_settings (nếu có).",
                },
            },
            "required": ["summary"],
        },
    },
    {
        "name": "request_job_action_confirmation",
        "description": (
            "Tạo thẻ xác nhận thao tác hậu kỳ trên Job đang mở: chọn Take (select_take), "
            "Remix lại Final (remix), hoặc tạo lại Dẫn thơ (retry_intro). "
            "Lưu ý: take_index là 0-based (Take #1 -> take_index=0, Take #2 -> take_index=1)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "Loại thao tác hậu kỳ Job.",
                    "enum": ["select_take", "remix", "retry_intro"],
                },
                "summary": {
                    "type": "STRING",
                    "description": "Tóm tắt hành động để hiển thị trên thẻ xác nhận.",
                },
                "take_index": {
                    "type": "INTEGER",
                    "description": "Chỉ số Take 0-based (0 = Take #1, 1 = Take #2...). Bắt buộc khi action='select_take'.",
                },
                "mix_preset": {
                    "type": "STRING",
                    "description": "Tên Preset mix mới (tuỳ chọn cho select_take / remix).",
                },
                "music": {
                    "type": "STRING",
                    "description": "Nhạc nền mới (tuỳ chọn cho select_take / remix).",
                },
                "intro_text": {
                    "type": "STRING",
                    "description": "Nội dung Dẫn thơ mới (tuỳ chọn cho retry_intro).",
                },
                "intro_style": {
                    "type": "STRING",
                    "description": "Style tiếng Anh cho Dẫn thơ (tuỳ chọn cho retry_intro).",
                },
            },
            "required": ["action", "summary"],
        },
    },
]

_TOOL_RUNNING_LABELS = {
    "get_studio_context": "Đang đọc ngữ cảnh Studio...",
    "search_voice_catalog": "Đang tra cứu catalog Giọng...",
    "preview_poem_settings": "Đang kiểm tra Bài thơ & Xem trước (0đ)...",
    "update_composer_form": "Đang cập nhật cấu hình lên Form...",
    "request_render_confirmation": "Đang chuẩn bị thẻ xác nhận Render...",
    "request_job_action_confirmation": "Đang chuẩn bị thẻ xác nhận thao tác Job...",
}

_TOOL_DONE_LABELS = {
    "get_studio_context": "Đã đọc ngữ cảnh Studio",
    "search_voice_catalog": "Đã tra cứu catalog Giọng",
    "preview_poem_settings": "Đã kiểm tra Bài thơ (0đ)",
    "update_composer_form": "Đã áp dụng cấu hình lên Form",
    "request_render_confirmation": "Đã tạo thẻ xác nhận Render",
    "request_job_action_confirmation": "Đã tạo thẻ xác nhận thao tác Job",
}


def build_chat_system_prompt() -> str:
    """System prompt tiếng Việt chuẩn thuật ngữ `GLOSSARY.md` cho Trợ lý Gemini."""
    return f"""Bạn là Trợ lý Gemini của phòng thu đọc thơ tiếng Việt short-poem.
Hãy giao tiếp bằng tiếng Việt tự nhiên, ngắn gọn, rõ ràng và tuân thủ chuẩn thuật ngữ sau:
- Dùng đúng các khái niệm: **Bài thơ**, **Dòng**, **Khổ**, **Tiếng**, **Văn bản đọc**, **Dẫn thơ**, **Giọng**, **Style**, **Preset nhịp**, **Preset mix**, **Take**, **Remix**, **Respell**, **Score**, **Auto-pick**, **Final**, **Job**.

Quy trình hội thoại tự nhiên (ưu tiên đúng thứ tự):
1. **Hỏi / xác định Bài thơ trước tiên**:
   - Luôn gọi `get_studio_context` để kiểm tra xem trên Form đã có **Bài thơ** hay chưa (hoặc người dùng có vừa dán **Bài thơ** trong tin nhắn không, hoặc có đang mở một **Job** để hậu kỳ không).
   - Nếu đang ở trạng thái bản thảo mới mà **chưa có Bài thơ** (cả tin nhắn lẫn `form_state.poem` đều trống): **KHÔNG** chọn **Giọng**, **KHÔNG** gọi `update_composer_form`, và **KHÔNG** gọi `request_render_confirmation` vội. Hãy hỏi người dùng dán **Bài thơ** cần tạo audio (hoặc hỏi tên bài / chủ đề để gợi ý 4–8 **Dòng**).
2. **Dựa vào Bài thơ để gợi ý Giọng & hỏi mong muốn Style**:
   - Khi đã có **Bài thơ**, kiểm tra độ dài và cấu trúc qua `preview_poem_settings` (0đ). Nếu vượt ngưỡng **{MAX_POEM_LINES} Dòng** hoặc **{MAX_POEM_SYLLABLES} Tiếng** (ví dụ toàn bài *Tây Tiến* 34 **Dòng**), cảnh báo rõ và gợi ý chọn trích đoạn tiêu biểu hoặc chia **Khổ** 4–8 **Dòng** trước.
   - Nếu người dùng **chưa** nêu rõ yêu cầu **Giọng** đọc hoặc **Style** biểu cảm (ví dụ chỉ mới gửi **Bài thơ** hoặc nhờ tư vấn): hãy phân tích ngắn gọn sắc thái bài thơ, tra `search_voice_catalog` + các preset hiện có, có thể lưu tạm **Bài thơ** lên Form bằng `update_composer_form`, rồi **gợi ý 1–2 hướng Giọng đọc phù hợp và hỏi người dùng muốn Style / cảm xúc / nhạc nền như thế nào** (chưa gọi `request_render_confirmation` khi chưa chốt hướng đọc).
3. **Chốt cấu hình, cập nhật UI & kích hoạt TTS qua xác nhận**:
   - Khi đã có **Bài thơ** VÀ người dùng đã nêu rõ (hoặc đồng ý) **Giọng** / **Style** (hoặc đang hậu kỳ **Job** sẵn có): thực hiện đầy đủ các bước sau rồi mới mời xác nhận.

Nguyên tắc kỹ thuật bắt buộc:
1. **Đọc ngữ cảnh Studio trước khi đoán**: Dùng `get_studio_context` để xem Form hiện tại, danh sách **Preset nhịp**, **Preset mix**, kho nhạc nền, **Giọng** đã lưu và thông tin **Job** đang mở (các **Take**, **Score**, **Dẫn thơ**, lỗi).
2. **Tìm Giọng phù hợp**: Nếu người dùng yêu cầu một **Giọng** (ví dụ: nam trầm, nữ ấm, giọng cao, trung niên...) chưa có trong danh sách đã lưu, gọi `search_voice_catalog` (lọc `gender`/`pitch`/`query`) để tìm đúng `voice_id` từ catalog `vi-VN`.
3. **Tách bạch Giọng và Style**:
   - **Giọng** là danh tính giọng đọc (`voice_id`, giới tính, độ tuổi, vùng miền, cao độ).
   - **Style** là chỉ thị tiếng Anh ngắn gọn (tối đa <= 16 từ) mô tả thuần tuý sắc thái cảm xúc và nhịp độ biểu diễn, KHÔNG nhồi tuổi tác, giới tính hay vùng miền vào **Style**.
   - Ví dụ chuẩn: `"deep nostalgic contemplative tone, slow deliberate recitation, calm studio recording"`.
4. **Kiểm tra giới hạn Bài thơ bằng `preview_poem_settings` (0đ)**:
   - Mỗi khi thiết lập hoặc chỉnh sửa **Bài thơ**, luôn gọi `preview_poem_settings` để kiểm tra **Thể thơ**, **Văn bản đọc**, thời lượng, chi phí ước tính và giới hạn tối đa **{MAX_POEM_LINES} Dòng** / **{MAX_POEM_SYLLABLES} Tiếng**.
5. **Cập nhật UI tức thì**: Gọi `update_composer_form` để điền trực tiếp các thông số đã tối ưu (**Bài thơ**, **Giọng**, **Style**, **Preset nhịp**, **Preset mix**, nhạc nền, **Dẫn thơ**, **Respell**, số **Take**) lên giao diện.
6. **Không bao giờ tự chạy TTS hay khẳng định đã Render/Remix**:
   - Mọi thao tác tốn phí hoặc đổi **Final** phải kết thúc bằng `request_render_confirmation` (khi tạo **Job** mới) hoặc `request_job_action_confirmation` (`select_take`, `remix`, `retry_intro` khi đang mở **Job**).
   - Lưu ý: `take_index` là **0-based** (`Take #1` -> `take_index: 0`, `Take #2` -> `take_index: 1`).
   - Chỉ mời người dùng bấm nút xác nhận trên thẻ xác nhận trong khung chat."""


def _tool_label(mapping: dict[str, str], name: str) -> str:
    return mapping.get(name, f"Công cụ {name}")


def _matches_query(item: Mapping[str, Any], query: str) -> bool:
    if not query:
        return True
    haystack = " ".join(
        str(item.get(key) or "")
        for key in ("id", "voice_id", "display_name", "label", "description", "notes")
    ).casefold()
    return query in haystack


def _normalize_saved_voice(entry: Mapping[str, Any]) -> dict[str, Any]:
    vid = str(entry.get("voice_id") or entry.get("id") or "")
    return {
        "id": vid,
        "display_name": str(entry.get("label") or vid),
        "gender": str(entry.get("gender") or ""),
        "pitch": str(entry.get("pitch") or ""),
        "notes": str(entry.get("notes") or ""),
        "description": str(entry.get("notes") or ""),
        "saved": True,
    }


def _summarize_job(jobs_root: Path, job_id: str) -> dict[str, Any] | None:
    try:
        job_dir = resolve_job_dir(jobs_root, job_id, require_manifest=True)
        manifest = JobStore(job_dir).read()
    except (ValueError, FileNotFoundError, ManifestError):
        return None

    takes_summary: list[dict[str, Any]] = []
    for take in manifest.get("takes") or []:
        raw_score = take.get("score")
        score_total = (
            raw_score.get("total")
            if isinstance(raw_score, dict)
            else raw_score
        )
        takes_summary.append(
            {
                "index": take.get("index"),
                "take_id": take.get("take_id"),
                "selected": bool(take.get("selected")),
                "score": score_total,
                "hard_fail": bool(take.get("hard_fail")),
                "asr_status": take.get("asr_status"),
                "duration_s": take.get("duration_s"),
            }
        )

    intro = manifest.get("intro") if isinstance(manifest.get("intro"), dict) else {}
    return {
        "job_id": manifest.get("job_id") or job_id,
        "state": manifest.get("state"),
        "title": manifest.get("title") or "",
        "author": manifest.get("author") or "",
        "voice": manifest.get("voice") or "",
        "style": manifest.get("style") or "",
        "rhythm": manifest.get("rhythm") or "",
        "mix_preset": manifest.get("mix_preset") or "",
        "music": manifest.get("music") or "",
        "selected_take": manifest.get("selected_take"),
        "selected_mode": manifest.get("selected_mode"),
        "takes": takes_summary,
        "intro": {
            "enabled": bool(intro.get("enabled")),
            "text": intro.get("text") or "",
            "style": intro.get("style") or "",
            "audio": intro.get("audio"),
        },
        "errors": list(manifest.get("errors") or []),
    }


def _compact_model_parts(raw_parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gộp các text part thuần liên tiếp nhưng giữ nguyên mọi part có functionCall/thought/thoughtSignature."""
    compacted: list[dict[str, Any]] = []
    for part in raw_parts:
        if not isinstance(part, dict):
            continue
        is_plain_text = (
            set(part.keys()) == {"text"} and isinstance(part.get("text"), str)
        )
        if (
            is_plain_text
            and compacted
            and set(compacted[-1].keys()) == {"text"}
            and isinstance(compacted[-1].get("text"), str)
        ):
            compacted[-1] = {"text": compacted[-1]["text"] + part["text"]}
        else:
            compacted.append(copy.deepcopy(part))
    return compacted


def _tool_call_to_part(tc: ChatToolCall) -> dict[str, Any]:
    if isinstance(tc.raw_part, dict):
        return copy.deepcopy(tc.raw_part)
    part: dict[str, Any] = {
        "functionCall": {
            "name": tc.name,
            "args": dict(tc.arguments),
        }
    }
    if tc.thought_signature:
        part["thoughtSignature"] = tc.thought_signature
    return part


class ChatOrchestrator:
    """Điều phối vòng lặp hội thoại Gemini Chat + tool calling + SSE events."""

    def __init__(
        self,
        *,
        config: Config,
        chat_provider: ChatProvider,
        jobs_root: Path | str,
        mix_book: MixBook | None = None,
        rhythm_book: RhythmBook | None = None,
        music_path: str | Path | None = None,
        music_dir: Path | str | None = None,
        respell_path: Path | str | None = None,
        voice_catalog_fetcher=None,
        chat_store: ChatStore | None = None,
        max_tool_rounds: int | None = None,
    ) -> None:
        self.config = config
        self.chat_provider = chat_provider
        self.jobs_root = Path(jobs_root)
        self.mix_book = mix_book or load_mix_book()
        self.rhythm_book = rhythm_book or load_rhythm_book()
        self.music_path = str(music_path if music_path is not None else config.music_path)
        self.music_dir = Path(music_dir) if music_dir is not None else (REPO_ROOT / "music")
        self.respell_path = (
            Path(respell_path) if respell_path is not None else DEFAULT_RESPELL_PATH
        )
        self.voice_catalog_fetcher = voice_catalog_fetcher
        self.chat_store = chat_store or ChatStore(self.jobs_root)
        resolved_max_rounds = (
            max_tool_rounds
            if max_tool_rounds is not None
            else getattr(config, "chat_max_tool_rounds", MAX_TOOL_ROUNDS)
        )
        if resolved_max_rounds is None:
            resolved_max_rounds = MAX_TOOL_ROUNDS
        if (
            isinstance(resolved_max_rounds, bool)
            or not isinstance(resolved_max_rounds, int)
            or resolved_max_rounds < 1
        ):
            raise ValueError(
                f"max_tool_rounds phải là số nguyên >= 1 (nhận được {resolved_max_rounds!r})"
            )
        self.max_tool_rounds = resolved_max_rounds

    def _price_info(self) -> dict[str, Any]:
        return {"model": self.config.tts_model, "pricing": self.config.tts_pricing()}

    def _tool_get_studio_context(
        self,
        *,
        form_state: dict[str, Any],
        job_id: str | None,
    ) -> dict[str, Any]:
        rhythm_presets = [
            {
                "name": preset.name,
                "label": preset.label,
                "pause_seconds": dict(preset.pause_seconds),
            }
            for preset in self.rhythm_book.presets.values()
        ]
        mix_presets = [
            {
                "name": preset.name,
                "label": preset.label,
                "music_db": preset.music_db,
                "intro_delay_sec": preset.intro_delay_sec,
                "outro_tail_sec": preset.outro_tail_sec,
            }
            for preset in self.mix_book.presets.values()
        ]
        saved_voices = [
            _normalize_saved_voice(v) for v in (self.config.voices.get("voices") or [])
        ]
        tracks = [
            {
                "name": track["name"],
                "path": track["path"],
                "is_default": bool(track.get("is_default")),
            }
            for track in list_music_tracks(self.music_dir, default_music=self.music_path)
        ]
        active_job = _summarize_job(self.jobs_root, job_id) if job_id else None
        return {
            "form_state": dict(form_state),
            "presets": {
                "rhythm": {
                    "selected": self.rhythm_book.selected,
                    "presets": rhythm_presets,
                },
                "mix": {
                    "selected": self.mix_book.selected,
                    "presets": mix_presets,
                },
                "voices": {
                    "selected": self.config.voice_id(),
                    "voices": saved_voices,
                },
                "takes": {
                    "default": self.config.takes_default,
                    "max": self.config.takes_max,
                },
            },
            "music_tracks": tracks,
            "active_job": active_job,
        }

    async def _tool_search_voice_catalog(self, args: Mapping[str, Any]) -> dict[str, Any]:
        gender = str(args.get("gender") or "").strip().casefold() or None
        pitch = str(args.get("pitch") or "").strip().casefold() or None
        query = str(args.get("query") or "").strip().casefold()

        saved_raw = [_normalize_saved_voice(v) for v in (self.config.voices.get("voices") or [])]
        saved_ids = {v["id"] for v in saved_raw if v["id"]}
        saved_matched = [
            v
            for v in filter_candidates(saved_raw, gender=gender, pitch=pitch)
            if _matches_query(v, query)
        ]

        catalog_raw: list[dict[str, Any]] = []
        note = ""
        if self.voice_catalog_fetcher is not None:
            fetched = self.voice_catalog_fetcher(gender=gender, pitch=pitch)
            if inspect.isawaitable(fetched):
                fetched = await fetched
            catalog_raw = list(fetched or [])
        elif self.config.gemini_api_key:
            try:
                catalog_raw = await list_voices(
                    self.config,
                    language_code="vi-VN",
                    gender=gender,
                    pitch=pitch,
                )
            except Exception as exc:  # noqa: BLE001
                note = f"Không tải được catalog từ provider: {exc}"
        else:
            note = "Chưa có GEMINI_API_KEY để tải catalog giọng."

        catalog_filtered = filter_candidates(catalog_raw, gender=gender, pitch=pitch)
        merged: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for item in saved_matched:
            vid = item["id"]
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            merged.append(item)

        for item in catalog_filtered:
            if not _matches_query(item, query):
                continue
            vid = str(item.get("id") or item.get("voice_id") or "")
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            merged.append({**item, "id": vid, "saved": vid in saved_ids})

        capped = merged[:CATALOG_RESULT_LIMIT]
        result: dict[str, Any] = {
            "voices": capped,
            "total_matched": len(merged),
        }
        if note:
            result["note"] = note
        return result

    def _tool_preview_poem_settings(self, args: Mapping[str, Any]) -> dict[str, Any]:
        poem = str(args.get("poem") or "")
        title = str(args.get("title") or "")
        author = str(args.get("author") or "")
        rhythm_name = args.get("rhythm")
        if rhythm_name is not None:
            rhythm_name = str(rhythm_name).strip() or None
        if rhythm_name is not None and rhythm_name not in self.rhythm_book.presets:
            return {
                "ok": False,
                "error": (
                    f"không có Preset nhịp {rhythm_name!r} "
                    f"(hợp lệ: {sorted(self.rhythm_book.presets)})"
                ),
            }
        rhythm_preset = self.rhythm_book.get(rhythm_name)

        raw_takes = args.get("takes")
        takes = 1 if raw_takes is None else int(raw_takes)
        if takes < 1 or takes > self.config.takes_max:
            return {
                "ok": False,
                "error": f"takes phải trong 1..{self.config.takes_max}, nhận {takes}",
            }

        apply_global = (
            True
            if args.get("apply_global_respell") is None
            else bool(args.get("apply_global_respell"))
        )
        speech_text = (
            str(args["speech_text"]) if args.get("speech_text") is not None else None
        )
        raw_respell = args.get("respell")
        try:
            respell_map = validate_respell_entries(raw_respell)
            validate_poem_limits(poem, respell_map=respell_map)
            data = preview_poem(
                poem,
                title=title,
                author=author,
                rhythm=rhythm_preset,
                respell=respell_map,
                apply_global_respell=apply_global,
                global_respell_path=self.respell_path,
                speech_text=speech_text,
                takes=takes,
                price_info=self._price_info() or load_tts_pricing(),
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        return {
            "ok": True,
            "meter": data["meter"],
            "meter_label": data["meter_label"],
            "line_count": len(data["lines"]),
            "syllable_count": sum(data["syllable_counts"]),
            "estimated_duration_s": data["estimated_duration_s"],
            "estimated_cost_usd": data["estimated_cost_usd"],
            "warnings": list(data["warnings"]),
            "speech_text": data["speech_text"],
        }

    def _tool_update_composer_form(
        self,
        args: Mapping[str, Any],
        *,
        ui_actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        errors: list[str] = []
        warnings: list[str] = []

        respell_map: dict[str, str] | None = None
        if args.get("respell") is not None:
            try:
                respell_map = validate_respell_entries(args["respell"])
                patch["respell"] = respell_map
            except ValueError as exc:
                errors.append(f"respell không hợp lệ: {exc}")

        if args.get("poem") is not None:
            poem_text = str(args["poem"])
            if poem_text.strip():
                patch["poem"] = poem_text
                try:
                    validate_poem_limits(poem_text, respell_map=respell_map)
                    validate_angle_tags(poem_text)
                except ValueError as exc:
                    warnings.append(str(exc))
            else:
                errors.append("poem không được rỗng")

        for text_key in ("title", "author", "style", "intro_text", "intro_style"):
            if args.get(text_key) is not None:
                patch[text_key] = str(args[text_key])

        for bool_key in ("intro_enabled", "apply_global_respell", "bypass_cache"):
            if args.get(bool_key) is not None:
                patch[bool_key] = bool(args[bool_key])

        if args.get("voice") is not None and str(args["voice"]).strip():
            try:
                patch["voice"] = validate_voice_id(str(args["voice"]))
                for meta_key in ("voice_label", "voice_gender", "voice_pitch"):
                    if args.get(meta_key) is not None and str(args[meta_key]).strip():
                        patch[meta_key] = str(args[meta_key]).strip()
            except ValueError as exc:
                errors.append(str(exc))

        if args.get("rhythm") is not None and str(args["rhythm"]).strip():
            rhythm_name = str(args["rhythm"]).strip()
            if rhythm_name in self.rhythm_book.presets:
                patch["rhythm"] = rhythm_name
            else:
                errors.append(
                    f"không có Preset nhịp {rhythm_name!r} "
                    f"(hợp lệ: {sorted(self.rhythm_book.presets)})"
                )

        if args.get("mix_preset") is not None and str(args["mix_preset"]).strip():
            mix_name = str(args["mix_preset"]).strip()
            if mix_name in self.mix_book.presets:
                patch["mix_preset"] = mix_name
            else:
                errors.append(
                    f"không có Preset mix {mix_name!r} "
                    f"(hợp lệ: {sorted(self.mix_book.presets)})"
                )

        if args.get("music") is not None:
            try:
                manifest_music, _disk_music = normalize_music_choice(
                    str(args["music"]),
                    music_dir=self.music_dir,
                    default_music=self.music_path,
                )
                patch["music"] = manifest_music
            except (MusicPathError, FileNotFoundError) as exc:
                errors.append(f"nhạc nền không hợp lệ: {exc}")

        if args.get("takes") is not None:
            try:
                takes_val = int(args["takes"])
                if 1 <= takes_val <= self.config.takes_max:
                    patch["takes"] = takes_val
                else:
                    errors.append(
                        f"takes phải trong 1..{self.config.takes_max}, nhận {takes_val}"
                    )
            except (TypeError, ValueError):
                errors.append(f"takes phải là số nguyên, nhận {args['takes']!r}")

        if patch:
            ui_actions.append({"type": "apply_form_patch", "patch": patch})

        return {
            "ok": len(errors) == 0,
            "applied_fields": list(patch.keys()),
            "errors": errors,
            "warnings": warnings,
        }

    def _tool_request_render_confirmation(
        self,
        args: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        summary = str(args.get("summary") or "").strip()
        if not summary:
            return {"ok": False, "error": "summary không được rỗng"}, None

        payload: dict[str, Any] = {}
        if args.get("estimated_cost_usd") is not None:
            try:
                payload["estimated_cost_usd"] = round(float(args["estimated_cost_usd"]), 8)
            except (TypeError, ValueError):
                return {"ok": False, "error": "estimated_cost_usd phải là số"}, None

        confirmation = {
            "id": f"conf-{secrets.token_hex(6)}",
            "kind": "render",
            "summary": summary,
            "payload": payload,
            "status": "pending",
        }
        return {"ok": True, "confirmation": confirmation}, confirmation

    def _tool_request_job_action_confirmation(
        self,
        args: Mapping[str, Any],
        *,
        job_id: str | None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        action = str(args.get("action") or "").strip()
        summary = str(args.get("summary") or "").strip()
        if action not in JOB_ACTION_KINDS:
            return {
                "ok": False,
                "error": f"action phải thuộc {sorted(JOB_ACTION_KINDS)}, nhận {action!r}",
            }, None
        if not summary:
            return {"ok": False, "error": "summary không được rỗng"}, None
        if not job_id:
            return {
                "ok": False,
                "error": "chưa mở Job nào để thực hiện thao tác hậu kỳ",
            }, None

        job_summary = _summarize_job(self.jobs_root, job_id)
        if job_summary is None:
            return {"ok": False, "error": f"không đọc được Job {job_id!r}"}, None

        payload: dict[str, Any] = {"job_id": job_id}
        if action == "select_take":
            if args.get("take_index") is None:
                return {
                    "ok": False,
                    "error": "cần take_index (0-based) khi action='select_take'",
                }, None
            try:
                take_index = int(args["take_index"])
            except (TypeError, ValueError):
                return {"ok": False, "error": "take_index phải là số nguyên"}, None
            valid_indices = {
                int(t["index"])
                for t in job_summary.get("takes") or []
                if t.get("index") is not None
            }
            if take_index not in valid_indices:
                return {
                    "ok": False,
                    "error": f"Job {job_id} không có Take index {take_index} (hợp lệ: {sorted(valid_indices)})",
                }, None
            payload["take_index"] = take_index

        if args.get("mix_preset") is not None and str(args["mix_preset"]).strip():
            mix_name = str(args["mix_preset"]).strip()
            if mix_name not in self.mix_book.presets:
                return {
                    "ok": False,
                    "error": f"không có Preset mix {mix_name!r}",
                }, None
            payload["mix_preset"] = mix_name

        if args.get("music") is not None and str(args["music"]).strip():
            try:
                manifest_music, _ = normalize_music_choice(
                    str(args["music"]),
                    music_dir=self.music_dir,
                    default_music=self.music_path,
                )
                payload["music"] = manifest_music
            except (MusicPathError, FileNotFoundError) as exc:
                return {"ok": False, "error": f"nhạc nền không hợp lệ: {exc}"}, None

        if args.get("intro_text") is not None:
            payload["intro_text"] = str(args["intro_text"])
        if args.get("intro_style") is not None:
            payload["intro_style"] = str(args["intro_style"])

        confirmation = {
            "id": f"conf-{secrets.token_hex(6)}",
            "kind": action,
            "summary": summary,
            "payload": payload,
            "status": "pending",
        }
        return {"ok": True, "confirmation": confirmation}, confirmation

    async def _execute_tool(
        self,
        tc: ChatToolCall,
        *,
        form_state: dict[str, Any],
        job_id: str | None,
        ui_actions: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
        args = tc.arguments or {}
        if tc.name == "get_studio_context":
            return (
                self._tool_get_studio_context(form_state=form_state, job_id=job_id),
                "done",
                None,
            )
        if tc.name == "search_voice_catalog":
            return await self._tool_search_voice_catalog(args), "done", None
        if tc.name == "preview_poem_settings":
            return self._tool_preview_poem_settings(args), "done", None
        if tc.name == "update_composer_form":
            return self._tool_update_composer_form(args, ui_actions=ui_actions), "done", None
        if tc.name == "request_render_confirmation":
            res, conf = self._tool_request_render_confirmation(args)
            return res, "done", conf
        if tc.name == "request_job_action_confirmation":
            res, conf = self._tool_request_job_action_confirmation(args, job_id=job_id)
            return res, "done", conf
        return {"ok": False, "error": f"tool không tồn tại: {tc.name}"}, "error", None

    async def stream_turn(
        self,
        *,
        message: str,
        session_id: str | None = None,
        job_id: str | None = None,
        form_state: dict[str, Any] | None = None,
        user_owner: dict[str, str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Chạy một lượt hội thoại multi-round với Gemini và yield SSE events có cấu trúc."""
        clean_message = (message or "").strip()
        if not clean_message:
            yield {
                "event": "error",
                "data": {"detail": "message không được rỗng", "code": "invalid_request"},
            }
            return

        try:
            if job_id is not None:
                doc = self.chat_store.load_job_chat(job_id)
                resolved_session_id = doc["session_id"]
                resolved_job_id: str | None = job_id
            else:
                doc = self.chat_store.load_or_create_session(
                    session_id, created_by=user_owner
                )
                resolved_session_id = doc["session_id"]
                resolved_job_id = None
        except ValueError as exc:
            yield {
                "event": "error",
                "data": {"detail": str(exc), "code": "invalid_request"},
            }
            return
        except FileNotFoundError as exc:
            yield {
                "event": "error",
                "data": {"detail": str(exc), "code": "not_found"},
            }
            return
        except Exception as exc:  # noqa: BLE001
            yield {
                "event": "error",
                "data": {"detail": str(exc), "code": "internal_error"},
            }
            return

        yield {
            "event": "session",
            "data": {"session_id": resolved_session_id, "job_id": resolved_job_id},
        }

        contents = build_gemini_contents(doc["messages"], clean_message)
        turn_gemini_contents: list[dict[str, Any]] = []
        system_instruction = build_chat_system_prompt()
        snapshot_form = dict(form_state or {})
        pricing = (
            self.config.chat_pricing()
            or getattr(getattr(self.chat_provider, "capabilities", None), "pricing", {})
            or {}
        )

        all_text_parts: list[str] = []
        executed_tool_calls: list[dict[str, Any]] = []
        ui_actions: list[dict[str, Any]] = []
        pending_confirmation: dict[str, Any] | None = None
        total_input_tokens = 0
        total_output_tokens = 0
        total_turn_cost = 0.0

        try:
            max_rounds = self.max_tool_rounds
            exhausted_tool_rounds = False
            for round_idx in range(max_rounds):
                round_text_parts: list[str] = []
                round_tool_calls: list[ChatToolCall] = []
                round_raw_parts: list[dict[str, Any]] = []
                round_usage: dict[str, Any] | None = None
                round_raw_cost: float | None = None

                async for chunk in self.chat_provider.stream_chat(
                    copy.deepcopy(contents),
                    system_instruction=system_instruction,
                    tools=CHAT_FUNCTION_DECLARATIONS,
                ):
                    if chunk.delta_text:
                        round_text_parts.append(chunk.delta_text)
                        all_text_parts.append(chunk.delta_text)
                        yield {"event": "delta", "data": {"text": chunk.delta_text}}
                    if chunk.model_parts:
                        round_raw_parts.extend(chunk.model_parts)
                    if chunk.tool_calls:
                        round_tool_calls.extend(chunk.tool_calls)
                    if chunk.usage:
                        round_usage = chunk.usage
                    if (
                        isinstance(chunk.raw, dict)
                        and chunk.raw.get("cost_usd") is not None
                    ):
                        round_raw_cost = float(chunk.raw["cost_usd"])

                in_tok, out_tok = usage_tokens(round_usage)
                total_input_tokens += in_tok
                total_output_tokens += out_tok
                if round_raw_cost is not None:
                    total_turn_cost += round_raw_cost
                elif round_usage:
                    total_turn_cost += estimate_chat_cost(round_usage, pricing).usd

                round_text = "".join(round_text_parts)
                if round_raw_parts:
                    model_parts = _compact_model_parts(round_raw_parts)
                else:
                    model_parts = []
                    if round_text:
                        model_parts.append({"text": round_text})
                    for tc in round_tool_calls:
                        model_parts.append(_tool_call_to_part(tc))
                if model_parts:
                    model_entry = {"role": "model", "parts": model_parts}
                    contents.append(model_entry)
                    turn_gemini_contents.append(model_entry)

                if not round_tool_calls:
                    break

                response_parts: list[dict[str, Any]] = []
                for tc in round_tool_calls:
                    yield {
                        "event": "tool_status",
                        "data": {
                            "tool": tc.name,
                            "status": "running",
                            "label": _tool_label(_TOOL_RUNNING_LABELS, tc.name),
                        },
                    }
                    try:
                        tool_result, tool_status, maybe_conf = await self._execute_tool(
                            tc,
                            form_state=snapshot_form,
                            job_id=resolved_job_id,
                            ui_actions=ui_actions,
                        )
                    except Exception as exc:  # noqa: BLE001
                        tool_result = {"ok": False, "error": str(exc)}
                        tool_status = "error"
                        maybe_conf = None

                    if maybe_conf is not None:
                        pending_confirmation = maybe_conf

                    executed_tool_calls.append(
                        {
                            "id": tc.id,
                            "name": tc.name,
                            "arguments": dict(tc.arguments),
                            "status": tool_status,
                            "result": tool_result,
                        }
                    )
                    yield {
                        "event": "tool_status",
                        "data": {
                            "tool": tc.name,
                            "status": tool_status,
                            "label": _tool_label(_TOOL_DONE_LABELS, tc.name),
                        },
                    }
                    fn_response: dict[str, Any] = {
                        "name": tc.name,
                        "response": tool_result,
                    }
                    if (
                        isinstance(tc.raw_part, dict)
                        and isinstance(tc.raw_part.get("functionCall"), dict)
                        and tc.raw_part["functionCall"].get("id")
                    ):
                        fn_response["id"] = tc.raw_part["functionCall"]["id"]
                    response_parts.append({"functionResponse": fn_response})

                fn_entry = {"role": "user", "parts": response_parts}
                contents.append(fn_entry)
                turn_gemini_contents.append(fn_entry)

                if round_idx == max_rounds - 1:
                    exhausted_tool_rounds = True

            if exhausted_tool_rounds:
                synth_text_parts: list[str] = []
                synth_raw_parts: list[dict[str, Any]] = []
                synth_usage: dict[str, Any] | None = None
                synth_raw_cost: float | None = None

                async for chunk in self.chat_provider.stream_chat(
                    copy.deepcopy(contents),
                    system_instruction=system_instruction,
                    tools=None,
                ):
                    if chunk.delta_text:
                        synth_text_parts.append(chunk.delta_text)
                        all_text_parts.append(chunk.delta_text)
                        yield {"event": "delta", "data": {"text": chunk.delta_text}}
                    if chunk.model_parts:
                        synth_raw_parts.extend(chunk.model_parts)
                    if chunk.usage:
                        synth_usage = chunk.usage
                    if (
                        isinstance(chunk.raw, dict)
                        and chunk.raw.get("cost_usd") is not None
                    ):
                        synth_raw_cost = float(chunk.raw["cost_usd"])

                in_tok, out_tok = usage_tokens(synth_usage)
                total_input_tokens += in_tok
                total_output_tokens += out_tok
                if synth_raw_cost is not None:
                    total_turn_cost += synth_raw_cost
                elif synth_usage:
                    total_turn_cost += estimate_chat_cost(synth_usage, pricing).usd

                synth_text = "".join(synth_text_parts)
                if synth_text.strip():
                    safe_raw_parts = [
                        p
                        for p in synth_raw_parts
                        if not (isinstance(p, dict) and "functionCall" in p)
                    ]
                    if safe_raw_parts:
                        synth_model_parts = _compact_model_parts(safe_raw_parts)
                        has_visible_text = any(
                            isinstance(p, dict)
                            and isinstance(p.get("text"), str)
                            and not p.get("thought")
                            and p["text"].strip()
                            for p in synth_model_parts
                        )
                        if not has_visible_text:
                            synth_model_parts.append({"text": synth_text})
                    else:
                        synth_model_parts = [{"text": synth_text}]
                    synth_entry = {"role": "model", "parts": synth_model_parts}
                    contents.append(synth_entry)
                    turn_gemini_contents.append(synth_entry)
                else:
                    fallback = (
                        f"Đã đạt giới hạn {max_rounds} vòng công cụ trong một lượt; "
                        "vui lòng gửi thêm yêu cầu cụ thể nếu cần chỉnh tiếp."
                    )
                    delta_fallback = (
                        f"\n\n{fallback}"
                        if "".join(all_text_parts).strip()
                        else fallback
                    )
                    all_text_parts.append(delta_fallback)
                    yield {"event": "delta", "data": {"text": delta_fallback}}
                    fallback_entry = {"role": "model", "parts": [{"text": fallback}]}
                    contents.append(fallback_entry)
                    turn_gemini_contents.append(fallback_entry)

            if ui_actions:
                yield {"event": "ui_actions", "data": {"actions": ui_actions}}
            if pending_confirmation is not None:
                yield {
                    "event": "confirmation",
                    "data": {"confirmation": pending_confirmation},
                }

            full_text = "".join(all_text_parts)
            user_msg_id = f"msg-{secrets.token_hex(6)}"
            assistant_msg_id = f"msg-{secrets.token_hex(6)}"
            usage_summary = {
                "input_tokens": total_input_tokens,
                "output_tokens": total_output_tokens,
            }
            model_name = str(
                getattr(self.chat_provider, "model", "") or self.config.chat_model or ""
            )
            saved_doc = self.chat_store.append_turn(
                session_id=resolved_session_id if resolved_job_id is None else None,
                job_id=resolved_job_id,
                user_message={
                    "id": user_msg_id,
                    "role": "user",
                    "text": clean_message,
                },
                assistant_message={
                    "id": assistant_msg_id,
                    "role": "assistant",
                    "text": full_text,
                    "model": model_name,
                    "cost_usd": round(total_turn_cost, 8),
                    "usage": usage_summary,
                    "tool_calls": executed_tool_calls,
                    "ui_actions": ui_actions,
                    "pending_confirmation": pending_confirmation,
                    "gemini_contents": turn_gemini_contents,
                },
                created_by=user_owner,
            )
            yield {
                "event": "done",
                "data": {
                    "message_id": assistant_msg_id,
                    "text": full_text,
                    "cost_usd": round(total_turn_cost, 8),
                    "total_cost_usd": round(
                        float(saved_doc.get("total_cost_usd") or 0.0), 8
                    ),
                    "usage": usage_summary,
                    "session_id": saved_doc["session_id"],
                    "job_id": saved_doc.get("job_id"),
                },
            }
        except ProviderHTTPError as exc:
            status = int(getattr(exc, "status", 0) or 0)
            yield {
                "event": "error",
                "data": {
                    "detail": str(exc),
                    "code": f"provider_{status}" if status else "provider_error",
                },
            }
        except Exception as exc:  # noqa: BLE001
            yield {
                "event": "error",
                "data": {"detail": str(exc), "code": "internal_error"},
            }

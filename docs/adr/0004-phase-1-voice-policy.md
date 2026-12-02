Status: superseded by ADR-0011

# Phase 1 voice policy: one Northern female voice

Phase 1 dùng **một** giọng Bắc Nữ cố định cho cả **Bài thơ** và **Dẫn thơ**. Việc chọn giọng làm một lần qua `audition.py`: lọc `GET /v1beta/voices?language_code=vi-VN` theo `gender=female`, `pitch=low` (verified 2026-11-29: `persona=Narrator` trả 0 vì catalog `vi-VN` dùng persona khác; filter nữ+trầm trả 5 ứng viên). Nếu không có giọng `vi-VN` đạt, cho phép tạo **một** voice `voice_...` cố định qua Voice design; prebuilt chỉ là backup cuối. Giọng lưu `f0_band` để **Score** chấm đúng. Nhiều giọng/nam/Trung/Nam là phase sau.

Giọng gắn với provider/model: Phase 1 chỉ có Gemini direct (`gemini-3.8-flash-tts`). Docs công khai không nêu tên giọng `vi-VN` cụ thể, nên provider/voice cuối cùng do audition quyết định. OpenRouter đã khảo sát và loại (xem `docs/research/openrouter-audio-api.md`).

## Consequences

- UI Phase 1 chỉ hiện một giọng nữ Bắc; không có dropdown nam/nữ.
- Audition là việc của người dùng (HITL), chạy **trước** M1 bằng `audition.py` vì M1 cần `voice_id` để render. (Cập nhật 2026-11-29.)
- Nếu dùng Voice design, ID `voice_...` cố định ghi vào `voices.yaml`; TTL 1 năm kể từ lần dùng cuối.
- Thêm nhiều giọng sau này chỉ cần mở rộng `voices.yaml` và UI, không đổi pipeline.
- `voices.yaml` gắn provider + model; đổi provider phải chọn lại giọng.

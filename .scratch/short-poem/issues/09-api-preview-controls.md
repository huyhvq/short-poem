# 09: API preview + điều khiển Take/intro

**What to build:** Người dùng xem trước 0đ trước khi render; đổi Take hoặc Preset mix để remix miễn phí; render thêm Take vào Job hiện tại; gợi ý và retry Dẫn thơ.

**Blocked by:** 02 — CLI preview + Preset nhịp; 08 — API render + SSE

**Status:** resolved

- [x] `normalize-preview` trả Văn bản đọc, Pause plan và estimated cost; không gọi provider.
- [x] Select Take + Preset mix → remix từ cache, không gọi TTS; manifest cập nhật selected take và Final.
- [x] Append Take chỉ sinh đúng số Take được yêu cầu, nối vào Job hiện tại, không làm lại phần đã xong.
- [x] Intro suggest trả draft; intro retry chỉ retry intro rồi resume mix.
- [x] Lỗi mix/intro trả state `partial` hoặc `failed` kèm error rõ; Take được giữ.
- [x] API test cho các luồng trên với fake provider.

## Comments

- 2026-11-30 — Implemented `pipeline/controls.py` + `pipeline/api/controls_routes.py`; tests: 15 controls, 16 API control. Preview/remix 0đ; append giữ nguyên Take cũ, cost log dùng index Take thật, `takes_requested` tăng theo, Final cũ bị bỏ nếu Auto-pick đổi Take; select lưu `mix_preset` để retry/remix sau dùng đúng preset; Job `queued/running` trả 409.
- Deviation có chủ đích (ADR-0010): append/select/retry chạy inline trong handler (FFmpeg qua `asyncio.to_thread`); `/api/intro/suggest` stateless không có Job nên cost text trả cho caller, bản job-scoped mới ghi `cost_log.jsonl`.
- Full suite: 240 passed.

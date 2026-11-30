# 06: Dẫn thơ — gợi ý, render, retry

**What to build:** Người dùng xin gợi ý Dẫn thơ, sửa lại rồi render cùng Giọng/Style với Bài thơ; Dẫn thơ ghép với bài bằng 0,9 giây im lặng. Tắt được; nếu Dẫn thơ lỗi thì giữ Take và chỉ retry intro.

**Blocked by:** 01 — Provider core; 03 — Job store

**Status:** resolved

- [x] Suggest trả draft ≤35 từ, 1–3 câu, chỉ dùng title/author/Bài thơ, không bịa tiểu sử và không sáo rỗng.
- [x] Suggest không tự render và không tự gọi TTS.
- [x] Render Dẫn thơ dùng đúng nội dung người dùng đã sửa, cùng Giọng và Style với Bài thơ.
- [x] Ghép Dẫn thơ → 0,9 giây im lặng → Bài thơ.
- [x] Tắt Dẫn thơ: không gọi text/TTS intro và Job không có điều kiện fail intro.
- [x] Dẫn thơ lỗi: Job `failed` nhưng giữ các Take; retry intro rồi resume mix.
- [x] Config chọn text provider/model; transient retry dùng policy chung.

## Comments

### 2026-11-30 — resolved

Đã thêm Dẫn thơ gợi ý/render/retry và nối vào render Job.

- `pipeline/text.py` (mới): `GeminiTextProvider` gọi `POST /v1beta/models/{model}:generateContent` với `x-goog-api-key`, parse `candidates[0].content.parts[*].text`, đọc `usageMetadata` + `responseId`, cost theo `gemini.text.pricing` (nguồn `estimated-from-usage`), dùng chung `post_with_retry` và gắn cost từng Attempt. `TextConfigError` + `build_text_provider` fail-fast cho provider lạ/thiếu key/thiếu model.
- `pipeline/intro.py` (mới): `build_intro_prompt` (≤35 từ, 1–3 câu, chỉ title/author/Bài thơ, cấm tiểu sử/sáo rỗng), `suggest_intro` (chỉ gọi TextProvider, normalize quote/whitespace, từ chối draft vi phạm), `render_intro` (chỉ TTS, đúng text đã sửa + cùng Giọng/Style), `join_intro_and_poem` + `silence_bytes` (đúng 0,9 giây = 43.200 byte PCM 24 kHz mono s16le), `retry_intro` (đọc manifest qua `JobStore`, bắt buộc đã có Take, không render lại Take). CLI `suggest` / `render` / `retry` với `--fake`.
- `pipeline/render.py`: `run_job` nhận `intro_enabled`/`intro_text`/`intro_suggest`/`text_provider` (mặc định tắt, backward-compatible); stage order normalize → intro → takes; ghi `intro.text`, `intro.wav`, cost intro TTS vào `cost.tts`, cost gợi ý vào `cost.text`, Attempt vào `cost_log.jsonl`; intro lỗi → stage `failed`, Job `failed` nhưng Takes vẫn được render/giữ; intro tắt → stage `skipped`, không gọi text/TTS intro.
- `pipeline/provider.py`: registry text (`register_text`/`make_text`/`available_text`). `pipeline/fakes.py`: `FakeTextProvider` (text/cost/fail_on/calls) đăng ký `fake`. `pipeline/types.py`: `TextResult.attempts` để ghi cost từng Attempt như TTS/ASR.
- `pipeline/config.py` + `.env.example`: `TEXT_PROVIDER=gemini`, `TEXT_MODEL=gemini-3.5-flash-lite`, `Config.text_pricing()`.
- Mix chưa làm (ticket 07): retry chỉ đánh dấu intro `done`, không đụng stage mix và không tạo Final.

Tests: `docker run --rm -v "$PWD:/app" -w /app --user "$(id -u):$(id -g)" short-poem:latest pytest` → **147 passed** (31 test mới: `tests/test_text.py`, `tests/test_intro.py`, 5 case intro trong `tests/test_render.py`). Không gọi mạng: `httpx.MockTransport` cho Gemini, fake provider cho orchestration.

### 2026-11-30 — code review follow-up

- Bỏ `intro_suggest`/`text_provider` khỏi `run_job`: gợi ý không còn tự render draft chưa được
  người dùng sửa (đúng “Suggest không tự render”); luồng gợi ý vẫn tách riêng ở
  `pipeline.intro suggest`.
- `pipeline.render` thêm `--intro-text`/`--intro-file` để Job đầu tiên có thể render kèm **Dẫn
  thơ**; không truyền text thì Dẫn thơ vẫn tắt như cũ.
- Draft bị validation từ chối giờ giữ `TextResult` trên `IntroSuggestionError`; CLI vẫn báo
  `cost_usd` của lời gọi đã bill thay vì mất cost.
- Retry **Dẫn thơ** lỗi cộng cost **Attempt** vào `cost.attempt_tts` của manifest (trước chỉ nằm
  trong `cost_log.jsonl`).
- Ghép 0,9 giây vẫn là helper `join_intro_and_poem`; `Final`/mix áp dụng ở ticket 07.
- Toàn bộ suite: **176 passed**.

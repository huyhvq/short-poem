# 04: ASR adapter + transcript

**What to build:** Người dùng biết TTS thực sự đọc chữ gì qua ASR. Transcript và word timestamps gắn vào từng Take; ASR lỗi chỉ làm Take thành Unscored, không làm chết Job.

**Blocked by:** 01 — Provider core; 03 — Job store

**Status:** resolved

- [x] Gọi Gemini transcribe với `vi-VN`, verbatim và word timestamps; request/response được test bằng HTTP mock.
- [x] Transcript, words, cost và provider request id được lưu vào Take trong manifest.
- [x] ASR lỗi → Take `Unscored`; Job vẫn giữ các Take và không fail.
- [x] Config chọn ASR provider/model; thiếu key hoặc capability fail-fast với thông báo rõ.
- [x] Transient retry dùng policy chung; quota ngày fail-fast.

## Comments

**2026-11-29 — audit:** Gần đạt. Request shape/word timestamps, ASR failure → Unscored, config ASR và retry chung đã có. Còn thiếu:
- Transcript/words/cost/request id chưa nằm trong Take entry của manifest; hiện chỉ có `asr/takeN.json` + aggregate cost.
- Provider ASR không hỗ trợ raise `KeyError` thay vì lỗi cấu hình thân thiện.
- Chưa có test 429/quota riêng cho ASR (shared retry mới được cover qua TTS).

**2026-11-30 — fixed:**
- `score_job` ghi vào từng Take: `transcript.text/words/request_id` (kèm cost/attempts như cũ), `asr_status` (`ok` khi có transcript, `unscored` khi ASR lỗi → Take Unscored, `error` cho trường hợp thiếu transcript ngoài lỗi ASR), `asr_cost_usd` (chi phí gắn với Take, kể cả reuse) và `asr_attempt_cost_usd` (chi phí lần chấm hiện tại).
- `jobstore` chuẩn hoá manifest cũ: Take có transcript → `asr_status: ok`; Take đã chấm và `score.unscored` → `unscored`; Take chưa chấm thì không gắn status oan. `asr_cost_usd` suy ra từ `transcript.cost.usd`; `asr_attempt_cost_usd` mặc định 0 cho manifest cũ.
- `build_asr_provider` trả `ASRConfigError` thân thiện: `ASR provider "xyz" chưa hỗ trợ. Hiện có: gemini.`; `main` bắt lỗi và `sys.exit` gọn, không traceback. `--fake-asr` tự đăng ký provider fake.
- Capability check fail-fast trước khi gọi ASR: Pause plan có Nghỉ dòng/Nghỉ khổ mà provider `supports_word_timestamps=False` → `ASRCapabilityError` rõ ràng, không âm thầm bỏ pause repair.
- Test ASR HTTP mock: 429 ngắn retry rồi thành công, 429 quota ngày fail-fast, 429 `retryDelay` dài fail-fast; test manifest Take ASR fields (kể cả words và attempt cost của lần ASR fail có tính phí), config error không traceback và capability fail-fast trước khi tốn tiền ASR.
- 107 test pass. README/spec/ADR đã cập nhật theo field Take mới và quy tắc retry `retryDelay` > 8 giây fail-fast.

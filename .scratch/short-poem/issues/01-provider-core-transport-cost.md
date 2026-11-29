# 01: Provider core — Gemini transport dùng chung, cost theo usage, attempt ledger

**What to build:** Mọi lời gọi Gemini (TTS hôm nay; ASR/text sau này) đi qua một transport chung giữ đúng policy retry/quota, tính cost từ `usage` thật thay vì luôn fallback 25 token/giây, và phát ra record cho từng attempt để Job ghi cost log — kể cả attempt fail. Đây là prefactor cho các provider adapter sau.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] TTS hiện tại vẫn pass toàn bộ test; request shape gửi Gemini không đổi.
- [ ] Cost đọc đúng usage shape live (`total_input_tokens`, `total_output_tokens`) và vẫn fallback 25 token/giây khi thiếu usage.
- [ ] Retry tối đa 2 lần cho 429 ngắn / 5xx / timeout; quota ngày và 400/402/403/404 fail-fast, không retry.
- [ ] Mỗi attempt trả record gồm status, usage/cost, request id và lỗi (nếu có), dùng được cho cost log của Job.
- [ ] Test dùng HTTP mock; không gọi mạng, không cần key thật.

## Comments

**2026-11-29 — audit:** Chưa đạt. Shared transport đã có (`pipeline/retry.py`) và TTS/ASR dùng chung, nhưng:
- TTS cost vẫn rơi vào fallback 25 token/giây: `_usage_tokens` không đọc `total_input_tokens`/`total_output_tokens`; test hiện chỉ cover shape cũ.
- Chưa có attempt ledger: `post_with_retry` không trả record; cost log chỉ ghi take thành công, attempt fail không được ghi.

**2026-11-29 — implemented:**
- `post_with_retry` trả `(response, attempts)`; `AttemptRecord` gắn vào `AudioResult`/`TranscriptResult` và `ProviderHTTPError`.
- Ghi attempt cho success, retry, timeout/connect error, fail-fast và quota; quota giữ raw `retryDelay`.
- Cost đọc `total_input_tokens`/`total_output_tokens`; fallback 25 token/giây cho audio tokens còn thiếu.
- `cost_log.jsonl` ghi từng attempt, append khi rerun; manifest tách `cost_usd` (billed Take) và `attempt_cost_usd` (mọi attempt).
- 82 test pass; có test HTTP mock cho retry/cost log.

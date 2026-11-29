# 04: ASR adapter + transcript

**What to build:** Người dùng biết TTS thực sự đọc chữ gì qua ASR. Transcript và word timestamps gắn vào từng Take; ASR lỗi chỉ làm Take thành Unscored, không làm chết Job.

**Blocked by:** 01 — Provider core; 03 — Job store

**Status:** ready-for-agent

- [ ] Gọi Gemini transcribe với `vi-VN`, verbatim và word timestamps; request/response được test bằng HTTP mock.
- [ ] Transcript, words, cost và provider request id được lưu vào Take trong manifest.
- [ ] ASR lỗi → Take `Unscored`; Job vẫn giữ các Take và không fail.
- [ ] Config chọn ASR provider/model; thiếu key hoặc capability fail-fast với thông báo rõ.
- [ ] Transient retry dùng policy chung; quota ngày fail-fast.

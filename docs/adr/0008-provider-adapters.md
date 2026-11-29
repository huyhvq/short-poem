# Provider adapters for TTS, ASR and text

Không hardcode SDK/khóa Gemini. Mỗi stage đi qua một adapter nhỏ: `TTSProvider`, `ASRProvider`, `TextProvider`. Adapter công bố capability (tag, caps emphasis, style, voice library, output format, sample rate, pricing) và trả về cùng một kiểu kết quả (audio/transcript/cost/request id). Registry chọn implementation từ config (`TTS_PROVIDER`, `ASR_PROVIDER`, `TEXT_PROVIDER`), không từ import. Phase 1 chỉ có một implementation là Gemini direct; OpenRouter đã khảo sát và loại (ADR-0009), interface vẫn giữ để thêm provider mới không đổi pipeline.

## Consequences

- Cache key và `voices.yaml` phải gắn provider + model.
- Normalize kiểm tra capability trước khi dùng `<short pause>` / caps emphasis; provider không hỗ trợ cần profile khác.
- Cost meter đọc cost từ provider khi có, hoặc ước lượng theo pricing của model.
- Test phải chạy cùng một fixture qua ít nhất hai adapter.

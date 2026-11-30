# Gemini direct là nguồn provider duy nhất cho Phase 1

Phase 1 dùng **Gemini API direct** (`GEMINI_API_KEY`) cho cả TTS, ASR và text; không có OpenRouter. TTS gọi **Interactions API** `POST /v1beta/interactions` (`speech_metadata.style` trong `annotations`, `speech_config[].voice`, unary WAV 24 kHz mono 16-bit). ASR dùng `gemini-3.5-transcribe` (`language_codes=["vi-VN"]`, `timestamp_granularities=["word"]`). Text dùng `gemini-3.5-flash-lite`. Một key duy nhất, không cần region riêng.

Interface adapter (`TTSProvider`/`ASRProvider`/`TextProvider`, ADR-0008) vẫn giữ để thêm provider mới mà không đổi pipeline; Phase 1 chỉ có một implementation.

## Alternatives considered

- **OpenRouter làm default**: đã khảo sát (`docs/research/openrouter-audio-api.md`). Lý do loại: Gemini qua OpenRouter không có voice `vi-VN`, catalog 30 prebuilt không gắn nhãn giới tính/vùng miền; tag/`instructions` chỉ verified gián tiếp; cost phải lookup `/generation` bất đồng bộ. Gemini direct cho catalog `vi-VN` có filter, param rõ ràng, cost từ `usageMetadata`.
- **Cả hai adapter ngay từ M1**: gấp đôi việc, kéo thêm key thứ hai; hoãn đến khi có nhu cầu thật.
- **Hardcode Gemini, bỏ adapter**: mất seam test và khả năng đổi provider sau này.

## Consequences

- `.env` chỉ cần `GEMINI_API_KEY`; không có `OPENROUTER_API_KEY`.
- Cost meter tính từ `usageMetadata` × bảng giá trong `presets/providers.yaml`, `source: "estimated-from-usage"`; provider không trả USD.
- Retry đọc `retryDelay` trong body 429, clamp 1–8 giây và tối đa 2 lần; quota ngày hoặc `retryDelay` > 8 giây thì fail-fast.
- Rủi ro: giọng nữ Bắc `vi-VN` chưa được docs công khai xác nhận; audition trước M1 là cổng quyết định, Voice design là fallback.
- Kiểm chứng: xem "Definition of done — Gemini direct" trong `docs/spec.md`.

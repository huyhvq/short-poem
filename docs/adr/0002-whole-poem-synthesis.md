# Whole-poem synthesis with tag-driven pauses

Mỗi **Take** được sinh trong một lời gọi TTS cho toàn bộ bài thơ, dùng `<short pause>` và `<long pause>` để yêu cầu ngắt, thay vì synth từng dòng rồi ghép. Cách này yêu cầu TTS provider hỗ trợ angle-bracket pause tags; nếu provider không hỗ trợ, fallback là synth từng dòng/cặp và ghép silence bằng ffmpeg, không giả vờ tag hoạt động. Cách này giữ prosody xuyên dòng và tránh drift giữa các lời gọi, nhưng pause do model quyết định không tất định; vì vậy **Pause plan** là hợp đồng để chấm, không phải bảo đảm. Nếu đo thấy dưới 80% boundary đạt ngưỡng (0,22 giây cho Nghỉ dòng/Nghỉ khổ, 0,15 giây cho Ngắt), thêm repair pass dùng word timestamps của ASR; synth từng dòng chỉ là phương án cuối.

Phase 1 dùng Gemini direct — provider có tag — nên fallback synth từng dòng **không được hiện thực**; capability thiếu thì fail-fast. Chỉ mở lại fallback khi thêm provider không hỗ trợ tag.

## Consequences

- Score phải so với **Pause plan**, không so với số dòng.
- Một take có thể bị loại vì pause; người dùng vẫn nghe được và có thể render thêm.
- Không đặt style khác nhau cho từng dòng trong v1.
- Provider capability `supports_angle_tags` quyết định topology; Phase 1 ưu tiên provider hỗ trợ tag.

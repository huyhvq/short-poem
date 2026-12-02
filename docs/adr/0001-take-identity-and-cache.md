Status: accepted

# Quality-gated content-addressed cache by slot index

Cache TTS lưu theo nội dung thay vì gắn `run_nonce` ngẫu nhiên mỗi lần chạy: khóa cache của **Take** là hash của `(provider, model, voice, style, speech_text, options, slot_index)`, còn **Dẫn thơ** và mẫu audition dùng khóa `(provider, model, voice, style, normalized_text, options)`. Nhờ vậy, khi tinh chỉnh **Bài thơ** hoặc **Preset mix** mà giữ nguyên **Dẫn thơ**, lời dẫn được tái sử dụng 0đ; khi render lại cùng **Bài thơ** và cấu hình với `bypass_cache=False`, các slot đã có trong cache cũng được tái sử dụng ngay.

Với **Take** của **Bài thơ**, việc ghi vào `TTSCache` chỉ diễn ra **sau khi chấm Score** và chỉ nhận các **Take** đạt chuẩn (`not hard_fail` và `not unscored`), lưu kèm PCM đã qua `pause repair` cùng transcript/word timestamps của ASR. Các **Take** bị **Hard-fail** vẫn được lưu tại `jobs/<id>/takeN.wav` để người dùng nghe lỗi theo ADR-0005 nhưng không đưa vào cache dùng chung. Khi muốn sinh biến thể mới hoàn toàn, người dùng dùng thao tác render thêm **Take** (tăng `slot_index`) hoặc bật `bypass_cache=True`.

## Consequences

- Cache hit của **Take** tái sử dụng cả PCM sạch lẫn kết quả ASR (0đ TTS và 0đ ASR), không phải chạy lại `pause repair`.
- `TTSCache` không bị làm bẩn bởi các bản đọc nuốt chữ hoặc thiếu nhịp (**Hard-fail**).
- Đổi **Provider**, model, **Giọng**, **Style** hoặc **Văn bản đọc** tự động sang namespace khóa mới.

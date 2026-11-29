# Take identity and cache key

Mỗi **Take** là một lần sinh audio bất biến, được định danh bằng hash của provider, model, giọng, style, văn bản đọc, provider options, chỉ số take và một run nonce. Cache chỉ dựa trên text+voice+style sẽ gộp N take thành một bản; run nonce cho phép "render lại" tạo candidate mới, trong khi đổi take hoặc mix vẫn đọc lại PCM đã cache mà không gọi lại provider.

## Consequences

- Render lại cùng một bài thơ không trả về audio cũ; muốn tái sử dụng phải chỉ định run cũ.
- Cache tăng theo số take; MVP không evict, có thể thêm lệnh dọn sau.
- ASR transcript và score được lưu theo take_id để không phải chấm lại.
- Đổi provider/model tạo namespace cache mới; không tái sử dụng audio của provider khác.

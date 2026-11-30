# API controls: stateless preview, inline actions, explicit intro flag

`pipeline.api` chạy render trong worker nền, nhưng các thao tác điều khiển trên **Job** đã có (**render thêm Take**, chọn **Take** + remix, retry **Dẫn thơ**) chạy inline trong HTTP handler và trả manifest cập nhật. Preview và gợi ý **Dẫn thơ** có thêm bản stateless (`POST /api/preview`, `POST /api/intro/suggest`) cho form trước khi **Job** tồn tại; các endpoint job-scoped trong spec vẫn giữ nguyên. `RenderRequest.intro` mặc định `false` ở API: bật **Dẫn thơ** mà chưa có text sẽ fail stage intro, nên UI giữ checkbox mặc định bật theo spec và gửi `intro=true` sau khi người dùng gợi ý/sửa.

## Consequences

- SSE chỉ theo dõi render nền; thao tác điều khiển trả kết quả đồng bộ, Job đang `queued/running` bị từ chối với 409.
- Lệnh điều khiển không tự tiêu thêm: append sinh đúng số **Take** được yêu cầu, remix/retry Dẫn thơ chỉ đọc cache/WAV.
- Gợi ý Dẫn thơ stateless không có **Job** nên cost trả về cho caller, không vào `cost_log.jsonl`; bản job-scoped ghi `cost.text` + cost log.
- FFmpeg trong handler được đẩy sang `asyncio.to_thread` để không chặn SSE; nếu sau này chuyển các thao tác này vào queue, shape request/response không đổi.

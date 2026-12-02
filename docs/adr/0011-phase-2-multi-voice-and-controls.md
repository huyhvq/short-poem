Status: accepted (supersedes ADR-0004)

# Phase 2: đa Giọng đọc, Respell 2 tầng và tách Remix khỏi chọn Take

Phase 2 mở rộng console từ một giọng nữ Bắc cố định (`ADR-0004`) sang đa **Giọng** (`vi-VN` nam/nữ, Bắc–Trung–Nam) có `f0_band` gắn riêng từng giọng trong `presets/voices.yaml`, cho phép nghe thử mẫu 0đ và audition/lưu giọng mới ngay trên UI kèm hot-reload cấu hình (và truyền đúng `voice_entry` của **Job** sang **Score**).

Đồng thời, đầu vào chuẩn hoá tách rõ hai lớp **Respell** (tầng dùng chung lưu ở server và tầng theo **Job** ghi đè khi cần, thay thế 1 lượt trước bước **Nhấn**) và hỗ trợ sửa tay **Văn bản đọc** như một bản ghi đè tường minh cho TTS/CER mà vẫn giữ `normalize()` làm baseline `syllable_counts`. Cuối cùng, **Remix** (đổi **Preset mix** hoặc nhạc nền trong `music/`) tách khỏi hành động chọn **Take** (`override`) để giữ nguyên **Auto-pick** khi chỉ tinh chỉnh âm thanh.

## Consequences

- `presets/voices.yaml` là danh mục giọng đã hiệu chuẩn `f0_band`; chọn giọng mới từ `/v1beta/voices` đi qua bước audition 1 câu để ước lượng `[max(60, f0 - 30), f0 + 45]` trước khi lưu và hot-reload.
- `presets/respell.yaml` (Global) áp dụng chung cho cả Web UI và CLI; tầng theo **Job** ghi đè cùng từ khoá (kể cả `Từ = Từ` để bỏ qua quy tắc Global cho riêng một bài).
- Sửa tay **Văn bản đọc** chỉ ghi đè `speech_text.txt`, không tự đổi `Preset nhịp`; nếu lệch số **Tiếng** so với baseline thì UI cảnh báo và **Score** fallback sang đếm khoảng lặng.
- Mọi thao tác **Remix** hoặc **Retry Dẫn thơ** giữ nguyên `manifest["music"]` của **Job** thay vì reset về nhạc mặc định `.env`, và không ép `selected_mode = "override"`.

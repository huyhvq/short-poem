Status: accepted (supersedes ADR-0007)

# Selective emphasis instead of automatic line-final caps

Bỏ cơ chế mặc định tự động viết HOA **Tiếng** cuối của mọi **Dòng** (`ADR-0007`). Trên Gemini 3.8 TTS với tiếng Việt có 6 thanh điệu, việc ép IN HOA hàng loạt ở cuối mọi **Dòng** hoặc ở âm tiết đóng mang thanh nặng/sắc đầu bài (ví dụ `MỌC` bị đọc biến dạng thành `Một` kèm khoảng khựng gắt) làm giọng đọc bị gằn, sến và méo phụ âm.

Mặc định `normalize()` không tự viết HOA bất kỳ **Tiếng** nào (`emphasis=None` tương đương không **Nhấn**). **Nhấn** chỉ được áp dụng có chọn lọc khi có chỉ định tường minh từ người dùng hoặc từ bước gợi ý nhịp AI (giới hạn tối đa 1 **Tiếng**/**Dòng** trên luồng tự động và tránh **Tiếng** mở đầu bài thơ; chữ IN HOA do người dùng chủ động gõ trong bản sửa tay **Văn bản đọc** được giữ nguyên kèm cảnh báo nếu quá dày).

## Consequences

- Bản đọc mặc định với preset `tu_nhien` mượt và giữ nguyên thanh điệu tự nhiên của **Giọng** mà không cần người dùng tắt tay từng dòng.
- Dữ liệu `emphasis` trong manifest/API chỉ cần liệt kê các **Dòng** thực sự có **Nhấn** thay vì phải truyền mảng rỗng cho mọi dòng để đè mặc định cũ.

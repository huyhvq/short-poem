Status: accepted

# Preserve author punctuation; yield pause tags to strong punctuation

Không tự ép mỗi **Dòng** kết thúc bằng `.`/`?`/`!`; giữ nguyên dấu câu của tác giả và chỉ thêm dấu kết bài ở **Dòng** cuối nếu chưa có. Tuy nhiên, vì Gemini TTS đã tự tạo khoảng dừng tự nhiên tại dấu câu, bộ chuẩn hóa áp dụng nguyên tắc **dấu câu gốc thắng pause tag** để tránh khựng kép: không chèn `<short pause>` ngay sau dấu nội dòng (`,`, `;`, `:`, `—`) hoặc sau dấu kết dòng (`.`, `…`, `?`, `!`, `;`, `:`); ở cuối **Khổ**, nếu đã có dấu kết câu mạnh (`.`, `…`, `?`, `!`) thì chỉ đệm `<short pause>` nhẹ (hoặc nhường cho `<breath>` đầu **Khổ** sau) thay vì nối cứng `. <long pause> <breath>`.

Mọi chữ số, ngày tháng, khoảng năm và chữ viết tắt trong cả **Bài thơ** lẫn **Dẫn thơ** đều được bung thành chữ tiếng Việt chuẩn trước khi đếm **Tiếng** và gửi sang TTS.

## Consequences

- Tránh hiện tượng nghỉ dồn `1.5–2.0` giây ở ranh giới **Dòng**/**Khổ** có sẵn dấu chấm hoặc chấm phẩy, đồng thời vẫn giữ đủ sự kiện `nghi_dong`/`nghi_kho` trong **Pause plan** để chấm **Score**.
- Đếm **Tiếng**, nhận diện **Thể thơ** và căn chỉnh từ của ASR khớp chính xác với số âm tiết thực đọc sau khi bung số và **Respell**.

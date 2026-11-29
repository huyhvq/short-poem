# Preserve line punctuation; use pause tags for breaks

Không ép mỗi **Dòng** kết thúc bằng `.`/`?`/`!`. Giữ dấu người dùng; chèn `<short pause>` ở cuối **Dòng** và `<long pause>` ở cuối **Khổ**; chỉ thêm dấu kết bài ở **Dòng** cuối nếu người dùng chưa viết. Số/ngày được `spell_numbers()` viết ra chữ trước khi gửi TTS (Gemini không có param `text_normalization`). Lý do: dấu chấm ở mọi dòng biến mỗi dòng thành câu độc lập, làm mất vắt dòng; tag đã đủ để tạo khoảng nghỉ.

## Consequences

- Model có thể không pause đúng nếu tag bị bỏ qua; **Pause plan** và score sẽ bắt.
- Câu hỏi/cảm thán giữ `?`/`!` gốc.
- Không dựa vào newline để tạo pause.

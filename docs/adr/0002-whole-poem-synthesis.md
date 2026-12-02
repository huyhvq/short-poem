Status: accepted

# Whole-poem synthesis for short poems; stanza-aligned segments for longer poems

Với **Bài thơ** ngắn (`<= 10` **Dòng** và `<= 80` **Tiếng**), mỗi **Take** được sinh trong **một lời gọi TTS duy nhất** dùng `<short pause>` và `<long pause>` để giữ ngữ điệu tự nhiên xuyên dòng. Khi **Bài thơ** vượt ngưỡng này (tối đa `32` **Dòng** / `280` **Tiếng**), pipeline tự động chia thành các **Phân khúc** (~`40–75` **Tiếng**/phân khúc) bám theo ranh giới **Khổ** (nếu một **Khổ** đơn lẻ quá dài thì tách tại dấu kết câu hoặc theo cặp dòng chẵn để không cắt đứt cặp lục bát), giữ nguyên **Giọng** và **Style** qua mọi **Phân khúc**.

Các **Phân khúc** được cắt bỏ khoảng lặng thừa đầu/cuối, cân bằng mức âm lượng tuyến tính, làm mượt bằng cosine micro-fade và đệm room-tone đúng độ dài **Nghỉ khổ** để tạo thành một `takeN.wav` thống nhất trước khi chạy **1 lượt** ASR, **Score** và `pause repair` trên toàn **Take**. Trong một batch nhiều **Take**, nếu một **Take** gặp lỗi HTTP sau khi hết retry, các **Take** thành công khác vẫn được giữ lại (**Job** ở trạng thái `partial`) thay vì hủy cả batch.

## Consequences

- Thơ ngắn 4–10 **Dòng** giữ nguyên ưu thế liền hơi của một lượt sinh; thơ nhiều **Khổ** tránh được hiện tượng trôi tốc độ/cao độ cuối bài của model autoregressive.
- **Score** và **Pause plan** vẫn đánh giá trên đơn vị **Take** hoàn chỉnh, không nhân bội số lời gọi ASR theo số **Phân khúc**.

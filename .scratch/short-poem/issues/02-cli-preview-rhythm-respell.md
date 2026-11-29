# 02: CLI xem trước Văn bản đọc — Preset nhịp, Respell, Nhấn

**What to build:** Người dùng xem trước chính xác Văn bản đọc, Pause plan, Thể thơ, số Tiếng, thời lượng và cost ước tính trước khi render — không tốn tiền. Preset nhịp định nghĩa Ngắt/Nghỉ dòng/Nghỉ khổ; Respell chỉ đổi Văn bản đọc; Nhấn có thể override bằng span mà không đổi Văn bản gốc.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Lệnh preview chạy 0đ, không gọi TTS/ASR/text.
- [ ] Preset nhịp định nghĩa Ngắt, Nghỉ dòng, Nghỉ khổ cho lục bát, thất ngôn và tự do; đổi preset làm đổi Văn bản đọc và Pause plan.
- [ ] Respell chỉ áp lên Văn bản đọc; Văn bản gốc giữ nguyên.
- [ ] Nhấn mặc định là Tiếng cuối Dòng; span override thay thế đúng vị trí.
- [ ] Số/ngày không viết được thành chữ hiện warning trong preview.
- [ ] Provider thiếu angle tags hoặc caps emphasis fail-fast trước khi render.
- [ ] Golden test cho lục bát, thất ngôn, tự do, dấu câu, Khổ, Nhấn và Respell.

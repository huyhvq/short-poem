# 03: Job store + manifest v2 + Render gần đây

**What to build:** Mỗi lần render là một Job mở lại được. Manifest là source of truth, chứa state, stage, Take, cost, cost log, lỗi, Take đã chọn, intro và Final; CLI liệt kê Render gần đây.

**Blocked by:** 01 — Provider core

**Status:** ready-for-agent

- [ ] Manifest v2 có job id, state, stages, takes, cost breakdown, cost log, errors, selected take, intro và final (có thể null).
- [ ] Cập nhật manifest atomic; worker ghi đồng thời không làm hỏng file.
- [ ] Render hiện tại ghi manifest v2 và vẫn tái sử dụng cache PCM.
- [ ] Lệnh recent đọc manifest, sắp xếp mới nhất và hiện state, cost, title.
- [ ] Manifest cũ hoặc thiếu field được đọc an toàn, hoặc báo lỗi rõ ràng.

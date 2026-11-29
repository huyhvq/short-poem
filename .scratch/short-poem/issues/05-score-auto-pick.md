# 05: Score + Auto-pick

**What to build:** Mỗi Take có Score breakdown, Hard-fail và lý do trừ điểm; Auto-pick chọn Take tốt nhất trong các Take không Hard-fail; ngưỡng nằm trong preset, không hardcode.

**Blocked by:** 03 — Job store; 04 — ASR adapter

**Status:** ready-for-agent

- [ ] Score gồm CER, pause, tempo, pitch, clean, integrity; có tổng 0–1 và breakdown.
- [ ] CER so với Văn bản đọc đã bỏ dấu và punctuation; không dùng Bài thơ làm bias/keyterms.
- [ ] Hard-fail đúng: CER > 0,08; clip > 0,5%; thiếu ≥2 pause theo Pause plan.
- [ ] Tempo trong khoảng 0,38–0,52 giây/Tiếng; F0 theo `f0_band` của Giọng; clean kiểm LUFS, peak, noise floor, clip ratio; integrity kiểm RMS cuối và click đầu.
- [ ] Auto-pick là Take Score cao nhất không Hard-fail; nếu không có Take hợp lệ thì giữ best-effort kèm lý do.
- [ ] Take `Unscored` không tham gia Auto-pick nhưng vẫn hiện trong manifest.
- [ ] Pause repair dùng word timestamps khi <80% boundary đạt 0,22 giây; không gọi lại TTS.
- [ ] Ngưỡng đọc từ preset; test đủ take nuốt chữ, quá nhanh, thiếu pause và take sạch.

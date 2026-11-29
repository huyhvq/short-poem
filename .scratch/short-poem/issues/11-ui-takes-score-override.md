# 11: Console UI — Take grid, waveform, Score, override, recent

**What to build:** Người dùng so sánh các Take bằng tai và mắt, chọn Take theo ý mình, đổi Preset mix để remix, render thêm Take và mở lại Job cũ.

**Blocked by:** 10 — Console UI lõi

**Status:** ready-for-agent

- [ ] Grid Take có waveform dựng bằng Web Audio `decodeAudioData` + canvas; không thêm chart library.
- [ ] Mỗi Take hiện Score breakdown và lý do trừ điểm; Take Hard-fail có nhãn.
- [ ] Auto-pick được làm nổi bật; click override 1 lần và selection lưu vào manifest.
- [ ] Đổi Preset mix và remix không gọi TTS.
- [ ] Nút render thêm Take nối vào Job hiện tại.
- [ ] Recent list mở lại Job cũ, hiện state và cost.

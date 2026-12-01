# 11: Console UI — Take grid, waveform, Score, override, recent

**What to build:** Người dùng so sánh các Take bằng tai và mắt, chọn Take theo ý mình, đổi Preset mix để remix, render thêm Take và mở lại Job cũ.

**Blocked by:** 10 — Console UI lõi

**Status:** resolved

- [x] Grid Take có waveform dựng bằng Web Audio `decodeAudioData` + canvas; không thêm chart library.
- [x] Mỗi Take hiện Score breakdown và lý do trừ điểm; Take Hard-fail có nhãn.
- [x] Auto-pick được làm nổi bật; click override 1 lần và selection lưu vào manifest.
- [x] Đổi Preset mix và remix không gọi TTS.
- [x] Nút render thêm Take nối vào Job hiện tại.
- [x] Recent list mở lại Job cũ, hiện state và cost.

## Comments

- 2026-12-01 — Implemented `pipeline/api/static/{waveform.js,takes.js,recent.js}` and wired into `app.js` (hydrating form + `poem.txt` when reopening a Job, passing toolbar `mix_preset` on override/remix without TTS, and enforcing `takes_max`). Zero chart libraries; Web Audio `decodeAudioData` + `<canvas>`.

# 07: Preset mix + Final export

**What to build:** Một lệnh mix biến Take đã chọn (kèm Dẫn thơ nếu có) thành Final đúng Preset mix, có hoặc không nhạc nền; xuất WAV/MP3 và báo lỗi rõ nếu thiếu file nhạc.

**Blocked by:** 03 — Job store; 06 — Dẫn thơ

**Status:** ready-for-agent

- [ ] Có 4 Preset mix: `san_khau`, `tho_am`, `thien_tram`, `san_khau_kho`; tham số nằm trong preset, không hardcode.
- [ ] Graph đúng thứ tự: highpass → loudnorm tạm → music volume/fade → sidechaincompress (music là main, voice là sidechain) → amix normalize=0 → reverb → master loudnorm → limiter → fade out.
- [ ] Final đạt −14 LUFS / −1 dBTP trong tolerance; preset có offset nhỏ nhưng không phá target.
- [ ] Xuất WAV 48 kHz stereo + MP3 320 kbps; giữ bản khô `san_khau_kho`.
- [ ] Preset cần nhạc mà file thiếu → fail với đường dẫn mong đợi; preset khô không cần file nhạc.
- [ ] Remix từ cache không gọi TTS; mix lỗi giữ Take và cho remix lại.
- [ ] Test ffmpeg trên tone ngắn: duration, loudness, ducking, fade.

# 12: Calibration M5 — 3 fixture + chốt ngưỡng

**What to build:** Có đủ 3 bài thật (lục bát, thất ngôn, tự do) và dùng chúng để chốt ngưỡng Score bằng dữ liệu render/ASR thật, thay vì số hardcode.

**Blocked by:** 05 — Score + Auto-pick

**Status:** ready-for-agent

- [ ] Đủ 3 fixture: lục bát, thất ngôn, tự do; mỗi bài 4–8 Dòng, text biết trước.
- [ ] Mỗi fixture được render + ASR + score thật với Gemini.
- [ ] CER, tempo, F0, pause và clean được hiệu chuẩn trên `gemini-3.5-transcribe`; ghi vào preset.
- [ ] Có bằng chứng take sạch vs take nuốt chữ/quá nhanh/thiếu pause.
- [ ] Không còn ngưỡng Score hardcode trong code.
- [ ] README/docs ghi cách chạy calibration và trạng thái milestone.

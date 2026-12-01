# 12: Calibration M5 — 3 fixture + chốt ngưỡng

**What to build:** Có đủ 3 bài thật (lục bát, thất ngôn, tự do) và dùng chúng để chốt ngưỡng Score bằng dữ liệu render/ASR thật, thay vì số hardcode.

**Blocked by:** 05 — Score + Auto-pick

**Status:** resolved

- [x] Đủ 3 fixture: lục bát, thất ngôn, tự do; mỗi bài 4–8 Dòng, text biết trước.
- [x] Mỗi fixture được render + ASR + score thật với Gemini.
- [x] CER, tempo, F0, pause và clean được hiệu chuẩn trên `gemini-3.5-transcribe`; ghi vào preset.
- [x] Có bằng chứng take sạch vs take nuốt chữ/quá nhanh/thiếu pause.
- [x] Không còn ngưỡng Score hardcode trong code.
- [x] README/docs ghi cách chạy calibration và trạng thái milestone.

## Comments

- 2026-12-01 — Implemented `pipeline/calibrate.py`, removed remaining hardcoded Score thresholds from `pipeline/score.py` into `presets/score.yaml`, and calibrated on 6 new live Gemini takes across all 3 fixtures (`luc_bat`, `that_ngon`, `tu_do`) plus 4 prior takes (`job-32e27b18`, `job-3fe3676b`) using `gemini-3.5-transcribe` (`TTS_MODEL=gemini-3.8-flash-lite-tts` from `.env`). Documented measurements and clean vs degraded evidence in `docs/calibration.md` and `README.md`; added `COPY fixtures ./fixtures` to `Dockerfile`.

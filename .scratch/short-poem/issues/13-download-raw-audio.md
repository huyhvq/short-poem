# 13: Tải & thay audio gốc (Take / Dẫn thơ) để sửa tay

**What to build:** Người dùng tải `takeN.wav` / `intro.wav` hiện tại ra ngoài, sửa bằng editor ngoài, rồi upload đè lại để remix — không gọi TTS.

**Blocked by:** — (dựa trên #09 controls + #11 UI Take)

**Status:** resolved

- [x] API tải audio: dùng route `GET /api/jobs/{id}/files/{filename}` sẵn có; UI đặt `download="job-<id>-takeN.wav"` / `job-<id>-intro.wav`, không thêm `Content-Disposition`.
- [x] Upload multipart `POST /api/jobs/{id}/takes/{index}/audio` và `POST /api/jobs/{id}/intro/audio`; chạy inline (ADR-0010); Job `queued/running` trả 409; trả enriched Job payload.
- [x] Upload nhận WAV/MP3, decode + convert về PCM canonical 24 kHz mono 16-bit bằng ffmpeg; cap 120 giây / 20 MB; từ chối file hỏng/rỗng; ghi atomic.
- [x] Lần sửa đầu backup `takeN.wav` → `takeN.pre_edit.wav` (intro → `intro.pre_edit.wav`), rồi ghi đè file canonical.
- [x] Manifest v2 additive: `takes[].manual_edit = {at, original_file, duration_s}`, `takes[].score_status = "stale"`, `intro.manual_edit`, `duration_s`; giữ `schema_version: 2`.
- [x] Upload tự remix khi Take đang chọn hoặc Dẫn thơ bị sửa; mix lỗi giữ Takes và ghi stage mix.
- [x] Score: re-score Take đã sửa đọc chính audio đã sửa, bỏ qua `asr/takeN.json`, tắt pause-repair, không `cache.put`; `score_status` sạch sau khi chấm lại thành công nhưng giữ `manual_edit`.
- [x] "Render thêm Take" không ghi lại file Take cũ; "Retry Dẫn thơ" ghi đè intro đã sửa cần xác nhận ở UI.
- [x] UI Take: "Tải audio gốc" + "Thay audio" trong footer, badge "Đã sửa tay", ghi chú "Score cũ — audio đã sửa tay", cache-bust `?v=updated_at`.
- [x] UI Dẫn thơ: hàng audio gọn trong `.intro-box` (player + tải + thay), hiện khi `urls.intro` có.
- [x] Sửa dòng sai trong `CLAUDE.md` về cache Take cho khớp ADR-0001.
- [x] Test backend/API (fake provider, `requires_ffmpeg`) + test UI (`ui_takes`, `ui_core`).

## Comments

- 2026-12-02 — Design chốt qua phiên grilling. Đính chính: cache Take chỉ ghi sau Score bằng PCM đã pause-repair (ADR-0001); `takeN.wav` là artifact duy nhất sau Score. Ngoài phạm vi: bản provider trước repair, revert UI, ZIP, CLI, editor trong browser.
- 2026-12-02 — Đã implement: `pipeline/manual_audio.py` (decode/cap/backup/atomic), controls `replace_take_audio` / `replace_intro_audio`, route multipart, `score_job` bỏ qua transcript + pause-repair + cache cho Take có `manual_edit`, UI tải/thay audio + badge/ghi chú + cache-bust và xác nhận retry Dẫn thơ. Test: `tests/test_manual_audio.py`, `tests/test_manual_audio_api.py`, `tests/test_score_job.py`, `tests/ui_core.test.mjs`, `tests/ui_takes.test.mjs`, `tests/test_ui_serving.py`.

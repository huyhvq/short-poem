# 10: Console UI lõi — form, preview, tiến trình, Final player

**What to build:** Giao diện 3 cột để nhập Bài thơ, xem trước miễn phí, render có tiến trình, nghe và tải Final, xem cost và lỗi — không reload trang.

**Blocked by:** 09 — API preview + điều khiển

**Status:** resolved

- [x] Form đủ poem, title, author, Giọng, Style, Preset nhịp, Preset mix, số Take và Dẫn thơ (checkbox + textarea + nút gợi ý).
- [x] Preview hiện Văn bản đọc, Pause plan và cost ước tính trước khi render.
- [x] Render không reload; SSE cập nhật stage, done, total, cost.
- [x] Player Final và tải WAV/MP3; hiện cost thực tế sau render.
- [x] Log lỗi hiện rõ lỗi provider, quota và lý do Score.
- [x] Layout 3 cột, chạy localhost, không cần build step.

## Comments

- 2026-12-01 — Implemented 3-column vanilla HTML/CSS/ES-module Console UI in `pipeline/api/static/{index.html,styles.css,api.js,core.js,app.js}` served from `GET /` and `/static/*` in `pipeline/api/app.py` (with `takes.default`/`takes.max` exposed on `/api/presets`). Enforces ADR-0010 explicit `intro` rule, zero build step, and zero external CDN dependencies.

# 08: API render + SSE + manifest/presets/health/recent

**What to build:** Chạy console local, tạo Job qua HTTP, theo dõi tiến trình từng stage bằng SSE, đọc manifest, presets, health và danh sách Render gần đây.

**Blocked by:** 03 — Job store; 05 — Score; 06 — Dẫn thơ; 07 — Mix

**Status:** ready-for-agent

- [ ] `POST /api/render` nhận poem, title, author, voice, style, preset nhịp, preset mix, takes, intro, music và trả job id.
- [ ] Worker chạy tuần tự normalize → intro (nếu bật) → takes → score → mix; API không block.
- [ ] SSE phát `{stage, status, done, total, msg, cost_usd, error}` và kết thúc đúng.
- [ ] `GET /api/jobs/{id}` trả state, takes, scores, selected take, final URL, cost, errors.
- [ ] `GET /api/presets`, `GET /api/health`, `GET /api/jobs` trả dữ liệu cho UI; health báo ffmpeg, music_ready, provider key.
- [ ] Chỉ bind localhost mặc định; không auth; không multi-tenant.
- [ ] Job state `queued/running/partial/done/failed` đúng với lỗi từng stage.
- [ ] API test dùng TestClient + fake provider; không gọi mạng.

# 08: API render + SSE + manifest/presets/health/recent

**What to build:** Chạy console local, tạo Job qua HTTP, theo dõi tiến trình từng stage bằng SSE, đọc manifest, presets, health và danh sách Render gần đây.

**Blocked by:** 03 — Job store; 05 — Score; 06 — Dẫn thơ; 07 — Mix

**Status:** resolved

- [x] `POST /api/render` nhận poem, title, author, voice, style, preset nhịp, preset mix, takes, intro, music và trả job id.
- [x] Worker chạy tuần tự normalize → intro (nếu bật) → takes → score → mix; API không block.
- [x] SSE phát `{stage, status, done, total, msg, cost_usd, error}` và kết thúc đúng.
- [x] `GET /api/jobs/{id}` trả state, takes, scores, selected take, final URL, cost, errors.
- [x] `GET /api/presets`, `GET /api/health`, `GET /api/jobs` trả dữ liệu cho UI; health báo ffmpeg, music_ready, provider key.
- [x] Chỉ bind localhost mặc định; không auth; không multi-tenant.
- [x] Job state `queued/running/partial/done/failed` đúng với lỗi từng stage.
- [x] API test dùng TestClient + fake provider; không gọi mạng.

## Comments

- 2026-11-30 — Implemented `pipeline/api/` (`create_app`, `RenderWorker`, SSE, routes) + `tests/test_api.py` (14 tests). `run_job` nhận thêm `rhythm`/`manifest_extra` (additive). Manifest của API Job có `takes_requested`, `rhythm`, `mix_preset`, `music`, `worker_finished`; SSE kết thúc bằng event `stage="job"`.
- Deviation có chủ đích (ADR-0010): thêm `POST /api/preview` và `POST /api/intro/suggest` stateless cho form trước render; SSE thêm `state`/`job_id` ngoài shape ticket; `RenderRequest.intro` mặc định `false` ở API vì bật intro chưa có text sẽ fail stage intro (UI vẫn giữ mặc định bật theo spec).
- Full suite: 240 passed.

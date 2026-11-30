# 03: Job store + manifest v2 + Render gần đây

**What to build:** Mỗi lần render là một Job mở lại được. Manifest là source of truth, chứa state, stage, Take, cost, cost log, lỗi, Take đã chọn, intro và Final; CLI liệt kê Render gần đây.

**Blocked by:** 01 — Provider core

**Status:** resolved

- [ ] Manifest v2 có job id, state, stages, takes, cost breakdown, cost log, errors, selected take, intro và final (có thể null).
- [ ] Cập nhật manifest atomic; worker ghi đồng thời không làm hỏng file.
- [ ] Render hiện tại ghi manifest v2 và vẫn tái sử dụng cache PCM.
- [ ] Lệnh recent đọc manifest, sắp xếp mới nhất và hiện state, cost, title.
- [ ] Manifest cũ hoặc thiếu field được đọc an toàn, hoặc báo lỗi rõ ràng.

## Comments

**2026-11-30 — implemented:**
- `pipeline/jobstore.py`: chuẩn hoá manifest v2 (job_id, created_at/updated_at, state, stages với status/started/finished/error, takes, cost breakdown, cost_log, errors, selected_take/mode, intro, final) và giữ field lạ của manifest cũ.
- Ghi atomic bằng temp file + `os.replace`; lock theo Job gồm thread lock, `flock` file lock và `asyncio.Lock` (`aupdate`). Cost log append cũng đi qua store.
- `run_job` ghi manifest v2, state/stage/error khi render fail, vẫn tái sử dụng cache PCM.
- `score_job` đọc/ghi qua store: cập nhật `takes[].transcript`, `takes[].score`, `takes[].selected`, `selected_take`/`selected_mode`, `cost.asr` (giữ chi phí thực khi transcript reuse); field của render được giữ nguyên; lỗi score đánh dấu stage failed/partial thay vì kẹt running.
- `CostLogEntry` + `make_cost_log_entry` dùng chung cho TTS/ASR; `cost_breakdown` và `record_error` gom shape lặp lại.
- `pipeline.recent` CLI (`load_recent`, `--limit`, `--json`) sắp xếp theo `created_at`; manifest hỏng hiện dòng `failed` kèm lỗi rõ.
- Test: 97 pass — atomic update/no temp file, concurrent async/thread update, legacy normalization, recent sort/limit/json, manifest v2 sau render/score, render fail state/errors.


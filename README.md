# short-poem

Biến một bài thơ ngắn tiếng Việt (4–8 **Dòng**) thành audio đọc chậm, trầm, có **Dẫn thơ**, nhiều **Take**, chấm điểm và mix nhạc nền.

> Trạng thái: **M1 done** — pipeline normalize → TTS Gemini direct → Take → manifest đã chạy thật. M2 (ASR + Score) đang triển khai; Mix/API/UI theo ticket trong `.scratch/short-poem/issues/`.

## Chạy bằng Docker

Image đã cài sẵn **Python 3.14 + ffmpeg/ffprobe + dev deps**, không cần cài gì trên máy.

```sh
cp .env.example .env      # mở .env, điền GEMINI_API_KEY
docker compose build
```

Chạy container dưới **UID/GID của bạn** để file output không bị root sở hữu:

```sh
dc() { docker compose run --rm --user "$(id -u):$(id -g)" app "$@"; }

dc pytest                                        # test, không gọi mạng
dc pipeline.render poem.txt --takes 3 --fake     # thử luồng, không tốn tiền
dc pipeline.audition --out audition              # audition giọng vi-VN
dc pipeline.render poem.txt --takes 3 --voice <voice_id>   # render thật
```

> PowerShell: thay `--user "$(id -u):$(id -g)"` bằng ID của bạn, hoặc bỏ qua và chấp nhận file do root sở hữu.

### Audition giọng (cổng quyết định trước M1)

`dc pipeline.audition --out audition` in bảng voice `vi-VN` (nữ / trầm / Narrator) kèm F0 median, lưu `audition/<voice_id>.wav` để bạn nghe, rồi chốt 1 `voice_id` + `f0_band` vào `presets/voices.yaml`.

### Kết quả render

Trong `jobs/job-<id>/`:

- `speech_text.txt` — **Văn bản đọc** (đã chèn pause tag + Nhấn HOA)
- `pause_plan.json` — **Pause plan**
- `take1.wav`, `take2.wav`, … — từng **Take** (24 kHz mono)
- `manifest.json` — manifest v2: `job_id`, `state`, `stages`, từng Take (audio, provider, attempts, transcript, `asr_status`/`asr_cost_usd`/`asr_attempt_cost_usd`, score, selected), cost breakdown TTS/ASR/text, `errors`, `selected_take` + `selected_mode` + `selected_reason`, `intro`, `final`
- `cost_log.jsonl` — mọi Attempt TTS/ASR (kể cả fail/cache), append qua Job store

Manifest được ghi atomic (temp file + `os.replace`) và có lock theo Job, nên worker/API/CLI không ghi đè nhau. Cache PCM nằm ở `cache/` — rerun cùng `run_nonce` không gọi lại provider.

### Chấm điểm M2 (ASR + Score)

```sh
dc pipeline.score_job jobs/job-<id>              # ASR thật + ffmpeg LUFS
dc pipeline.score_job jobs/job-<id> --fake-asr   # thử không gọi mạng
```

Ghi `scores.json` và cập nhật `manifest.json` qua Job store: `takes[].transcript` (text/words/request_id/cost), `takes[].asr_status` (`ok`/`unscored`/`error`), `takes[].asr_cost_usd`, `takes[].asr_attempt_cost_usd`, `takes[].score`, `takes[].selected`, `selected_take`/`selected_mode`/`selected_reason`, `cost.asr`; các field của render được giữ nguyên. Ngưỡng/trọng số ở `presets/score.yaml`.

Pause repair chèn silence vào đúng boundary khi gate <80% (Ngắt ≥0,15s; Nghỉ dòng/khổ ≥0,22s), cập nhật lại WAV + word timestamps rồi mới chấm Hard-fail. Khi mọi Take Hard-fail, Auto-pick chọn Take điểm cao nhất làm `best_effort` kèm lý do; Take `Unscored` không tham gia chọn nhưng vẫn nằm trong manifest. Fixture calibration: `fixtures/luc_bat.txt`, `fixtures/that_ngon.txt`, `fixtures/tu_do.txt`.

### Danh sách render gần đây

```sh
dc pipeline.recent                 # bảng job_id, state, cost, created_at, title
dc pipeline.recent --limit 10      # giới hạn số job
dc pipeline.recent --json          # cho script/API
```

Đọc `jobs/*/manifest.json`, sắp xếp theo `created_at` mới nhất. Manifest cũ/thiếu field được chuẩn hoá an toàn; manifest hỏng hiện một dòng `invalid` kèm lỗi rõ.

### wslc (tuỳ chọn trên WSL)

`wslc` (WSL Containers) dùng cú pháp Docker nhưng **chưa hỗ trợ Compose**; nếu dùng thì chạy trực tiếp:

```sh
wslc build -t short-poem:latest .
wslc run --rm short-poem:latest pytest
wslc run --rm -v "<win-path-with-forward-slashes>:/app" short-poem:latest pipeline.render poem.txt --takes 3 --fake
```

## Chạy không dùng container

Cần Python 3.14 + ffmpeg/ffprobe hệ thống:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
python -m pipeline.render poem.txt --takes 3 --fake
```

## Tài liệu

- `docs/spec.md` — spec hiện hành (source of truth)
- `.scratch/short-poem/issues/` — ticket triển khai M2–M5 (blocked-by + acceptance criteria)
- `docs/adr/` — quyết định kiến trúc (0001–0009)
- `GLOSSARY.md` — từ vựng domain
- `docs/research/gemini-direct-api.md` — fact check Gemini API (verified 2026-11-29)

# short-poem

Biến một bài thơ ngắn tiếng Việt (4–8 **Dòng**) thành audio đọc chậm, trầm, có **Dẫn thơ**, nhiều **Take**, chấm điểm và mix nhạc nền.

> Trạng thái: **M1–M5 hoàn thiện (Pipeline + Mix/Final + Console API & UI + Calibration)** — pipeline normalize → TTS Gemini direct → Take → ASR/Score → Auto-pick → Mix/Final WAV/MP3 đã chạy thật; Console UI 3 cột tại `http://127.0.0.1:8000` (`pipeline.api`) và **Calibration M5** (`docs/calibration.md`) đã xong. Còn lại mở rộng sau Phase 1 (video M6) trong `docs/spec.md`.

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
dc pipeline.preview poem.txt                     # xem trước 0đ, không gọi provider
dc pipeline.render poem.txt --takes 3 --fake     # thử luồng, không tốn tiền
dc pipeline.audition --out audition              # audition giọng vi-VN
dc pipeline.render poem.txt --takes 3 --voice <voice_id>   # render thật
dc pipeline.render poem.txt --takes 3 --voice <voice_id> --intro-text "Dẫn thơ đã sửa."
dc pipeline.intro suggest poem.txt --title "..." --author "..." --fake
dc pipeline.intro render jobs/job-<id> --text "..." --fake
dc pipeline.intro retry jobs/job-<id> --fake
dc pipeline.mix jobs/job-<id> --preset san_khau
dc pipeline.mix jobs/job-<id> --preset san_khau_kho
dc pipeline.calibrate --fake --takes 1              # thử calibration không gọi mạng
dc pipeline.calibrate --takes 1                     # calibration thật 3 fixture
dc pipeline.api                                  # console API, 127.0.0.1:8000
```

> PowerShell: thay `--user "$(id -u):$(id -g)"` bằng ID của bạn, hoặc bỏ qua và chấp nhận file do root sở hữu.

### Audition giọng (cổng quyết định trước M1)

`dc pipeline.audition --out audition` in bảng voice `vi-VN` (nữ / trầm / Narrator) kèm F0 median, lưu `audition/<voice_id>.wav` để bạn nghe, rồi chốt 1 `voice_id` + `f0_band` vào `presets/voices.yaml`.

### Xem trước 0đ (preview)

```sh
dc pipeline.preview poem.txt
dc pipeline.preview poem.txt --rhythm-preset ngat_dai
dc pipeline.preview poem.txt --respell "ĐT=điện thoại" --emphasis 1:2 --emphasis 1:4
dc pipeline.preview poem.txt --json
```

In **Văn bản gốc**, **Văn bản đọc**, **Pause plan**, **Thể thơ**, số **Tiếng** mỗi **Dòng**, thời lượng/cost ước tính và warnings (số/ngày không viết được thành chữ). Lệnh không tạo Provider, không cần `GEMINI_API_KEY`, không gọi mạng.

**Preset nhịp** nằm ở `presets/rhythm.yaml` (`chuan`, `ngat_dai`); đổi preset làm đổi **Ngắt**/**Nghỉ dòng**/**Nghỉ khổ**, nên **Văn bản đọc** và **Pause plan** đổi theo. **Respell** chỉ sửa **Văn bản đọc**. **Nhấn** mặc định là **Tiếng** cuối **Dòng**; `--emphasis LINE:SYLLABLE` (1-based) thay thế **Nhấn** mặc định trên đúng **Dòng** đó. Provider thiếu angle tags/caps emphasis fail-fast ngay trong preview (thử bằng `--no-angle-tags` / `--no-caps-emphasis`).

### Dẫn thơ

```sh
dc pipeline.intro suggest poem.txt --title "Truyện Kiều" --author "Nguyễn Du"   # chỉ text provider
dc pipeline.render poem.txt --takes 3 --intro-file intro.txt                   # render kèm Dẫn thơ
dc pipeline.intro render jobs/job-<id> --text-file intro.txt                   # đúng text đã sửa
dc pipeline.intro retry jobs/job-<id>                                          # retry, không render lại Take
```

`pipeline.intro suggest` chỉ gọi **Provider** text (`gemini-3.5-flash-lite`), trả draft ≤35 từ / 1–3 câu và không gọi TTS; draft không đạt ràng buộc bị từ chối nhưng cost lời gọi vẫn được báo. `--intro-text`/`--intro-file` bật **Dẫn thơ** ngay từ lần render đầu; `pipeline.intro render`/`retry` đọc **Dẫn thơ** đã sửa trong manifest (hoặc `--text`/`--text-file`), dùng đúng **Giọng** và **Style** của **Bài thơ**. Hàm ghép **Dẫn thơ → 0,9 giây im lặng → Bài thơ** (`join_intro_and_poem`) là seam cho Mix/Final ở ticket 07.

**Dẫn thơ** lỗi → **Job** `failed` nhưng các **Take** vẫn được giữ; `pipeline.intro retry` render lại **Dẫn thơ** mà không gọi lại TTS cho **Take**. Tắt **Dẫn thơ** thì không có lời gọi text/TTS intro và **Job** không có điều kiện fail intro. Cost gợi ý ghi vào `cost.text`, cost TTS intro vào `cost.tts`, mọi **Attempt** vào `cost_log.jsonl`.

### Mix + Final

```sh
dc pipeline.mix jobs/job-<id> --preset san_khau                       # cần MUSIC_PATH tồn tại
dc pipeline.mix jobs/job-<id> --preset san_khau_kho                   # bản khô, không cần nhạc
dc pipeline.mix jobs/job-<id> --preset tho_am --music music/khac.m4a --take 1
```

`presets/mix.yaml` có 4 **Preset mix**: `san_khau`, `tho_am`, `thien_tram`, `san_khau_kho`; mọi tham số DSP nằm trong YAML. Graph ffmpeg đúng thứ tự: highpass → loudnorm tạm → music volume/fade → `sidechaincompress` (music là main, voice là sidechain) → `amix normalize=0` → reverb `aecho` → master loudnorm −14 LUFS / −1 dBTP → limiter → fade out. Preset cần nhạc mà thiếu file → **Job** `partial` kèm đường dẫn mong đợi; **Take** vẫn giữ, sửa file rồi mix lại miễn phí (không gọi TTS). Final xuất `final.wav` 48 kHz stereo + `final.mp3` 320 kbps; `san_khau_kho` là bản khô để dựng video.

Repo **không bundle nhạc**. Đặt file của bạn ở `music/default.m4a` (thư mục `music/` đã gitignore) hoặc set `MUSIC_PATH=/đường/dẫn/khac.m4a` trong `.env`; `--music` ghi đè cho một lần chạy. Preset `san_khau_kho` không đọc file nhạc.

### Kết quả render

Trong `jobs/job-<id>/`:

- `speech_text.txt` — **Văn bản đọc** (đã chèn pause tag + Nhấn HOA)
- `pause_plan.json` — **Pause plan**
- `take1.wav`, `take2.wav`, … — từng **Take** (24 kHz mono)
- `intro.wav` — **Dẫn thơ** (nếu bật), cùng **Giọng**/**Style** với **Bài thơ**
- `final.wav`, `final.mp3` — **Final** sau mix (nếu chạy `pipeline.mix`), WAV 48 kHz stereo + MP3 320 kbps
- `manifest.json` — manifest v2: `job_id`, `state`, `stages`, từng Take (audio, provider, attempts, transcript, `asr_status`/`asr_cost_usd`/`asr_attempt_cost_usd`, score, selected), cost breakdown TTS/ASR/text, `errors`, `selected_take` + `selected_mode` + `selected_reason`, `intro` (enabled/text/audio/cost), `final` (wav/mp3/preset/take_index/music/duration_s/lufs/true_peak_db)
- `cost_log.jsonl` — mọi Attempt TTS/ASR/text (kể cả fail/cache), append qua Job store

Manifest được ghi atomic (temp file + `os.replace`) và có lock theo Job, nên worker/API/CLI không ghi đè nhau. Cache PCM nằm ở `cache/` — rerun cùng `run_nonce` không gọi lại provider.

### Chấm điểm M2 (ASR + Score)

```sh
dc pipeline.score_job jobs/job-<id>              # ASR thật + ffmpeg LUFS
dc pipeline.score_job jobs/job-<id> --fake-asr   # thử không gọi mạng
```

Ghi `scores.json` và cập nhật `manifest.json` qua Job store: `takes[].transcript` (text/words/request_id/cost), `takes[].asr_status` (`ok`/`unscored`/`error`), `takes[].asr_cost_usd`, `takes[].asr_attempt_cost_usd`, `takes[].score`, `takes[].selected`, `selected_take`/`selected_mode`/`selected_reason`, `cost.asr`; các field của render được giữ nguyên. Ngưỡng/trọng số ở `presets/score.yaml`.

Pause repair chèn silence vào đúng boundary khi gate <80% (Ngắt ≥0,15s; Nghỉ dòng/khổ ≥0,22s), cập nhật lại WAV + word timestamps rồi mới chấm Hard-fail. Khi mọi Take Hard-fail, Auto-pick chọn Take điểm cao nhất làm `best_effort` kèm lý do; Take `Unscored` không tham gia chọn nhưng vẫn nằm trong manifest. Fixture calibration: `fixtures/luc_bat.txt`, `fixtures/that_ngon.txt`, `fixtures/tu_do.txt`.

### Calibration M5 (3 fixture + chốt ngưỡng)

```sh
dc pipeline.calibrate --fake --takes 1                              # chạy thử với fake + PCM tổng hợp (0đ)
dc pipeline.calibrate --takes 1 --out jobs/calibration             # render + ASR + score thật trên 3 fixture
dc pipeline.calibrate --rescore jobs/calibration/cal-* --evidence  # chấm lại từ cache ASR + bằng chứng take lỗi (0đ)
```

`presets/score.yaml` là nguồn duy nhất cho toàn bộ ngưỡng/trọng số/hệ số phạt của Score (không còn hardcode trong `pipeline/score.py`), đã hiệu chuẩn trên dữ liệu thật của `gemini-3.8-flash-lite-tts` + `gemini-3.5-transcribe` (`tempo: 0.62–0.95` s/tiếng, `f0_std_limit_hz: 70.0`, `lufs_min: -23.5`, `tail_dbfs: -80.0`, giữ chặt `hard_fail.cer: 0.08` và `pause.*`). Chi tiết số đo và bằng chứng take sạch vs nuốt chữ / quá nhanh / thiếu pause xem `docs/calibration.md`.

### Danh sách render gần đây

```sh
dc pipeline.recent                 # bảng job_id, state, cost, created_at, title
dc pipeline.recent --limit 10      # giới hạn số job
dc pipeline.recent --json          # cho script/API
```

Đọc `jobs/*/manifest.json`, sắp xếp theo `created_at` mới nhất. Manifest cũ/thiếu field được chuẩn hoá an toàn; manifest hỏng hiện một dòng `invalid` kèm lỗi rõ.

### API & Console UI local (3 cột + SSE + điều khiển)

```sh
dc pipeline.api                 # uvicorn 127.0.0.1:8000, mở trình duyệt tại http://127.0.0.1:8000
dc pipeline.api --port 9000
```

Mở `http://127.0.0.1:8000` (không cần build step, vanilla HTML/CSS/ES modules): cột trái nhập **Bài thơ** + **Dẫn thơ** + preview 0đ; cột giữa theo dõi SSE + grid **Take** (waveform Web Audio + canvas, breakdown **Score**, **Auto-pick** / override, remix **Preset mix** 0đ TTS, render thêm **Take**); cột phải nghe/tải **Final** WAV/MP3, xem cost, log lỗi và mở lại **Job** từ "Render gần đây".

Render và theo dõi tiến trình:

```sh
curl -sX POST localhost:8000/api/render -H 'content-type: application/json' -d '{
  "poem": "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau",
  "title": "Truyện Kiều", "author": "Nguyễn Du",
  "takes": 3, "mix_preset": "san_khau_kho"
}'
curl -N localhost:8000/api/jobs/job-<id>/events      # SSE từng stage
curl -s localhost:8000/api/jobs/job-<id>             # manifest + URL file
```

Preview 0đ và điều khiển:

```sh
curl -sX POST localhost:8000/api/preview -H 'content-type: application/json' \
  -d '{"poem":"...","takes":3}'
curl -sX POST localhost:8000/api/jobs/job-<id>/normalize-preview -H 'content-type: application/json' -d '{}'
curl -sX POST localhost:8000/api/jobs/job-<id>/intro/suggest -H 'content-type: application/json' -d '{}'
curl -sX POST localhost:8000/api/jobs/job-<id>/select -H 'content-type: application/json' \
  -d '{"take_index":1,"mix_preset":"san_khau_kho"}'
curl -sX POST localhost:8000/api/jobs/job-<id>/takes -H 'content-type: application/json' -d '{"count":2}'
curl -sX POST localhost:8000/api/jobs/job-<id>/intro/retry -H 'content-type: application/json' \
  -d '{"text":"Dẫn thơ mới."}'
```

Các endpoint còn lại: `GET /api/jobs` (Render gần đây), `GET /api/presets`, `GET /api/health`, `GET /api/jobs/{id}/files/{filename}`. Render chạy worker nền + SSE; append Take/select/retry Dẫn thơ trả manifest đồng bộ và trả 409 nếu Job đang render. Quyết định API ghi ở `docs/adr/0010-api-controls.md`.

### Đăng nhập Pocket ID (tuỳ chọn)

Mặc định Console chạy local không yêu cầu đăng nhập. Khi triển khai sau HTTPS reverse proxy và muốn xác thực passkey qua [Pocket ID](https://github.com/pocket-id/pocket-id):

1. Tạo OIDC Client trong Pocket ID với Callback URL `https://<domain>/auth/callback` (hỗ trợ cả Confidential Client và Public Client PKCE).
2. Điền các biến `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` (nếu có), `OIDC_SESSION_SECRET`, và `APP_BASE_URL` trong `.env`.
3. Chạy `pipeline.api --host 0.0.0.0 --port 8000` sau reverse proxy TLS (mặc định đã bật `--proxy-headers`; chỉnh `--forwarded-allow-ips` hoặc `FORWARDED_ALLOW_IPS` nếu proxy ở host/container khác).

Khi bật `OIDC_ISSUER_URL`, `GET /` hiện màn hình đăng nhập Pocket ID, mọi `/api/*` (trừ `/api/health` trả `{status}` tối giản) trả `401` nếu chưa có cookie session, và mỗi **Job** mới ghi thêm `created_by` vào `manifest.json`.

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
python -m pipeline.preview poem.txt
python -m pipeline.render poem.txt --takes 3 --fake
python -m pipeline.intro suggest poem.txt --fake
python -m pipeline.mix jobs/job-<id> --preset san_khau_kho
python -m pipeline.api
```

## Tài liệu

- `docs/spec.md` — spec hiện hành (source of truth)
- `docs/calibration.md` — báo cáo calibration M5 trên 3 fixture thật + chốt `presets/score.yaml`
- `.scratch/short-poem/issues/` — ticket triển khai M2–M5 (blocked-by + acceptance criteria)
- `docs/adr/` — quyết định kiến trúc (0001–0010)
- `GLOSSARY.md` — từ vựng domain
- `docs/research/gemini-direct-api.md` — fact check Gemini API (verified 2026-11-29)

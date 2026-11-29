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
- `manifest.json` — meter, take ids, cost (`source: "estimated-from-usage"`), warnings

Cache PCM nằm ở `cache/` — rerun cùng `run_nonce` không gọi lại provider.

### Chấm điểm M2 (ASR + Score)

```sh
dc pipeline.score_job jobs/job-<id>              # ASR thật + ffmpeg LUFS
dc pipeline.score_job jobs/job-<id> --fake-asr   # thử không gọi mạng
```

Ghi `scores.json` và cập nhật `manifest.json` (`scores`, `selected_take`, `asr_cost_usd`). Ngưỡng/trọng số ở `presets/score.yaml`. Fixture calibration: `fixtures/luc_bat.txt`, `fixtures/that_ngon.txt`, `fixtures/tu_do.txt`.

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

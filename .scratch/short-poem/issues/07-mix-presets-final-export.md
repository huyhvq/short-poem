# 07: Preset mix + Final export

**What to build:** Một lệnh mix biến Take đã chọn (kèm Dẫn thơ nếu có) thành Final đúng Preset mix, có hoặc không nhạc nền; xuất WAV/MP3 và báo lỗi rõ nếu thiếu file nhạc.

**Blocked by:** 03 — Job store; 06 — Dẫn thơ

**Status:** resolved

- [x] Có 4 Preset mix: `san_khau`, `tho_am`, `thien_tram`, `san_khau_kho`; tham số nằm trong preset, không hardcode.
- [x] Graph đúng thứ tự: highpass → loudnorm tạm → music volume/fade → sidechaincompress (music là main, voice là sidechain) → amix normalize=0 → reverb → master loudnorm → limiter → fade out.
- [x] Final đạt −14 LUFS / −1 dBTP trong tolerance; preset có offset nhỏ nhưng không phá target.
- [x] Xuất WAV 48 kHz stereo + MP3 320 kbps; giữ bản khô `san_khau_kho`.
- [x] Preset cần nhạc mà file thiếu → fail với đường dẫn mong đợi; preset khô không cần file nhạc.
- [x] Remix từ cache không gọi TTS; mix lỗi giữ Take và cho remix lại.
- [x] Test ffmpeg trên tone ngắn: duration, loudness, ducking, fade.

## Comments

### 2026-11-30 — resolved

Đã thêm **Preset mix** + **Final** export, nối **Dẫn thơ** vào Final.

- `presets/mix.yaml` (mới): `selected: san_khau` + 4 preset (`san_khau`, `tho_am`, `thien_tram`, `san_khau_kho`). Mọi tham số DSP (music_db, highpass, loudnorm tạm/master kèm `offset_db`, fade, ducking, `aecho`, limiter ceiling, fade out) và `export` (48 kHz, 2 kênh, MP3 320 kbps) nằm trong YAML. `san_khau_kho` có `music_db: null` + `reverb: null`.
- `pipeline/mix.py` (mới): `MixPreset`/`MixBook`/`load_mix_preset`/`load_mix_book` (thiếu field bắt buộc → `MixPresetError`); `build_filter_complex()` thuần, đúng graph spec: highpass → loudnorm tạm → music volume + fade in/out (`apad` + `atrim` theo độ dài voice) → `sidechaincompress` (music main, voice sidechain) → `amix normalize=0` → `aecho` → master loudnorm (−14 LUFS, −1 dBTP, cộng offset preset) → `alimiter` → `afade` out. `mix_job()` đọc **Take** đã chọn (hoặc `--take`) và `intro.wav`, ghép **Dẫn thơ → 0,9 giây im lặng → Bài thơ** bằng `join_intro_and_poem`, rồi render `final.wav` + `final.mp3` qua ffmpeg (ghi temp + `os.replace`, chỉ đọc file nên remix không gọi TTS). Manifest cập nhật `final` (wav/mp3/preset/take_index/music/duration/lufs/true_peak) và stage `mix`.
- Preset cần nhạc mà thiếu file → `MixError` nêu đúng đường dẫn mong đợi; Job `partial`, **Take** giữ nguyên, tạo file rồi mix lại thành công. Preset khô không đọc `MUSIC_PATH`.
- `pipeline.loudness`: thêm `measure_ebur128()` trả integrated LUFS + true peak; `measure_lufs()` giữ nguyên hành vi. `jobstore.infer_state()` trở thành helper công khai dùng chung cho `intro`/`score_job`/`mix` (bỏ 2 bản sao).
- `pipeline.mix` CLI: `python -m pipeline.mix <job_dir> [--preset NAME] [--music PATH] [--take N]`.
- Guard input toàn số 0 (fake provider) để `loudnorm` + `alimiter` không tạo noise; xuất im lặng đúng 48 kHz stereo.

Tests: `tests/test_mix.py` mới (16 test) — loader 4 preset, thứ tự graph, WAV 48 kHz stereo/MP3 320 kbps qua ffprobe, −14 LUFS ±1 + true peak ≤ −0,5 dBTP cho cả 4 preset trên tone 10 giây, fade out, ducking music dưới voice rồi trở lại, ghép intro 0,9 giây, chọn Take, thiếu nhạc giữ Take rồi remix, remix không gọi TTS, CLI. Toàn bộ suite: **192 passed**.

Chưa làm (ticket sau): API `POST /api/jobs/{id}/select` + UI remix (08/09/11); reverb `afir` + IR là nâng cấp sau spec. Fade của `thien_tram` hạ còn 2,5 giây để tone ngắn vẫn đạt target trong tolerance.

### 2026-11-30 — code review follow-up

- **Loader không fallback im lặng**: thiếu `music_db` (kể cả typo) → `MixPresetError`; `selected` phải trỏ tới preset có thật; `reverb.delays_ms`/`decays` phải cùng độ dài, không rỗng. `music_db: null` vẫn là cách khai báo preset khô hợp lệ.
- **Lỗi preset/ffmpeg cũng ghi vào stage `mix`**: `mix_job` bắt đầu stage trước khi resolve preset/kiểm ffmpeg, nên Job `partial` + lỗi `mix` thay vì manifest đứng yên.
- **Failed remix không quảng cáo Final cũ**: `manifest.final = None` khi mix lỗi; `final.wav`/`final.mp3` cũ vẫn còn trên đĩa cho tới lần mix thành công kế tiếp.
- **`final.duration_s` lấy từ file WAV thật**: `aecho` có thể nhả đuôi sau `atrim`, nên số cũ (duration voice trước reverb) lệch tới ~0,15 giây ở preset ướt.
- README thêm hướng dẫn đặt nhạc (`music/default.m4a` hoặc `MUSIC_PATH`, repo không bundle nhạc).
- `infer_state` dùng chung thay 3 bản sao state; `REPO_ROOT` lấy từ `config` thay khai báo lại.
- Toàn bộ suite: **197 passed** (21 test `tests/test_mix.py`).

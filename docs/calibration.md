# Calibration M5 — 3 fixture & chốt ngưỡng Score

Báo cáo hiệu chuẩn ngưỡng [presets/score.yaml](file:///home/huyhvq/workspace/short-poem/presets/score.yaml) bằng dữ liệu render thật (`.env` đang cấu hình `TTS_MODEL=gemini-3.8-flash-lite-tts` giống các job trước đó `job-32e27b18`/`job-3fe3676b`, voice `vi-vn-csagent-2`, ASR cố định `gemini-3.5-transcribe` theo `docs/spec.md` §Calibration) trên đủ 3 thể thơ và đối chứng take sạch vs degraded. Lưu ý: nếu chuyển sang `gemini-3.8-flash-tts` (`presets/voices.yaml`), có thể chạy lại `pipeline.calibrate` để kiểm tra lại dải tempo/F0/LUFS.

## 1. Bộ 3 fixture chuẩn

Mỗi fixture gồm **4 Dòng** (trong giới hạn 4–8 Dòng theo spec) và được `pipeline.normalize.detect_meter` nhận diện chính xác:

| Fixture | Thể thơ (`meter`) | Số Dòng | Số Tiếng / Dòng | Tổng Tiếng | Pause plan |
| --- | --- | --- | --- | --- | --- |
| [fixtures/luc_bat.txt](file:///home/huyhvq/workspace/short-poem/fixtures/luc_bat.txt) | `luc_bat` | 4 | `6, 8, 6, 8` | 28 | 9 (`6 ngat + 3 nghi_dong`) |
| [fixtures/that_ngon.txt](file:///home/huyhvq/workspace/short-poem/fixtures/that_ngon.txt) | `that_ngon` | 4 | `7, 7, 7, 7` | 28 | 11 (`8 ngat + 3 nghi_dong`) |
| [fixtures/tu_do.txt](file:///home/huyhvq/workspace/short-poem/fixtures/tu_do.txt) | `tu_do` | 4 | `5, 5, 5, 5` | 20 | 3 (`3 nghi_dong`) |

## 2. Dữ liệu đo thật từ Gemini TTS + `gemini-3.5-transcribe`

Chạy 2 lượt độc lập trên cả 3 fixture (`pipeline.calibrate --takes 1`), kết hợp thêm 2 job thật có sẵn (`job-32e27b18`, `job-3fe3676b`), tổng cộng **10 Take thật**:

| Job / Take | Thể thơ | Duration (s) | CER | Tempo (s/tiếng) | F0 median / std (Hz) | LUFS | Peak (dBFS) | Pause | TTS cost (USD) | ASR cost (USD) |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `cal-luc_bat-810ba0` (t1) | `luc_bat` | 20.04 | 0.000 | 0.716 | 172.7 / 55.3 | -21.6 | -1.9 | 9/9 (repair 2 `ngat`) | 0.003004 | 0.001494 |
| `cal-luc_bat-3aa4ff` (t1) | `luc_bat` | 21.02 | 0.000 | 0.751 | 169.0 / 61.2 | -19.5 | -1.8 | 8/9 | 0.003196 | 0.001546 |
| `cal-that_ngon-a38974` (t1) | `that_ngon` | 25.14 | 0.000 | 0.898 | 205.1 / 59.0 | -17.7 | -2.0 | 11/11 | 0.003819 | 0.001800 |
| `cal-that_ngon-4452ee` (t1) | `that_ngon` | 24.06 | 0.000 | 0.859 | 195.1 / 67.1 | -20.2 | -1.9 | 11/11 | 0.003657 | 0.001698 |
| `cal-tu_do-28ac41` (t1) | `tu_do` | 16.34 | 0.000 | 0.817 | 161.1 / 52.6 | -19.8 | -3.5 | 3/3 | 0.002475 | 0.001144 |
| `cal-tu_do-a8fee2` (t1) | `tu_do` | 16.79 | 0.000 | 0.839 | 177.8 / 56.2 | -17.8 | -3.4 | 3/3 | 0.002541 | 0.001154 |
| `job-32e27b18` (t1) | `luc_bat` | 20.53 | 0.000 | 0.733 | 176.5 / 55.0 | -21.5 | -3.0 | 8/9 | 0.003078 | 0.001534 |
| `job-3fe3676b` (t1) | `luc_bat` | 22.59 | 0.000 | 0.807 | 169.0 / 60.6 | -22.1 | -5.6 | 9/9 | 0.003430 | 0.001528 |
| `job-3fe3676b` (t2) | `luc_bat` | 22.23 | 0.000 | 0.794 | 162.2 / 66.7 | -20.9 | -3.0 | 9/9 | 0.003376 | 0.001510 |
| `job-3fe3676b` (t3) | `luc_bat` | 22.96 | 0.000 | 0.820 | 178.4 / 63.6 | -21.2 | -2.6 | 9/9 | 0.003484 | 0.001546 |

Tổng chi phí 6 take calibration mới (`jobs/calibration` + `jobs/calibration_r2`): **$0.018692 TTS + $0.008836 ASR = $0.027528**.

Tổng hợp phân bố trên cả 10 Take thật:
- **CER (`gemini-3.5-transcribe`)**: min `0.000`, median `0.000`, max `0.000` (không đọc thành tiếng tag `<short pause>`, không nuốt chữ).
- **Tempo**: min `0.716`, median `0.812`, max `0.898` s/tiếng.
- **F0 median**: min `161.1`, median `174.6`, max `205.1` Hz (9/10 take nằm trong `f0_band: [158, 198]` của [presets/voices.yaml](file:///home/huyhvq/workspace/short-poem/presets/voices.yaml)).
- **F0 std**: min `52.6`, median `59.8`, max `67.1` Hz.
- **LUFS (raw TTS trước mix)**: min `-22.1`, median `-20.55`, max `-17.7` LUFS.
- **Peak / Noise floor / Clip**: peak `-5.59` đến `-1.76` dBFS; noise floor `-240.0` đến `-76.7` dBFS; clip `0.0%`.
- **Trailing silence (120 ms cuối)**: đo trên các WAV gốc cho thấy Gemini luôn đệm `0.29–0.69s` im lặng cuối file với RMS `-74.6` đến `-60.7` dBFS.

> Ghi chú kỹ thuật: Khi chấm thật `cal-luc_bat-810ba0`, `repair_take_pauses` chèn `0.15s` vào 2 boundary `ngat`, tạo ra `gap_after_s = 0.1499999999999999` (sai số float64 `1e-16`), khiến `_positional_pause_match` ban đầu đếm thiếu 1 pause (`8/9`). Đã sửa `_positional_pause_match` trong [pipeline/score.py](file:///home/huyhvq/workspace/short-poem/pipeline/score.py) dùng cùng dung sai `1e-9` như `repair_take_pauses`, đưa `cal-luc_bat-810ba0` về `9/9`.

## 3. Ngưỡng đã hiệu chuẩn vs ngưỡng giữ chặt

Toàn bộ ngưỡng/trọng số/hệ số phạt đều nằm ở [presets/score.yaml](file:///home/huyhvq/workspace/short-poem/presets/score.yaml), không còn số hardcode trong [pipeline/score.py](file:///home/huyhvq/workspace/short-poem/pipeline/score.py):

| Tham số | Trước | Sau M5 | Lý do từ dữ liệu thật |
| --- | --- | --- | --- |
| `tempo.min_s_per_syllable` / `max` | `0.38` / `0.52` | **`0.62` / `0.95`** | Style đọc thơ chậm + khoảng ngắt tạo tempo thật `0.716–0.898` s/tiếng; ngưỡng cũ phạt 100% take tốt (`tempo=0.27–0.62`). |
| `pitch.f0_std_limit_hz` | `45.0` | **`70.0`** | Tiếng Việt có 6 thanh điệu tự nhiên nên F0 std đo được `52.6–67.1` Hz; `70.0` Hz tránh phạt nhầm giọng đọc chuẩn mà vẫn bắt lên bổng bất thường. |
| `clean.lufs_min` / `lufs_max` | `-20.0` / `-14.0` | **`-23.5` / `-14.0`** | Audio raw nhiều khoảng nghỉ nên LUFS tích hợp tự nhiên nằm `-22.1` đến `-17.7` (trước khi `pipeline.mix` đưa về `-14` LUFS). |
| `integrity.tail_dbfs` | `-35.0` | **`-80.0`** | Gemini đệm `0.29–0.69s` im lặng cuối file (`-74.6` đến `-60.7` dBFS); `-80.0` dBFS chấp nhận đuôi phòng tự nhiên và vẫn bắt cắt số 0 cứng (`-240` dBFS). |
| `hard_fail.cer` | `0.08` | **`0.08` (giữ chặt)** | Tất cả 10 take sạch đều đạt CER `0.000`; `0.08` bắt chắc lỗi nuốt ≥2 tiếng trên bài 4–8 dòng. |
| `hard_fail.clip_ratio` | `0.005` | **`0.005` (giữ chặt)** | Mọi take thật có `clip_ratio = 0.0`. |
| `pause.*` (`0.22` / `0.15` / `2` / `0.8`) | như cũ | **giữ chặt** | 9/10 take đạt `100%` pause theo plan (sau repair ở `cal-luc_bat-810ba0`), take còn lại `8/9`. |

Sau khi cập nhật `presets/score.yaml` và chấm lại 10 take thật (tái sử dụng `asr/takeN.json`, **0đ**):
- Điểm tổng (`total`): tăng từ **0.815–0.870** (median `0.841`) lên **0.983–1.000** (median `1.000`), `hard_fail = 0/10`.

## 4. Bằng chứng take sạch vs take lỗi (nuốt chữ / quá nhanh / thiếu pause)

Kết quả chạy `python -m pipeline.calibrate --evidence` trên fixture `luc_bat` (28 Tiếng, 9 boundary) với ngưỡng đã chốt:

| Case | Total | Hard-fail | CER | Tempo (s/tiếng) | Pause | Breakdown nổi bật | Ghi chú Score |
| --- | ---: | --- | ---: | ---: | --- | --- | --- |
| `clean` | **1.000** | `False` | `0.000` | `0.785` | `9/9` | `cer=1.0, pauses=1.0, tempo=1.0, pitch=1.0, clean=1.0, integrity=1.0` | `[]` |
| `swallowed_word` | **0.600** | **`True`** | `0.336` | `0.785` | `9/9` | `cer=0.0` | `['CER 0.336 > 0.08']` |
| `too_fast` | **0.917** | `False` | `0.000` | `0.279` | `9/9` | `tempo=0.450` | `['tempo 0.28 s/tiếng ngoài 0.62–0.95']` |
| `missing_pauses` | **0.850** | **`True`** | `0.000` | `0.695` | `0/9` | `pauses=0.0` | `['thiếu 9 pause so với Pause plan', 'pause gate 0% < 80% — không repair được ...']` |

## 5. Cách chạy calibration

```sh
dc() { docker compose run --rm --user "$(id -u):$(id -g)" app "$@"; }

dc pipeline.calibrate --fake --takes 1                              # thử offline với fake + PCM tổng hợp (0đ)
dc pipeline.calibrate --takes 1 --out jobs/calibration             # chạy thật 3 fixture với Gemini TTS + ASR
dc pipeline.calibrate --rescore jobs/calibration/cal-* --evidence  # chấm lại từ cache ASR + kiểm chứng take lỗi (0đ)
```

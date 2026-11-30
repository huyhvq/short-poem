# 02: CLI xem trước Văn bản đọc — Preset nhịp, Respell, Nhấn

**What to build:** Người dùng xem trước chính xác Văn bản đọc, Pause plan, Thể thơ, số Tiếng, thời lượng và cost ước tính trước khi render — không tốn tiền. Preset nhịp định nghĩa Ngắt/Nghỉ dòng/Nghỉ khổ; Respell chỉ đổi Văn bản đọc; Nhấn có thể override bằng span mà không đổi Văn bản gốc.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Lệnh preview chạy 0đ, không gọi TTS/ASR/text.
- [x] Preset nhịp định nghĩa Ngắt, Nghỉ dòng, Nghỉ khổ cho lục bát, thất ngôn và tự do; đổi preset làm đổi Văn bản đọc và Pause plan.
- [x] Respell chỉ áp lên Văn bản đọc; Văn bản gốc giữ nguyên.
- [x] Nhấn mặc định là Tiếng cuối Dòng; span override thay thế đúng vị trí.
- [x] Số/ngày không viết được thành chữ hiện warning trong preview.
- [x] Provider thiếu angle tags hoặc caps emphasis fail-fast trước khi render.
- [x] Golden test cho lục bát, thất ngôn, tự do, dấu câu, Khổ, Nhấn và Respell.

## Comments

### 2026-11-30 — resolved

Đã hiện thực đủ acceptance criteria.

- **Preset nhịp**: thêm `presets/rhythm.yaml` với preset mặc định `chuan` (giữ nguyên hành vi cũ:
  lục bát 6→(2,4), 8→(4); thất ngôn 7→(2,4); tự do không Ngắt; Ngắt/Nghỉ dòng/Nghỉ khổ =
  0.15/0.35/0.7s) và preset thứ hai `ngat_dai` đổi cả vị trí Ngắt lẫn độ dài nghỉ, nên cùng một
  bài thơ cho Văn bản đọc và Pause plan khác nhau. Bỏ hằng số `CAESURA` /
  `DEFAULT_PAUSE_DURATIONS` khỏi code.
- **`pipeline/rhythm.py`** (mới): `RhythmPreset`, `RhythmBook`, `load_rhythm_preset()`,
  `load_rhythm_book()`; không import `pipeline/config.py`, không cần key/provider. Hỗ trợ khóa
  `"*"` cho tự do và lọc vị trí Ngắt không hợp lệ.
- **`pipeline/normalize.py`**: `normalize(..., rhythm=...)` nhận `RhythmPreset`/dict/tên preset,
  mặc định preset `selected`; thêm `EmphasisSpan` override (span thay mặc định đúng Dòng, xử lý
  dấu câu dính và dấu tiếng Việt) và `original_text` để chứng minh Văn bản gốc không đổi.
  Warning của `spell_numbers()` được giữ trong `NormalizeResult.warnings`.
- **`pipeline/types.py`**: thêm `EmphasisSpan(line_index, syllable_positions)` — `line_index`
  0-based (khớp `PauseEvent`), `syllable_positions` 1-based; thêm `original_text` +
  `emphasis_spans` vào `NormalizeResult`.
- **`pipeline/preview.py`** (mới): CLI `python -m pipeline.preview` in Văn bản gốc, Văn bản đọc,
  Pause plan, Thể thơ, số Tiếng/Dòng, thời lượng, cost ước tính từ `presets/providers.yaml` và
  warnings; `--json` cho cùng dữ liệu. Có `--rhythm-preset`, `--respell SOURCE=TARGET`,
  `--emphasis LINE:SYLLABLE` (1-based), `--no-angle-tags` / `--no-caps-emphasis` fail-fast trước
  khi in preview. Không tạo Provider, không đọc API key, không mở network; pricing thiếu thì hiện
  unknown/0 thay vì fail.
- **Tests**: `tests/test_preview.py` mới (27 test) phủ preset, golden lục bát/thất ngôn/tự do,
  dấu câu, Khổ, Nhấn, Respell, warning, capability fail-fast, zero-network và cost. Toàn bộ suite
  `143 passed`.

### 2026-11-30 — code review follow-up

- **Respell** chạy trước bước **Nhấn** và không phân biệt hoa/thường, nên **Từ** cuối **Dòng**
  (chỗ gieo vần, mặc định được viết HOA) vẫn được thay đúng thay vì bị bỏ qua. Thêm regression
  test `test_respell_matches_line_final_emphasis_word`.
- Toàn bộ suite sau khi tích hợp với ticket 06: **176 passed**.


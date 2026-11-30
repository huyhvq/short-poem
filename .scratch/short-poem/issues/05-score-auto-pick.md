# 05: Score + Auto-pick

**What to build:** Mỗi Take có Score breakdown, Hard-fail và lý do trừ điểm; Auto-pick chọn Take tốt nhất trong các Take không Hard-fail; ngưỡng nằm trong preset, không hardcode.

**Blocked by:** 03 — Job store; 04 — ASR adapter

**Status:** resolved

- [x] Score gồm CER, pause, tempo, pitch, clean, integrity; có tổng 0–1 và breakdown.
- [x] CER so với Văn bản đọc đã bỏ dấu và punctuation; không dùng Bài thơ làm bias/keyterms.
- [x] Hard-fail đúng: CER > 0,08; clip > 0,5%; thiếu ≥2 pause theo Pause plan.
- [x] Tempo trong khoảng 0,38–0,52 giây/Tiếng; F0 theo `f0_band` của Giọng; clean kiểm LUFS, peak, noise floor, clip ratio; integrity kiểm RMS cuối và click đầu.
- [x] Auto-pick là Take Score cao nhất không Hard-fail; nếu không có Take hợp lệ thì giữ best-effort kèm lý do.
- [x] Take `Unscored` không tham gia Auto-pick nhưng vẫn hiện trong manifest.
- [x] Pause repair dùng word timestamps khi <80% boundary đạt ngưỡng; không gọi lại TTS.
- [x] Ngưỡng đọc từ preset; test đủ take nuốt chữ, quá nhanh, thiếu pause và take sạch.

## Comments

**2026-11-29 — audit:** Một phần. Đã có breakdown/hard-fail/auto-pick/unscored và thresholds trong preset. Còn thiếu:
- Pause repair chỉ ghi note, chưa sửa audio bằng word timestamps.
- Khi tất cả Take hard-fail, `auto_pick` trả `None`; chưa có best-effort take kèm lý do.
- Pause structure chỉ tính `nghi_dong`/`nghi_kho`, bỏ qua `ngat` trong Pause plan.
- Click threshold trong integrity còn hardcode, chưa đọc từ preset.

## Answer

**2026-11-30 — fixed:**
- Pause repair thật: `score.repair_take_pauses` dùng word timestamps, chỉ chạy khi pause gate <80%; chèn silence đủ ngưỡng vào PCM (Ngắt 0,15s; Nghỉ dòng/khổ 0,22s), dịch word timestamps phía sau, verify lại gap, cập nhật `duration_s` (cả `takes[].duration_s`) và ghi đè `takeN.wav` + `asr/takeN.json`. Repair chạy trước Hard-fail; sau đó `score_take` tính lại pause gate rồi mới Hard-fail. Log nằm ở `takes[].score.metrics.pause_repair` (kèm `verified`).
- `auto_pick` trả `PickResult`: chọn Take không Hard-fail điểm cao nhất (`auto`); nếu mọi Take Hard-fail thì chọn Take điểm cao nhất (`best_effort`) kèm `selected_reason`. `Unscored` bị loại khỏi chọn nhưng vẫn giữ trong manifest; nếu chỉ có Unscored thì `selected_mode: null` kèm lý do.
- `pause_structure` tính cả `ngat`, map theo `line_index + syllable_position`, dùng ngưỡng riêng `pause.ngat_min_pause_s: 0.15`; `nghi_dong`/`nghi_kho` giữ 0,22s. Fallback đếm (không có word timestamps/không khớp) vẫn dùng 0,22s để không nới lỏng Nghỉ dòng/khổ.
- `integrity.click_limit` đọc trực tiếp từ `presets/score.yaml` và truyền vào `integrity_score`; không còn fallback hardcode trong luồng chấm.
- ADR-0001 ghi rõ repair được ghi đè WAV/word timestamps còn cache giữ PCM gốc; ADR-0002 cập nhật ngưỡng Ngắt 0,15s.
- Test: pause repair tăng gap + cập nhật WAV/word timestamps/duration, best-effort khi mọi Take hard-fail, thiếu 2 Ngắt bị Hard-fail, click limit đọc từ file preset. Toàn bộ 116 test pass.

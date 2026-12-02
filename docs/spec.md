# Spec — short-poem: audio đọc thơ ngắn

## Problem Statement

Người dùng có một **Bài thơ** tiếng Việt 4–8 **Dòng** và muốn có một file audio đọc chậm, trầm, ngắt nghỉ đúng nhịp, có **Dẫn thơ**, nhiều **Take** để chọn, và mix nhạc/reverb kiểu sân khấu — mà không phải chỉnh tay từng dấu pause hay từng file audio.

Các TTS hiện tại thường đọc nhanh, phẳng, không tôn trọng xuống dòng, đôi khi nuốt chữ Hán-Việt; người dùng phải nghe hết, so sánh và cắt ghép thủ công. Pipeline đi qua adapter `TTSProvider`/`ASRProvider`/`TextProvider` để thêm provider mới không phải viết lại; Phase 1 dùng **Gemini direct** (`GEMINI_API_KEY`).

## Solution

Một console local (FastAPI + một trang HTML) và một CLI dùng chung pipeline:

1. Chuẩn hoá **Bài thơ** thành **Pause plan** + **Văn bản đọc** (tất định, không LLM).
2. Sinh **Dẫn thơ** (gợi ý có thể sửa) và TTS bằng cùng **Giọng** / **Style**.
3. Sinh 3 **Take** mặc định qua **Provider** TTS (Gemini direct).
4. Chấm **Score** bằng ASR + metric âm học; **Auto-pick** take tốt nhất; người dùng override.
5. Mix **Preset mix** + nhạc nền + reverb; xuất **Final** WAV/MP3.

Mọi truy cập model đi qua adapter `TTSProvider`, `ASRProvider`, `TextProvider`; đổi **Provider** là đổi config, không đổi pipeline. Cache PCM theo **Take** giúp đổi mix/take không tốn tiền.

## User Stories

1. Là một người dùng, tôi muốn dán một **Bài thơ** 4–8 **Dòng**, để tôi không phải định dạng lại văn bản.
2. Là một người dùng, tôi muốn nhập title/author, để **Dẫn thơ** có thể nhắc đúng tên bài và tác giả.
3. Là một người dùng, tôi muốn xem trước **Văn bản đọc** và **Pause plan** trước khi render, để tôi phát hiện tag/nhấn sai mà không tốn tiền.
4. Là một người dùng, tôi muốn dùng một **Giọng** cho cả **Dẫn thơ** và **Bài thơ**, để audio không bị lệch giọng.
5. Là một người dùng, tôi muốn **Giọng** là nữ Bắc, để hợp với kiểu đọc thơ chậm, trầm.
6. Là một người dùng, tôi muốn audition các giọng ứng viên, để tôi chọn bằng tai.
7. Là một người dùng, tôi muốn một `GEMINI_API_KEY` cho cả TTS/ASR/text, để setup đơn giản.
8. Là một người dùng, tôi muốn đổi **Provider** cho TTS/ASR/text bằng config, để tôi dùng key/chất lượng tôi muốn.
9. Là một người dùng, tôi muốn một **Dẫn thơ** gợi ý có thể sửa, để tôi kiểm soát nội dung được đọc.
10. Là một người dùng, tôi muốn tắt **Dẫn thơ**, để tôi chỉ render bài thơ.
11. Là một người dùng, tôi muốn chọn số **Take** (mặc định 3, tối đa 5), để cân bằng chi phí/chất lượng.
12. Là một người dùng, tôi muốn thấy chi phí ước tính trước khi render, để tôi không tiêu quá dự kiến.
13. Là một người dùng, tôi muốn thấy tiến trình từng stage, để tôi biết job đang làm gì.
14. Là một người dùng, tôi muốn xem từng **Take** với waveform và **Score**, để tôi so sánh.
15. Là một người dùng, tôi muốn thấy lý do trừ điểm (CER, pause, tempo, pitch, clean, integrity), để tôi hiểu vì sao take đó thấp điểm.
16. Là một người dùng, tôi muốn **Auto-pick** take tốt nhất, để tôi chấp nhận mặc định nhanh.
17. Là một người dùng, tôi muốn override **Auto-pick**, để tai tôi là quyết định cuối.
18. Là một người dùng, tôi muốn đổi **Preset mix** và remix miễn phí, để tôi thử âm thanh mà không gọi lại TTS.
19. Là một người dùng, tôi muốn tải WAV/MP3, để tôi dùng audio ở nơi khác.
20. Là một người dùng, tôi muốn **Final** đạt −14 LUFS / −1 dBTP, để sẵn sàng đăng nền tảng xã hội.
21. Là một người dùng, tôi muốn nhạc nền tự nhỏ khi có giọng và có reverb, để lời thơ vẫn rõ.
22. Là một người dùng, tôi muốn lỗi rõ ràng nếu file nhạc mặc định không tồn tại, để tôi sửa ngay.
23. Là một người dùng, tôi muốn một **Preset mix** không nhạc/không reverb, để tôi xuất bản khô.
24. Là một người dùng, tôi muốn **Dẫn thơ** lỗi thì job `failed` nhưng giữ các **Take** của bài thơ, để tôi chỉ retry intro.
25. Là một người dùng, tôi muốn ASR lỗi thì **Take** thành **Unscored** chứ không fail job, để tôi vẫn nghe và chọn được.
26. Là một người dùng, tôi muốn **Take** **Hard-fail** vẫn hiện kèm lý do, để tôi quyết định render thêm.
27. Là một người dùng, tôi muốn "render thêm take" nối vào cùng **Job**, để tôi không làm lại phần đã thành công.
28. Là một người dùng, tôi muốn lỗi transient (429/5xx/timeout) tự retry, để job không chết vì lỗi tạm thời.
29. Là một người dùng, tôi muốn không tự động tiêu thêm tiền ngoài số **Take** đã yêu cầu, để tôi giữ kiểm soát.
30. Là một người dùng, tôi muốn danh sách "Render gần đây", để tôi mở lại **Job** cũ.
31. Là một người dùng, tôi muốn cache được tái sử dụng khi đổi mix/take, để rerun miễn phí.
32. Là một người dùng, tôi muốn một CLI cho M1, để tôi test pipeline trước khi làm UI.
33. Là một người dùng, tôi muốn công cụ local, không auth, để tôi chạy trên máy mình.
34. Là một người dùng, tôi muốn app chạy với Python 3.14 + ffmpeg, để setup đơn giản.
35. Là một người dùng, tôi muốn kiểm tra capability của **Provider** trước khi normalize, để tag/nhấn không bị bỏ qua âm thầm.
36. Là một người dùng, tôi muốn fallback synth từng **Dòng** nếu provider không hỗ trợ tag, để vẫn dùng được provider khác.
37. Là một người dùng, tôi muốn hook **Respell**, để sửa tên riêng bị đọc sai mà không đổi **Văn bản gốc**.
38. Là một người dùng, tôi muốn thấy chi phí từng **Job**, để tôi biết một lần render tốn bao nhiêu.
39. Là một người dùng, tôi muốn app xử lý lục bát, thất ngôn và tự do, để tôi dùng được nhiều thể thơ.
40. Là một người dùng, tôi muốn app tự nhận **Thể thơ** từ số **Tiếng**, để tôi không phải chọn form.

## Implementation Decisions

### Runtime và kiến trúc

- Python 3.14, FastAPI, Uvicorn, `asyncio.Queue` + worker trong process; không Redis/Celery.
- Một console local, một người dùng; không auth, không multi-tenant, không cloud deploy.
- Pipeline dùng chung cho CLI (M1) và HTTP API.
- Mọi stage nặng chạy trong worker; API chỉ tạo **Job**, đọc manifest và stream SSE.
- `ffmpeg`/`ffprobe` là dependency hệ thống; app fail-fast với thông báo rõ nếu thiếu.
- `numpy` cho F0/acoustic metrics; không dùng librosa.

### Provider adapters

- Ba interface nhỏ: `TTSProvider`, `ASRProvider`, `TextProvider`. Pipeline nhận instance qua registry, không import SDK trực tiếp.
- Mỗi adapter trả về cùng một kiểu kết quả: audio/transcript/text, format, sample rate, cost, provider request id, raw metadata.
- Capability contract tối thiểu:
  - TTS: `supports_angle_tags`, `supports_caps_emphasis`, `supports_style`, `supports_voice_catalog`, `output_formats`, `sample_rates`, `max_prompt_tokens`, `pricing`.
  - ASR: `supports_word_timestamps`, `languages`, `pricing`.
  - Text: `pricing`, `max_output_tokens`.
- Config chọn provider theo stage: `TTS_PROVIDER`, `ASR_PROVIDER`, `TEXT_PROVIDER`; mỗi stage có `*_MODEL` và `*_VOICE` riêng.
- Phase 1 chỉ có một profile: **Gemini direct** — TTS `gemini-3.8-flash-tts`; ASR `gemini-3.5-transcribe`; text `gemini-3.5-flash-lite`.
- Nếu `GEMINI_API_KEY` thiếu, fail-fast với thông báo path/key cần set; không fallback im lặng.
- Gemini direct TTS dùng **Interactions API** `POST /v1beta/interactions`: `response_format={"type":"audio"}`, `speech_metadata.style` trong `annotations`, `speech_config[].voice`; unary trả WAV 24 kHz mono 16-bit, chọn được `sample_rate` 24/16/8 kHz.
- Gemini direct ASR dùng `gemini-3.5-transcribe`: `language_codes=["vi-VN"]`, `timestamp_granularities=["word"]`, verbatim mode; không có `verbose_json` hay `language=vi`.
- Phase 1 chỉ dùng TTS provider có `supports_angle_tags` và `supports_caps_emphasis` (Gemini direct). Provider khác cần capability profile riêng và nằm ngoài scope Phase 1.
- `voices.yaml` gắn `provider`, `model`, `voice_id`, `label`, `gender`, `pitch`, `f0_band`, `notes`. Phase 1 có đúng một **Giọng** nữ Bắc; danh sách ứng viên chỉ dùng để audition.
- Audition lọc `GET /v1beta/voices?language_code=vi-VN` theo `gender=female`, `pitch=low` (verified 2026-11-29: catalog `vi-VN` không có `persona=Narrator` — query đó trả 0; filter nữ+trầm trả 5 ứng viên). Nếu không có giọng phù hợp, tạo một voice `voice_...` cố định qua Voice design và ghi ID vào `voices.yaml`.
- OpenRouter đã khảo sát và loại; xem `docs/research/openrouter-audio-api.md` (không áp dụng từ 2026-11-29).

### Normalize

- Input: **Văn bản gốc**, title, author, capability của TTS provider.
- Output: **Văn bản đọc**, **Pause plan**, emphasis spans, line/stanza map, **Thể thơ**, số **Tiếng**, estimated duration, required capabilities.
- Chuẩn hoá NFC, gộp whitespace, bỏ khoảng trắng thừa; **không** tự thêm `.`/`?`/`!` vào cuối mỗi **Dòng**.
- Giữ dấu câu người dùng; `<short pause>` cuối **Dòng**; `<long pause>` cuối **Khổ**; chỉ thêm dấu kết bài ở **Dòng** cuối nếu người dùng chưa viết.
- Nhận **Thể thơ** từ số **Tiếng**: lục bát (6–8 xen kẽ), thất ngôn (7), tự do.
- **Ngắt** theo **Preset nhịp**: lục bát 6 → 2/2/2, 8 → 4/4; thất ngôn 7 → 2/2/3; tự do theo preset.
- **Nhấn** mặc định là **Tiếng** cuối mỗi **Dòng** (vị trí gieo vần), viết HOA trong **Văn bản đọc**; người dùng override bằng span.
- **Respell** chạy sau normalize, chỉ đổi **Văn bản đọc**, không đổi **Văn bản gốc**; file map rỗng ở Phase 1.
- `spell_numbers()` tất định (0–99, năm, ngày tháng) chạy trước TTS; những gì không xử lý được đánh dấu trong preview để người dùng viết ra chữ. Gemini API không có param `text_normalization`.
- Không đặt style khác nhau cho từng **Dòng** trong Phase 1.
- Fallback synth từng **Dòng** nằm ngoài Phase 1: Gemini direct có tag, và capability thiếu thì fail-fast, không degrade.

### Dẫn thơ

- **Dẫn thơ** mặc định bật; có checkbox tắt.
- Không tự sinh im lặng: người dùng bấm "Gợi ý"; text model trả draft vào textarea; render dùng đúng nội dung textarea.
- Prompt: khoảng 30–50 chữ/tiếng (trần validate 60 từ), 1–3 câu, thoát ý tự nhiên theo title/author/**Bài thơ**, không bịa tiểu sử, không sáo rỗng.
- **Dẫn thơ** là một lời gọi TTS riêng, cùng **Giọng** và **Style** với bài thơ; ghép với bài thơ bằng 0,9 giây im lặng.
- **Dẫn thơ** lỗi → **Job** `failed`, nhưng các **Take** đã sinh vẫn được giữ; UI cho retry intro rồi resume mix.
- Nếu **Dẫn thơ** tắt, job không cần intro call và không có điều kiện fail intro.

### Takes và cache

- Default 3 **Take**, cap 5; người dùng chọn trong khoảng này.
- Mỗi **Take** là một lần sinh bất biến; `take_id` = hash(provider, model, voice, style, **Văn bản đọc**, provider options, take index, run nonce).
- `run_nonce` mới mỗi lần render; "render lại" tạo candidate mới; đổi take/mix đọc cache.
- Cache lưu PCM canonical 24 kHz mono; WAV/MP3 chỉ là export.
- Cache không evict ở MVP; có lệnh dọn tay sau.
- Mỗi **Take** lưu request metadata, audio, ASR transcript (text/words/request id/cost), `asr_status` (`ok`/`unscored`/`error`), `asr_cost_usd`, `asr_attempt_cost_usd` và score để không chấm lại.
- Đổi **Provider**/model tạo namespace cache mới; không tái sử dụng audio của provider khác.

### Score

- ASR-CER so với **Văn bản đọc**, không so với **Văn bản gốc**; bỏ dấu, lowercase, bỏ punctuation trước khi so.
- Không dùng chính **Bài thơ** làm bias/keyterms cho ASR khi chấm CER, để không che lỗi nuốt chữ.
- Cấu trúc pause so với **Pause plan**, không so với số **Dòng**; **Ngắt** trong Dòng cần ≥ 0,15 giây, **Nghỉ dòng**/**Nghỉ khổ** cần ≥ 0,22 giây.
- Tempo: tổng giây / tổng **Tiếng** trong khoảng 0,38–0,52; ngoài khoảng bị trừ điểm.
- F0 median theo `f0_band` của **Giọng**; phạt F0 std cao kiểu lên bổng.
- Clean: LUFS, peak, noise floor, clip ratio.
- Integrity: RMS cuối, click đầu, đuôi lửng.
- Hard-fail: CER > 0,08; clip > 0,5%; thiếu ≥2 pause theo plan.
- ASR lỗi → **Take** **Unscored**, không fail **Job**.
- **Auto-pick** = **Score** cao nhất trong các take không **Hard-fail**; người dùng override 1 click. Nếu mọi take đều **Hard-fail**, chọn take điểm cao nhất làm **best-effort** kèm lý do (`selected_mode: best_effort`).
- Score breakdown và lý do trừ điểm hiện trong UI và manifest.
- Word timestamps của ASR dùng cho pause repair khi gate <80% boundary đạt ngưỡng hoặc số pause thiếu đạt ngưỡng Hard-fail (>=2) (0,22 giây cho Nghỉ dòng/Nghỉ khổ, 0,15 giây cho Ngắt); repair chèn silence vào PCM, dịch word timestamps, cập nhật duration rồi mới tính lại pause gate/Hard-fail; không gọi lại TTS.

### Mix

- `MUSIC_PATH` là config, default `music/default.m4a`; người dùng đổi ext thì sửa biến, không sửa logic.
- Nếu **Preset mix** cần nhạc (`music_db != null`) mà file không tồn tại → fail **Job** với đường dẫn mong đợi; không fallback im lặng.
- **Preset mix** `san_khau_kho` có `music_db: null` → không cần file nhạc.
- `MUSIC_PATH` được kiểm tra lúc render; `/api/health` báo `music_ready` để UI hiện banner sớm.
- Graph ffmpeg: highpass voice → loudnorm tạm → resample + `asplit` → room reverb (`afir`, chỉ trên voice) → music volume/fade → sidechaincompress (music là main, voice là sidechain) → amix normalize=0 → master loudnorm → limiter → fade out.
- Master target −14 LUFS / −1 dBTP; các preset có thể có offset nhỏ nhưng không phá target.
- Reverb dùng `afir` + room impulse response tổng hợp (stereo, có damping tần số cao) thay cho `aecho` để tránh slapback echo và biến dạng comb-filter trên giọng đọc.
- Export WAV 48 kHz stereo + MP3 320 kbps; giữ bản khô `san_khau_kho` để dựng video sau.
- Không bundle nhạc; repo chỉ có README hướng dẫn thay file.

### API và UI

- `POST /api/render` nhận poem, title, author, voice, style, preset nhịp, preset mix, takes, intro, music.
- `GET /api/jobs/{id}` trả manifest: state, takes, scores, selected take, final URLs, cost, errors.
- `GET /api/jobs/{id}/events` là SSE: `{stage, status, done, total, msg, cost_usd, error}`.
- `POST /api/jobs/{id}/select` nhận take + mix preset → remix từ cache.
- `POST /api/jobs/{id}/normalize-preview` trả **Văn bản đọc** + **Pause plan** + estimated cost, 0đ.
- `POST /api/jobs/{id}/intro/suggest` trả draft **Dẫn thơ**.
- `POST /api/jobs/{id}/intro/retry` retry intro rồi resume mix.
- `POST /api/jobs/{id}/takes` append thêm take vào job hiện tại.
- `GET /api/jobs` trả danh sách render gần đây từ manifest.
- `GET /api/presets` trả preset nhịp, preset mix, voices, provider capabilities.
- `GET /api/health` trả trạng thái ffmpeg, music, provider keys.
- **Job** state: `queued/running/partial/done/failed`.
- UI 3 cột: trái input + preview + cost; giữa grid take + waveform + score + lý do; phải player final + download + log lỗi + recent.
- Waveform dùng Web Audio `decodeAudioData` + canvas; không thêm chart library.
- Không có auth; chỉ bind localhost mặc định.

### Failure và retry

- Transient (429, 500/502/503/504, timeout): retry tối đa 2 lần, chỉ stage đó; 429 đọc `retryDelay` trong body và clamp 1–8 giây.
- `TTS_CONCURRENCY` mặc định 2: tối đa 2 lời gọi TTS song song qua semaphore cố định, không adaptive.
- 429 do quota ngày (`per day`/`quota_exceeded`, hoặc `retryDelay` > 8 giây): **fail-fast**, không retry; báo thời gian chờ và gợi ý bật billing. Chỉ retry 429 ngắn (`retryDelay` ≤ 8 giây). Free Tier TTS hiện giới hạn **10 request/ngày** (verified 2026-11-29) — đủ cho ~1 lần render 5 take; audition nhiều voice sẽ đốt hết quota.
- 402/403/404: fail-fast, không retry; báo lỗi cấu hình/billing/key. Gemini không trả 401; key sai rơi vào 403.
- 400: fail-fast, báo request không hợp lệ.
- Gemini không cam kết "lỗi không bill"; mọi attempt ghi vào cost log, kể cả attempt fail (dựa trên `usageMetadata` khi có).
- **Take** **Hard-fail** không auto-retry; người dùng bấm render thêm.
- **Dẫn thơ** lỗi → **Job** `failed`, giữ takes, cho retry intro.
- ASR lỗi → **Unscored**, không fail **Job**.
- Tất cả **Take** hard-fail → UI hiện best-effort + lý do + nút render thêm.
- Không auto-heal/auto-spend.
- Mix lỗi → **Job** `partial` hoặc `failed` tùy stage; giữ takes; sửa preset/file rồi remix miễn phí.

### Storage và config

- Mỗi **Job** có thư mục riêng: manifest, speech text, pause plan, intro audio, takes, ASR, scores, final, cost log.
- Manifest là source of truth; UI và CLI đọc manifest, không cần DB.
- Cache là content-addressed theo `take_id`; PCM canonical.
- `.env` chứa `GEMINI_API_KEY`, provider/model/voice config, `MUSIC_PATH`, `TAKES_DEFAULT`, `TAKES_MAX`, `TTS_CONCURRENCY`, `TTS_STYLE`.
- Không commit key; `.env.example` chỉ có placeholder.
- Python 3.14 + venv; ffmpeg cài hệ thống; repo tên `short-poem`.

### Cost meter

- Gemini trả `usageMetadata` (token), không trả USD; cost = usage × bảng giá trong `presets/providers.yaml`, `source: "estimated-from-usage"`.
- Bảng giá: TTS `gemini-3.8-flash-tts` audio output = 25 token/giây audio (verified); text `gemini-3.5-flash-lite` $0,30/$2,50; ASR `gemini-3.5-transcribe` $0,003/phút. Giá promo TTS áp đến 31/12/2026.
- Mọi attempt (kể cả fail) ghi vào cost log.
- Lưu cost từng **Take**, intro, ASR, text vào manifest.
- Hiện estimated cost trước render và actual cost sau render.
- Không tự retry làm tăng cost ngoài số take đã yêu cầu.

### Calibration

- Cần 3 fixture: 1 lục bát, 1 thất ngôn, 1 tự do; 4–8 **Dòng**, text biết trước.
- Fixture #1 đã có: “Mưa xuân” — Nguyễn Bính, 4 **Dòng** × 7 **Tiếng** (thất ngôn tứ tuyệt).
- Còn thiếu lục bát và tự do; có thể dùng public-domain (Truyện Kiều) + bài của người dùng.
- M2 dùng fixture để test score; M5 dùng để chốt ngưỡng CER/tempo/F0/pause.
- Thresholds nằm trong preset score, không hardcode.
- ASR cố định `gemini-3.5-transcribe`; ngưỡng CER chỉ hiệu chuẩn trên đúng model này, không có provider trôi.

### Definition of done — Gemini direct

- `audition.py` đã chốt đúng một **Giọng** nữ Bắc, ghi `voice_id` + `f0_band` vào `voices.yaml`.
- M1 render trọn một bài lục bát 4–8 **Dòng** chỉ với `GEMINI_API_KEY`.
- Tag `<short pause>` / `<long pause>` không bị đọc thành tiếng: ASR lại không thấy chữ "short pause" trong transcript.
- `speech_metadata.style` nghe rõ chậm/trầm; so sánh A/B có khác biệt.
- WAV trả về đúng 24 kHz mono 16-bit (`ffprobe`).
- `manifest.json` có cost từng **Take** với `source: "estimated-from-usage"`.

## Testing Decisions

- Test tốt chỉ kiểm tra external behavior: input → output quan sát được, không assert implementation detail.
- Seam chính: **provider boundary**. Pipeline nhận `TTSProvider`/`ASRProvider`/`TextProvider`; test inject fake provider, không gọi mạng.
- Seam phụ: `normalize` và `score` là pure function; test golden input → output. Đây là pure function, không phải mock seam.
- Mix test là integration với ffmpeg trên tone ngắn; assert duration, loudness trong tolerance, ducking (music giảm khi voice có), fade.
- API test dùng FastAPI TestClient + fake provider; assert render → SSE → select → remix → download, job states, lỗi.
- CLI test cho M1 dùng fake provider; assert take files, speech text, manifest, cost.
- Provider adapter contract test: cùng một fixture chạy qua adapter với HTTP mocked (`respx`/`httpx.MockTransport`), assert request shape và parse response; không dùng key thật trong CI.
- Audio assertions dùng tolerance (LUFS ±1, duration ±0,2 giây, F0 ±10 Hz), không so byte-exact.
- Normalize golden cases: lục bát 6-8, thất ngôn 7, tự do, dấu câu, **Nhấn** cuối **Dòng**, **Respell**, **Khổ**.
- Score cases: take nuốt chữ (CER cao), take quá nhanh, take thiếu pause, take sạch; assert hard-fail/breakdown.
- Không test live Gemini trong CI; có smoke script chạy tay khi có key.
- Prior art: greenfield; dùng `pytest`, `pytest-asyncio`, `tmp_path`, `respx`/`httpx.MockTransport`, ffmpeg CLI.

## Out of Scope

- Video dọc 1080×1920 (M6).
- Nhiều **Giọng**, giọng nam, giọng Trung/Nam; Voice design ngoài việc tạo đúng một giọng Phase 1.
- Thơ không phải tiếng Việt; thơ dài/sách nói/podcast.
- SaaS multi-user, auth, cloud deploy, mobile app.
- Mastering chuyên nghiệp/DAW.
- Thư viện nhạc/upload nhạc; chỉ một file default.
- Auto-heal/auto-render lại take hard-fail.
- LLM chấm cảm xúc.
- SSML/phoneme/lexicon; Gemini TTS không hỗ trợ.
- Ngâm/lyrics/thơ hát.
- Real-time streaming playback.
- Các TTS provider không hỗ trợ angle tags/caps emphasis (Seed-TTS, ElevenLabs, v.v.) cho đến khi có capability profile.
- Lịch sử dạng database/thư viện riêng; chỉ manifest + recent list.

## Further Notes

- **Issue tracker**: local markdown dưới `.scratch/` — xem `docs/agents/issue-tracker.md`.
- **Gemini direct facts** (verified 2026-11-29, xem `docs/research/gemini-direct-api.md`): TTS qua `POST /v1beta/interactions`; WAV 24 kHz mono 16-bit; input 8.192 / output 16.384 token; một `GEMINI_API_KEY` đủ cho cả TTS/ASR/text; 429 trả `retryDelay` trong body, không có header `Retry-After`.
- **Voice risk**: `GET /v1beta/voices?language_code=vi-VN&gender=female&pitch=low` trả 5 ứng viên (verified 2026-11-29); `persona=Narrator` trả 0 vì persona thật là "High-Trust Advisor…". Region/accent ghi `VN`/`Vietnamese`, không có nhãn Bắc/Nam → phải nghe để chốt (ADR-0004).
- **Seed-TTS 3.0** có 502 voices, trong đó có tên Việt (`phuong`, `linh`, `hong`, `khanh`); chưa có capability profile — ngoài scope Phase 1.
- **Cost**: 3–5 take + intro + ASR khoảng 0,03–0,05 USD ở giá promo; audio output = 25 token/giây (verified). Từ 1/1/2027 giá TTS gần gấp đôi.
- **Calibration**: mới có 1/3 bài; cần thêm lục bát + tự do trước M2/M5.
- **Quyết định**: Gemini direct là nguồn duy nhất Phase 1 (ADR-0009); OpenRouter đã khảo sát và loại.
- **Đã trả lời một phần (2026-11-29)**: có 5 giọng nữ/trầm `vi-VN` sẵn có; còn chờ người dùng nghe `audition/*.wav` chốt `voice_id` + `f0_band`. Voice design chỉ là fallback.

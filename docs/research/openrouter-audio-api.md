# OpenRouter Audio API — fact check cho adapter TTS/ASR

> ⚠️ **Không áp dụng** — project chuyển sang Gemini direct từ 2026-11-29 (ADR-0009). Giữ file này làm tư liệu quyết định.

> Ngày kiểm: **2026-11-29** · Phạm vi: `POST /api/v1/audio/speech`, `POST /api/v1/audio/transcriptions`, model catalog, lỗi, giới hạn.
> Mọi kết luận dưới đây chỉ dựa trên **nguồn sơ cấp**: docs OpenRouter, OpenAPI spec của OpenRouter, API catalog công khai (`/api/v1/...`), docs Google Gemini TTS và docs ElevenLabs. Không suy đoán khi docs im lặng.

## TL;DR

- **Có** endpoint TTS `POST /api/v1/audio/speech`, schema OpenAI-compatible + vài field riêng (`output_delivery`, `input_references`, `provider.options`).
- Slug **`google/gemini-3.8-flash-tts` tồn tại đúng nguyên văn** (không `-preview`, không `-lite`; Lite là slug riêng).
- `instructions` **được forward** tới Gemini dưới dạng `speech_metadata.style` — có docs nói rõ.
- Tag `<short pause>` / `<long pause>` / `<breath>` là cú pháp **của Gemini**, và `input` được đọc verbatim; nhưng OpenRouter **không có câu nào cam kết không sửa tag** → coi là verified gián tiếp, phải test.
- Gemini qua OpenRouter chỉ nhận **`pcm` hoặc `wav`**; `mp3` trả 400. `wav` = 24 kHz mono 16-bit.
- Response TTS **không có usage/cost trong body**; chỉ có header `X-Generation-Id`, rồi gọi `GET /api/v1/generation?id=...` để lấy `total_cost`.
- Voice catalog có endpoint công khai `GET /api/v1/audio/speech/models`; Gemini chỉ công bố **30 prebuilt voice**, **không có `vi-VN`, không có `voice_...`**. Muốn giọng `vi-VN` qua OpenRouter phải dùng model khác (MAI-Voice-2.1 có `vi-VN-*`, ElevenLabs Flash v2.5 có tiếng Việt) hoặc chuyển sang Gemini direct.
- ASR `POST /api/v1/audio/transcriptions` tồn tại; `openai/whisper-large-v3` có; `language=vi`, `verbose_json`, `timestamp_granularities=["word"]` là tham số hợp lệ **ở tầng API**, nhưng docs nói rõ các field này *"when the routed provider supports them"* → support theo provider là **UNVERIFIED**.
- Không có tài liệu nào về **timeout tối đa cho TTS 70–120 giây**. Đây là rủi ro lớn nhất.

## Bảng tổng hợp

| # | Câu hỏi | Kết luận ngắn | Trạng thái |
|---|---|---|---|
| 1 | Endpoint & schema TTS | `POST /api/v1/audio/speech`; required `model` + `input`; optional `voice`, `instructions`, `response_format`, `speed`, `output_delivery`, `input_references`, `provider`, `user`, `session_id`, `trace` | **VERIFIED** |
| 2 | Slug Gemini 3.8 TTS | `google/gemini-3.8-flash-tts` tồn tại; Lite là `google/gemini-3.8-flash-lite-tts`; preview cũ là `google/gemini-3.1-flash-tts-preview` | **VERIFIED** |
| 3 | `instructions` có tới Gemini? | Có, map thành `speech_metadata.style`; docs nói rõ. Hiệu quả nghe được thì chưa | **VERIFIED** (forward) / UNVERIFIED (chất lượng) |
| 4 | Tag `<...>` và viết HOA | Tag là cú pháp Gemini hợp lệ, `input` đọc verbatim, HOA để nhấn có tác dụng; OpenRouter không parse tag. Nhưng không có câu "không rewrite input" | **VERIFIED gián tiếp** |
| 5 | `response_format` cho Gemini | Chỉ `pcm`, `wav`; `wav` = 24 kHz mono 16-bit; `mp3` → 400; PCM là 16-bit LE, sample rate không ghi rõ | **VERIFIED** (trừ PCM sample rate) |
| 6 | Usage/cost của TTS | Không có trong body; có `X-Generation-Id`; `GET /api/v1/generation` trả `total_cost`, `usage`, `api_type: "tts"` | **VERIFIED** |
| 7 | Voice catalog | `GET /api/v1/audio/speech/models` (+ `/{author}/{slug}`), công khai; Gemini = 30 voice; không có `vi-VN`/`voice_...` | **VERIFIED** (catalog) / UNVERIFIED (`voice_...` passthrough) |
| 8 | ASR & whisper-large-v3 | Endpoint + model có; `language=vi`, `verbose_json`, word timestamps là param hợp lệ; `usage.cost` có | **VERIFIED** (API) / UNVERIFIED (theo provider) |
| 9 | Lỗi, Retry-After, billing, timeout | 400/401/402/403/404/413/429/500/502/503/524/529; 429 "may include" `Retry-After`; 502 không bill; timeout TTS không có docs | **VERIFIED** (mã lỗi) / **KHÔNG TÌM THẤY** (timeout) |
| 10 | Giới hạn input/output/rate limit | Gemini: 8.192 prompt token, 16.384 output token; rate limit free chỉ áp cho model `:free`; TTS catalog toàn model trả phí | **VERIFIED** |

---

## 1. Endpoint và schema `POST /api/v1/audio/speech`

**VERIFIED.**

Docs: <https://openrouter.ai/docs/guides/overview/multimodal/tts.md>

> "OpenRouter supports text-to-speech (TTS) via a dedicated `/api/v1/audio/speech` endpoint that is compatible with the OpenAI Audio Speech API."

Schema chính thức từ OpenAPI (`post /audio/speech`, <https://openrouter.ai/docs/api/api-reference/tts/create-speech>):

- **Bắt buộc:** `model`, `input`.
- `input`: `string` **hoặc** array các turn `{text, voice?, instructions?}` (multi-speaker).
- `voice`: string, required tuỳ provider.
- `instructions`: string — *"Delivery instructions for the whole request... Supported by OpenAI gpt-4o-mini-tts, Gemini TTS, and Fish Audio models. Ignored by other providers."*
- `response_format`: enum `mp3 | pcm | wav`, **default `pcm`**.
- `speed`: number (double), không bắt buộc; model không hỗ trợ thì ignore hoặc 400 nếu khác default.
- `output_delivery`: `stream` (default) | `url` → trả JSON `{url, expires_at, media_type}` thay vì bytes.
- `input_references`: array (voice cloning / voice design).
- `provider`: object gồm `order`, `only`, `ignore`, `allow_fallbacks`, `zdr`, `data_collection`, `options` (key theo provider slug, ví dụ `google-ai-studio`).
- `user`, `session_id` (max 256), `trace`.

Không có `language`, không có `text`, không có `ssml`, không có `duration`, không có `max_tokens` cho endpoint này.

**Lưu ý:** `speed` **không** nằm trong `supported_parameters` của Gemini 3.8 Flash TTS → đừng gửi, hoặc gửi `1.0`.

## 2. Model slug Gemini TTS và các model có tiếng Việt

**VERIFIED** (slug). Nguồn: `GET https://openrouter.ai/api/v1/audio/speech/models/google/gemini-3.8-flash-tts` (catalog công khai, gọi không cần key):

```json
{"id":"google/gemini-3.8-flash-tts","name":"Google: Gemini 3.8 Flash TTS",
 "output_modalities":[{"type":"speech","supported_parameters":{
   "voice":{"type":"enum","values":["Zephyr","Puck","Charon","Kore", "...","Sulafat"]},
   "response_format":{"type":"enum","values":["pcm","wav"]},
   "instructions":{"type":"unknown"}}}]}
```

Các slug liên quan có thật trong catalog (39 model TTS):

| Slug | Ghi chú |
|---|---|
| `google/gemini-3.8-flash-tts` | bản đầy đủ, $0.50/M token in · $9/M token out |
| `google/gemini-3.8-flash-lite-tts` | Lite, $0.50/M in · $6/M out |
| `google/gemini-3.1-flash-tts-preview` | bản preview cũ |
| `google/gemini-2.5-pro-tts`, `google/gemini-2.5-flash-tts` | thế hệ 2.5 |

Không có slug `google/gemini-3.8-flash-tts-preview`.

**Tiếng Việt:**

- **Gemini 3.8 Flash + Flash-Lite: có.** Docs Google ghi bảng ngôn ngữ: `Vietnamese | ✔️ | ✔️`, và *"The TTS models detect the input language automatically."* → <https://ai.google.dev/gemini-api/docs/speech-generation#languages>
- **`microsoft/mai-voice-2.1` và `microsoft/mai-voice-2.1-flash`: có voice `vi-VN` tường minh.** Catalog trả về:
  `"vi-VN-Grant:MAI-Voice-2.1"`, `"vi-VN-Harper:MAI-Voice-2.1"` (và bản `-Flash`). Đây là lựa chọn duy nhất trong catalog có **voice ID gắn locale `vi-VN`**.
- **ElevenLabs:** `elevenlabs/eleven-flash-v2.5` và `elevenlabs/eleven-turbo-v2.5` hỗ trợ 32 ngôn ngữ, trong đó có `vi` — ElevenLabs docs: *"All `eleven_multilingual_v2` languages plus: `hu`, `no`, `vi`"*. `eleven-v3`, `eleven-v3-conversational` (70+), `eleven-v4`, `eleven-v4-turbo` (90+) cũng có Vietnamese.
- **Cảnh báo:** `elevenlabs/eleven-multilingual-v2` **KHÔNG** có tiếng Việt. Danh sách 29 ngôn ngữ của model này không gồm `vi` → đừng chọn theo tên "multilingual".
- `fish-audio/s1`, `s2-pro`, `s2.1-pro`: docs chỉ nói "multilingual", **không liệt kê tiếng Việt** → **UNVERIFIED**.
- Các model khác (Qwen, Speechify, Deepgram Aura-2, Kokoro, Grok Voice...) không có bằng chứng hỗ trợ `vi` trong catalog/docs.

## 3. `instructions` có được forward tới Gemini không?

**VERIFIED — có, và có docs nói rõ cơ chế.**

Docs TTS, mục **Google (Gemini TTS)**:

> "Gemini 3.8 TTS models read `input` verbatim, so delivery directions written into the text may be spoken aloud. Use the top-level `instructions` parameter instead, or the per-turn `instructions` for multi-speaker input. **OpenRouter sends it as `speech_metadata.style` on the input text part of the upstream request.** Any other `speech_metadata` fields can be passed in provider options and are merged onto the same text part. All remaining provider options are forwarded as generation config."

Điều này khớp với Google docs: `speech_metadata.style` là nơi đặt emotion/prosody/pacing.

**Chưa verified:** `instructions` có *thực sự* làm giọng đọc chậm/trầm/trang trọng đúng ý không. Đó là chất lượng model + prompt, phải nghe thử.

**Hệ quả:** đừng nhét style prose vào `input` (kiểu "read this slowly and solemnly") — docs cảnh báo model có thể **đọc to** câu đó. Chỉ dùng `instructions`.

## 4. Tag `<short pause>`, `<long pause>`, `<breath>` và viết HOA

**VERIFIED gián tiếp.** Hai mảnh bằng chứng:

1. **Google docs** (nguồn sở hữu cú pháp) xác nhận tag là hợp lệ và HOA có tác dụng:
   > "Place momentary non-speech vocal bursts, breaths, or pauses directly inside the transcript using angle brackets (for example, `\"Wait... <short pause> did you hear that? <sigh>\"`...)"
   > Danh sách tag có `<breath>`, `<sigh>`, `<short pause>`, `<long pause>`, `<laugh>`, `<cough>`...
   > "If your transcript is in a non-English language, **continue to use English inline tags** for best results."
   > "**Capitalize specific words** in the transcript, combined with punctuation and inline vocal tags, to place natural vocal stress on key words: `This is a VERY important point!`"

2. **OpenRouter docs** nói `input` được gửi làm text part và đọc verbatim; OpenRouter chỉ can thiệp bằng cách thêm `speech_metadata.style` từ `instructions` (Gemini), hoặc thêm text/`<|speaker:N|>` (Fish Audio). Không có mô tả nào cho việc OpenRouter parse/strip tag của Gemini.

**Phần chưa có câu trả lời chắc chắn:** không có câu văn nào kiểu "OpenRouter forwards `input` byte-for-byte". Vì vậy adapter nên coi đây là capability cần **test bằng key thật** (xem câu hỏi cuối bài). Rủi ro thấp nhưng không bằng 0.

**Lưu ý thực chiến:** `<long pause>` có trong danh sách tag của Google, nhưng không có docs nào định nghĩa độ dài (ms) của `short`/`long`. Muốn pause đúng nhịp thơ, vẫn phải đo bằng `silencedetect` và có thể phải chèn im lặng bằng ffmpeg thay vì tin tag.

## 5. `response_format`, sample rate, encoding

**VERIFIED.**

- Catalog của Gemini: `response_format: ["pcm", "wav"]`.
- Docs TTS:
  > "`wav` is supported only by Gemini TTS (24 kHz mono, up to 32 MiB of audio); other models return a 400 for it. HeyGen Voice and Gemini TTS don't support `mp3` and return a 400 for it."
- OpenAPI response 200:
  > "Raw audio bytestream. Content-Type varies by requested format (`audio/mpeg` for mp3, `audio/pcm` for pcm — **16-bit little-endian**)."
- Google docs:
  > "**Unary requests (`stream=False`):** Return complete **WAV (`audio/wav`)** audio with a RIFF header (**24 kHz, mono, 16-bit signed little-endian PCM**)."
  > "**Streaming requests:** ... headerless raw Linear PCM (`audio/l16`) chunks (**24 kHz, mono, 16-bit**...)."

**Chưa rõ:** OpenRouter trả `pcm` cho Gemini ở sample rate nào. Docs OpenRouter chỉ ghi "16-bit little-endian", không ghi 24 kHz. Nhiều khả năng 24 kHz (khớp upstream), nhưng **phải `ffprobe`/đếm byte/giây để xác nhận**. Vì vậy adapter nên mặc định **`wav`** (có header, tự mô tả), rồi convert sang PCM nội bộ bằng ffmpeg.

## 6. Response có usage/cost không?

**VERIFIED: không có trong body. Có cơ chế lấy cost qua generation ID.**

- Response mặc định là **raw audio bytes**, không phải JSON. Docs liệt kê đúng 2 header:
  > "`Content-Type` ... `X-Generation-Id` — The unique generation ID for the request, useful for tracking and debugging."
- Không có `usage`, không có `cost`, không có header `X-Cost`.
- Cách lấy cost thật:
  1. Đọc `X-Generation-Id` từ response TTS.
  2. `GET https://openrouter.ai/api/v1/generation?id=<id>`.
  3. Response có `data.total_cost` (USD), `data.usage`, `data.api_type` (`"tts"` nằm trong enum), `data.provider_name`, `data.generation_time`.

OpenAPI generation: `api_type` enum gồm `... "tts", "stt", "image", ...`; `total_cost` là field bắt buộc, mô tả *"Total cost of the generation in USD"* → <https://openrouter.ai/docs/api/api-reference/generations/get-request-&-usage-metadata-for-a-generation>

**Không có** cách nào lấy cost đồng bộ ngay trong cùng response TTS. Nếu job cần hiển thị cost tức thì, phải gọi thêm 1 request `/generation` (có thể trễ vài trăm ms đến vài giây sau khi generation xong).

## 7. Voice catalog và voice tiếng Việt

**VERIFIED** (catalog), **UNVERIFIED** (`voice_...` / Extended Voice Library qua OpenRouter).

Endpoint (công khai, mình đã gọi thành công **không cần API key**):

- `GET /api/v1/audio/speech/models` — toàn bộ 39 model TTS + `voice` enum + `response_format` + `speed` + `instructions`.
- `GET /api/v1/audio/speech/models/{author}/{slug}` — 1 model.

Gemini 3.8 Flash TTS trả đúng **30 voice**:

`Zephyr, Puck, Charon, Kore, Fenrir, Leda, Orus, Aoede, Callirrhoe, Autonoe, Enceladus, Iapetus, Umbriel, Algieba, Despina, Erinome, Algenib, Rasalgethi, Laomedeia, Achernar, Alnilam, Schedar, Gacrux, Pulcherrima, Achird, Zubenelgenubi, Vindemiatrix, Sadachbia, Sadaltager, Sulafat`

- Không voice nào được gắn nhãn locale/giới tính/tuổi trong catalog. Không có `vi-VN`.
- **Không có** `voice_...`, không có Extended Voice Library trong catalog OpenRouter.
- Google docs xác nhận các thứ đó tồn tại **ở API Gemini**: 30 prebuilt + Extended Voice Library (`GET /v1beta/voices`, filter `language_code=["vi-VN"]`) + Voice design/replication (`voice_...`, tối đa 200 voice/project, TTL 1 năm). Nhưng việc OpenRouter có chuyển tiếp các ID này hay không **không được docs đề cập**.
- Docs discovery có câu: *"A provider can also accept custom or cloned voices that aren't listed."* → về lý thuyết có thể, nhưng **không có bằng chứng cho Gemini qua OpenRouter**. Phải test.

**Voice tiếng Việt dùng được ngay qua OpenRouter (verified):**

| Model | Voice ID | Ghi chú |
|---|---|---|
| `microsoft/mai-voice-2.1` | `vi-VN-Grant:MAI-Voice-2.1`, `vi-VN-Harper:MAI-Voice-2.1` | có `vi-VN` tường minh |
| `microsoft/mai-voice-2.1-flash` | `vi-VN-Grant:MAI-Voice-2.1-Flash`, `vi-VN-Harper:MAI-Voice-2.1-Flash` | bản latency thấp |
| `elevenlabs/eleven-flash-v2.5` | `george`, `sarah`, ... (21 voice) | model đa ngôn ngữ có `vi`; voice ID không gắn locale |
| `elevenlabs/eleven-v3`, `-v3-conversational`, `-v4`, `-v4-turbo` | 21 voice | có `vi` theo language list |
| `google/gemini-3.8-flash-tts` | 30 prebuilt | tiếng Việt auto-detect, nhưng **không có voice `vi-VN`** |

> Đối chiếu ADR 0004: điều ADR dự đoán là đúng — OpenRouter Gemini chỉ có 30 prebuilt, không có `vi-VN`. Muốn đúng "giọng Bắc Nữ, pitch low, narrator" thì hoặc audition 30 prebuilt (không có metadata để lọc), hoặc dùng MAI-Voice/ElevenLabs, hoặc `TTS_PROVIDER=gemini` direct.

## 8. ASR: `POST /api/v1/audio/transcriptions`

**VERIFIED** ở tầng API; **UNVERIFIED** ở tầng provider cho `verbose_json`/word timestamps.

Nguồn: <https://openrouter.ai/docs/guides/overview/multimodal/stt.md>

- Endpoint tồn tại, nhận **JSON base64** (`input_audio: {data, format}`) hoặc **multipart/form-data** kiểu OpenAI (`file`, `model`, ...). Multipart cap 25 MB.
- `openai/whisper-large-v3` **có thật** (endpoint catalog: DeepInfra, Together, Groq; giá $0.000008–$0.000031/giây).
- Params:
  - `language`: ISO-639-1, ví dụ `"vi"`. *"Auto-detected if omitted"*.
  - `response_format`: `json` (default) | `verbose_json`. `text`, `srt`, `vtt` bị **400**.
  - `timestamp_granularities`: `["segment"]` và/hoặc `["word"]`; *"Only used with verbose_json"*.
  - `diarize`, `keyterms`, `prompt`, `temperature`, `provider.options`.
- Response có `usage.cost`:
  ```json
  {"text":"...","usage":{"seconds":9.2,"total_tokens":113,"input_tokens":83,"output_tokens":30,"cost":0.000508}}
  ```
  và header `X-Generation-Id`.
- Whisper Large V3: *"supports 99+ languages"* → tiếng Việt nằm trong đó.

**Chỗ không chắc:** model page của `openai/whisper-large-v3` ghi:
> "`response_format: \"verbose_json\"` can additionally return language, duration, segments, and word timestamps **when the routed provider supports them**."

Docs cũng nói provider không hỗ trợ structured output sẽ **400** với `verbose_json`, và `timestamp_granularities=["word"]` phụ thuộc provider. **Không có bảng provider nào cho biết DeepInfra/Together/Groq có word timestamps hay không.** Quan trọng: với transcription, `provider.order/only/ignore` **không được áp dụng** — chỉ có `zdr`, `data_collection`, `provider.options`. Nghĩa là **không thể pin provider** cho ASR → cùng một request có thể rơi vào provider khác nhau, kết quả word timestamps có thể lúc có lúc không.

Thiết kế hiện tại (ADR/spec: chấp nhận provider không trả word timestamps, take thành Unscored hoặc pause repair bằng silencedetect) là phù hợp.

## 9. Error semantics, Retry-After, billing, timeout

**VERIFIED** (mã lỗi, Retry-After, billing 502). **KHÔNG TÌM THẤY** (timeout TTS).

Mã lỗi của `POST /audio/speech` theo OpenAPI: **400, 401, 402, 403, 404, 413, 429, 500, 502, 503, 524, 529**.
Model page tóm tắt: 400 (param/format không hỗ trợ), 401 (key), 402 (hết credit), 403 (spend limit/key disabled), 404 (model không tồn tại), 429 (rate limit), 502 (upstream fail).

- **429 `Retry-After`:** Docs errors: *"On `429` and `503` responses, and on `402` responses whose `error.metadata.limit_source` is `openrouter_in_flight_budget`, OpenRouter **may include** a standard HTTP `Retry-After` response header."* → **có thể có, không đảm bảo**. 429 do free-model limit còn có `X-RateLimit-Limit/Remaining/Reset`.
- **Billing khi lỗi:** Model page của cả Gemini TTS và Whisper đều ghi: *"502 — the operation failed upstream; **failed generations are not billed**."* Đây là cam kết cho 502. Với các lỗi khác, docs errors có cảnh báo chung: *"In some cases, you may still be charged for the prompt processing cost by the upstream provider, even if no content is generated."* → **không** suy rộng "mọi lỗi đều free".
- **Timeout:** Không có docs nào nêu timeout tối đa cho `/audio/speech`. OpenAPI chỉ định nghĩa **524** "Infrastructure Timeout - Provider request timed out at edge network". Với STT, docs ghi rõ: *"upstream providers time out after 60 seconds per request"* và khuyến nghị chia nhỏ audio. Với TTS 70–120 giây: **KHÔNG TÌM THẤY** bất kỳ con số nào. Phải test thực tế.

## 10. Giới hạn input/output/rate limit

**VERIFIED.**

- **Rate limit:**
  - Free-model limits **chỉ áp cho model có ID kết thúc `:free`**: 20 request/phút; **50 request/ngày** nếu mua < $10 credit, **1.000/ngày** nếu ≥ $10. (Docs Limits)
  - *"switch to the paid variant of the model, which has no platform-level request cap."*
  - Catalog TTS công khai (39 model) **không có model `:free`**; docs HeyGen có nhắc `heygen/heygen-voice-1-turbo:free` nhưng slug này không nằm trong catalog (có thể là private/BYOK). Vì vậy TTS thực tế không dựa vào free-tier cap. Key 0 credit → **402**; provider-side 429 vẫn có thể xảy ra và được fallback/route.
- **Gemini TTS (OpenRouter endpoint metadata):**
  - `max_prompt_tokens: 8192`
  - `max_completion_tokens: 16384`
  - `context_length: 32768`
  - Không có `max_chars` được công bố cho Gemini.
  - WAV output cap: **32 MiB** (docs TTS).
- **Model khác (để so sánh):** ElevenLabs v3 5.000 ký tự; Multilingual v2 10.000; v4 100.000; Flash v2.5 40.000; HeyGen 10.000; Seed Audio 3.000; Azure MAI-Voice không nêu.
- **Không có** docs nào nói 16.384 output token = bao nhiêu giây audio. Con số "25 token/giây" trong `idea.md`/spec **không tìm thấy nguồn OpenRouter** → coi là giả định, không phải fact.

---

## Ảnh hưởng tới thiết kế adapter

1. **`TTSProvider` capability cho Gemini-qua-OpenRouter:**
   `supports_angle_tags: true` (verified gián tiếp), `supports_caps_emphasis: true`, `supports_style: true` (qua `instructions`), `supports_voice_catalog: true`, `output_formats: ["wav","pcm"]`, `sample_rates: [24000]` (wav chắc chắn; pcm cần verify), `pricing: {input: $0.50/M token, output: $9/M token}`, `max_prompt_tokens: 8192`.
2. **Mặc định `response_format="wav"`** cho Gemini. Lý do: có RIFF header, 24 kHz mono 16-bit đã verified; tránh rủi ro `pcm` không rõ sample rate. Convert sang PCM nội bộ bằng ffmpeg rồi cache.
3. **Không gửi `speed`** cho Gemini. Không nhét style prose vào `input`; chỉ dùng `instructions`.
4. **Cost meter:** sau mỗi TTS call, đọc `X-Generation-Id` → `GET /generation` → `total_cost`. Không có cost trong body. Nếu `/generation` fail, fallback estimate (nhưng đừng giả định 25 token/giây là fact).
5. **Retry policy:** 429/500/502/503/524/529 → transient, ưu tiên đọc `Retry-After`; 400/401/402/403/404/413 → fail-fast. 502 không bị bill (theo docs model page) nên retry an toàn; lỗi khác thì không chắc.
6. **ASR:** gửi `language="vi"`, `response_format="verbose_json"`, `timestamp_granularities=["word"]`; nếu 400 hoặc thiếu `words` → fallback `json` + coi take là Unscored / dùng silencedetect. **Không thể pin provider** cho transcription.
7. **Voice:** Phase 1 với OpenRouter Gemini **không có** voice `vi-VN`; `voices.yaml` phải ghi rõ provider+model, và nên có sẵn 2 profile: Gemini prebuilt (audition 30 voice) và MAI-Voice/ElevenLabs `vi` (nếu cần giọng Bắc Nữ chắc chắn hơn).

## Câu hỏi phải test bằng key thật

1. `wav` của Gemini qua OpenRouter có đúng **24 kHz, mono, 16-bit PCM, có RIFF header**? (`ffprobe`)
2. `pcm` của Gemini qua OpenRouter là **sample rate bao nhiêu**, có header hay không? (`ffprobe` + so kích thước byte với thời lượng)
3. `instructions` có thực sự đổi cách đọc tiếng Việt (chậm/trầm/trang trọng) hay bị bỏ qua? A/B 2 file.
4. `<short pause>`, `<long pause>`, `<breath>` có sống sót và có tác dụng? Đo bằng `silencedetect`, nghe lại.
5. Viết HOA một từ tiếng Việt có tạo nhấn rõ không, hay chỉ đổi cách phát âm?
6. Gửi `voice: "vi-VN-..."` hoặc `voice_...` cho Gemini qua OpenRouter: 200 hay 400? (Nếu 200, giọng có đúng không?)
7. `provider.options.google-ai-studio.speechConfig` có được forward và có override được sample rate/voice không? (Docs nói `speechConfig` được forward as-is.)
8. Gửi `response_format="mp3"` cho Gemini có đúng 400 không? Gửi `speed != 1` bị 400 hay bị ignore?
9. Cost thật của 1 take 70–120 giây: `total_cost` là bao nhiêu, có tuyến tính theo độ dài không?
10. Request TTS ~120 giây audio có bị **524/timeout** không? Đo latency thực tế; thử cả `output_delivery="url"`.
11. 429 có kèm `Retry-After` trong thực tế khi chạy 2 take song song không?
12. 502 có thực sự không bị bill? So `GET /api/v1/key` (usage) trước/sau khi cố tình gây lỗi.
13. ASR `openai/whisper-large-v3` với `language="vi"` + `verbose_json` + `["word"]`: provider nào trả `words`, provider nào 400? Chạy lặp để gặp đủ provider.
14. `usage.cost` của ASR có khớp giá $/giây × số giây không?

## Nguồn

- TTS guide: <https://openrouter.ai/docs/guides/overview/multimodal/tts.md>
- TTS OpenAPI: <https://openrouter.ai/docs/api/api-reference/tts/create-speech>
- STT guide: <https://openrouter.ai/docs/guides/overview/multimodal/stt.md>
- Audio (chat multimodal): <https://openrouter.ai/docs/features/multimodal/audio>
- Errors & typed error codes: <https://openrouter.ai/docs/api-reference/errors>
- Limits / rate limits / Retry-After: <https://openrouter.ai/docs/api_reference/limits.md>
- Generation metadata: <https://openrouter.ai/docs/api/api-reference/generations/get-request-&-usage-metadata-for-a-generation.md>
- Speech model catalog: <https://openrouter.ai/api/v1/audio/speech/models> · <https://openrouter.ai/api/v1/audio/speech/models/google/gemini-3.8-flash-tts>
- Model pricing/limits: <https://openrouter.ai/api/v1/models/google/gemini-3.8-flash-tts/endpoints> · <https://openrouter.ai/openai/whisper-large-v3>
- Gemini TTS docs (tags, languages, WAV/PCM): <https://ai.google.dev/gemini-api/docs/speech-generation>
- ElevenLabs model/language list: <https://elevenlabs.io/docs/models>

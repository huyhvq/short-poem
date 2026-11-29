# Gemini Direct API — fact check cho adapter TTS/ASR/text

> Ngày kiểm: **2026-11-29** · Phạm vi: TTS `gemini-3.8-flash-tts`, ASR `gemini-3.5-transcribe`, text `gemini-3.5-flash-lite`, voice catalog, lỗi, rate limit, billing — **gọi thẳng Google** (không qua OpenRouter).
> Mọi kết luận chỉ dựa trên **nguồn sơ cấp**: docs Google AI for Developers (`ai.google.dev/gemini-api/...`), API reference (`ai.google.dev/api/...`), proto chính thức `googleapis/googleapis` (`generative_service.proto`), và các model page. Không suy đoán khi docs im lặng.

## TL;DR

- TTS **không** dùng `generateContent` với `response_modalities` nữa — API **chính thức/GA hiện tại là Interactions API**: `POST /v1beta/interactions`, `response_format={"type":"audio"}`, `generation_config.speech_config[].voice`. `generateContent`+`response_modalities` là đường **legacy**, vẫn còn nhưng không phải đường khuyến nghị.
- **`text_normalization` KHÔNG tồn tại** trong Gemini API (Interactions lẫn generateContent). Param đó là của **xAI (Grok) TTS** và **Cloud Text-to-Speech** (`AdvancedVoiceOptions`), không phải Gemini Developer API. Giả định `text_normalization=disabled` trong spec là **sai nguồn** → phải bỏ, thay bằng test thực tế xem số/ngày có bị đọc giãn ra không.
- Unary trả **WAV 24 kHz mono 16-bit** (RIFF header); streaming trả **PCM `audio/l16` 24 kHz mono 16-bit**; **chọn được `sample_rate`** (24000/16000/8000). Input **8.192** token, output **16.384** token.
- Voice catalog: `GET /v1beta/voices` **có** filter `language_code=["vi-VN"]`, `gender`, `pitch`, `persona`; nhưng **danh sách giọng vi-VN cụ thể không được docs công bố** → phải query bằng key thật.
- ASR `gemini-3.5-transcribe` **có word-level timestamps**, nhưng cấu hình qua `transcription_config.mode.timestamp_granularities=["word"]` + `language_codes=["vi-VN"]` — **KHÔNG** phải `language=vi`/`verbose_json` (đó là shape OpenRouter/Whisper). Giá $0.003/min audio.
- **"audio = 25 token/giây" được VERIFIED** cho **TTS output** (footnote model page: *"Audio tokens correspond to 25 tokens per second of audio"*), đồng thời cũng dùng cho **ASR input**.
- Một `GEMINI_API_KEY` (`x-goog-api-key`) dùng chung cho cả TTS lẫn transcribe; **bắt buộc `v1beta`**, không cần region/base URL riêng.

## Bảng tổng hợp

| # | Câu hỏi | Kết luận ngắn | Trạng thái |
|---|---|---|---|
| 1 | Endpoint & schema TTS | Interactions API `POST /v1beta/interactions` (chính); legacy `generateContent`+`response_modalities` vẫn tồn tại; streaming = `stream:true` (cùng endpoint) | **VERIFIED** |
| 2 | `text_normalization` | **Không tồn tại** trong Gemini API; param này thuộc xAI/Cloud-TTS. Không có field để disable | **KHÔNG TÌM THẤY** |
| 3 | Output audio & giới hạn | WAV 24k mono 16-bit (unary); PCM `audio/l16` 24k (streaming); chọn được `sample_rate`; input 8.192 / output 16.384 token; **không có** giới hạn MiB cho WAV trong docs Gemini | **VERIFIED** (trừ MiB) |
| 4 | Voice catalog `GET /v1beta/voices` | Endpoint + filter `language_code/gender/pitch/persona` **có**; field trả về là `id`+`display_name`+`language_code`+`accent`+`gender`+`pitch`+`description`; danh sách giọng vi-VN cụ thể **không công bố** | **VERIFIED** (schema) / UNVERIFIED (giọng vi-VN cụ thể) |
| 5 | ASR `gemini-3.5-transcribe` | Có word timestamps (verbatim mode), `language_codes=["vi-VN"]`, không có `verbose_json`; giá $2.00/M in ($0.003/min) · $12.00/M out ($0.002/min) | **VERIFIED** |
| 6 | Text `gemini-3.5-flash-lite` | $0.30/M in · $2.50/M out; input 1.048.576 / output 65.536 token | **VERIFIED** |
| 7 | Billing TTS + "25 token/giây" | $0.50/M in · $9.00/M out (hết 31/12/2026); **25 token/giây audio = VERIFIED** | **VERIFIED** |
| 8 | Lỗi & rate limit | 400/402/403/404/429/500/503/504; 429 trả `RetryInfo.retryDelay` trong body (không có header `Retry-After` được docs ghi); RPM/RPD **không công bố số**; bill khi lỗi **không có câu trả lời** | **VERIFIED** (mã lỗi) / UNVERIFIED (RPM/RPD, bill) |
| 9 | Khoá/region | Một `GEMINI_API_KEY` đủ cho cả TTS + transcribe; **bắt buộc `v1beta`**; không cần region/base URL riêng | **VERIFIED** |

---

## 1. Endpoint và schema TTS

**VERIFIED.** Có **hai** đường gọi, và đường khuyến nghị đã đổi:

### 1a. Interactions API (chính thức, khuyến nghị)

Docs: <https://ai.google.dev/gemini-api/docs/speech-generation>

> "To convert text to single-speaker audio with Gemini 3.8 TTS models, pass the verbatim transcript in `input`, attach turn-level styling using a `speech_metadata` annotation, and configure your voice in `generation_config.speech_config`."

REST:

```sh
curl -X POST "https://generativelanguage.googleapis.com/v1beta/interactions" \
  -H "x-goog-api-key: $GEMINI_API_KEY" -H "Content-Type: application/json" \
  -d '{
    "model": "gemini-3.8-flash-tts",
    "input": [{
      "type": "user_input",
      "content": [{
        "type": "text",
        "text": "Đêm nay, trời lặng như tờ... <short pause>",
        "annotations": [{
          "type": "speech_metadata",
          "style": "slow, deep, solemn recitation"
        }]
      }]
    }],
    "response_format": { "type": "audio" },
    "generation_config": { "speech_config": [ { "voice": "Kore" } ] }
  }'
```

Điểm chốt cho adapter:

- **Text đặt ở** `input[].content[].text` (mỗi `content` item là một turn text, kèm `annotations`).
- **`speech_metadata.style` đặt ở** `input[].content[].annotations[]` với `type:"speech_metadata"`.
- **`speech_config.voice` đặt ở** `generation_config.speech_config` — dạng **array** `[{"voice":"Kore"}]` cho single-speaker, hoặc **object** `{"speakers":[...]}` cho multi-speaker.
- **Streaming = `"stream": true`** trên **cùng** endpoint `interactions` (không phải `streamGenerateContent`). Các event trả về là `step.delta` với `delta.type == "audio"`.
- Audio trả về: base64 trong `steps[].content[].data` (REST raw), hoặc `interaction.output_audio.data` (SDK).

> "The Python and JavaScript SDKs... retrieve generated audio data by using the `interaction.output_audio` convenience property... in raw REST JSON responses, the base64-encoded audio is stored in `steps[].content[].data`."

### 1b. generateContent API (legacy, vẫn dùng được)

Docs: <https://ai.google.dev/gemini-api/docs/generate-content/speech-generation>

> "pass the verbatim transcript in `parts[].text`, attach turn-level styling in `parts[].speech_metadata`, and configure your voice in `speechConfig.voiceConfig`."

```python
response = client.models.generate_content(
    model="gemini-3.8-flash-tts",
    contents=[{"role":"user","parts":[{"text":"...","speech_metadata":{"style":"..."}}]}],
    config={"response_modalities":["AUDIO"],
            "speech_config":{"voice_config":{"voice":"Kore"}}},
)
```

- Đây đúng là shape spec đang mô tả (`response_modalities` + `speech_config`), nhưng cần lưu ý trường là **`speech_config.voice_config.voice`** (không phải `speech_config.voice` trực tiếp).
- `streamGenerateContent` = biến thể SSE của `generateContent`, request body giống hệt.

> Model page có note quan trọng: *"`v1beta` required: This model uses speech generation features that are currently only available in the `v1beta` API... set the API version to `v1beta`."*

**Khuyến nghị adapter:** dùng **Interactions API** (`/v1beta/interactions`) làm đường chính; `generateContent` là fallback. Hai đường có schema khác nhau nên capability/adapter phải tách rõ.

---

## 2. `text_normalization` — KHÔNG TỒN TẠI trong Gemini API

**KHÔNG TÌM THẤY — giả định của spec nhiều khả năng sai.**

- Proto `GenerationConfig` (`generativelanguage/v1beta/generative_service.proto`) và API reference **không có field `text_normalization`**. Các field thực có: `stopSequences`, `responseMimeType`, `responseSchema`, `responseModalities`, `speechConfig`, `imageConfig`, `thinkingConfig`, `seed`, `temperature`, `topP`, `topK`, `maxOutputTokens`, ... → <https://github.com/googleapis/googleapis/blob/master/google/ai/generativelanguage/v1beta/generative_service.proto>
- `text_normalization` (boolean, default `false`) là param của **xAI Grok TTS**; còn **Cloud Text-to-Speech** có `AdvancedVoiceOptions` text normalization. Cả hai đều **không phải** Gemini Developer API.
- Trái lại, Gemini 3.8 TTS **coi `text` là verbatim transcript**:

> "Gemini 3.8 TTS treats the `text` field strictly as a verbatim transcript." — <https://ai.google.dev/gemini-api/docs/speech-generation>

**Hệ quả cho design:** không có công tắc nào để chặn model tự đọc số/ngày ("2026" → "hai nghìn..."). Nếu cần kiểm soát, adapter phải **tự chuẩn hoá số/ngày ở tầng normalize** (viết số thành chữ) trước khi gửi. Đây là một thay đổi scope thật sự so với spec — ghi vào phần "Câu hỏi phải test".

---

## 3. Output audio, sample rate, giới hạn

**VERIFIED** (trừ giới hạn MiB của WAV).

Nguồn: <https://ai.google.dev/gemini-api/docs/speech-generation#audio-output-formats>

> "**Unary requests (`stream=False`):** Return complete **WAV (`audio/wav`)** audio with a RIFF header (**24 kHz, mono, 16-bit signed little-endian PCM**)."
> "**Streaming requests (`stream=True`):** Return **headerless raw Linear PCM (`audio/l16`)** chunks (**24 kHz, mono, 16-bit**...)."

- **Chọn được sample rate**: `response_format.sample_rate` nhận `24000`, `16000`, `8000` (default `24000`).
- **Chọn được encoding**: `response_format.mime_type` ∈ `audio/wav` (default unary), `audio/l16` (default streaming), `audio/mulaw`, `audio/alaw`.
- **Token limits** (model page `gemini-3.8-flash-tts`): **input 8.192**, **output 16.384** ("Gemini API serving limit").
- **WAV giới hạn MiB:** số "32 MiB" chỉ xuất hiện ở docs OpenRouter, **không tìm thấy** trong docs Gemini direct → **UNVERIFIED** cho direct. Không có field giới hạn byte trong docs Gemini.

> Model page: "**Input token limit** 8,192 · **Output token limit** 16,384 (Gemini API serving limit)."

**Hệ quả:** output 16.384 token × 25 token/giây ≈ **655 giây ≈ 11 phút** audio — 4–8 câu (70–120s) không bao giờ chạm trần.

---

## 4. Voice catalog `GET /v1beta/voices`

**VERIFIED** (schema + filter), **UNVERIFIED** (có giọng nữ Bắc `vi-VN` cụ thể hay không).

Nguồn: <https://ai.google.dev/gemini-api/docs/speech-generation#voice-library>

> "query it programmatically using `client.voices.list()` (`GET /v1beta/voices`)... When multiple values are passed for a list filter, voices matching **any** value in that filter are returned (`OR`), while distinct filter parameters combine with `AND`."

Filter params (đầy đủ):

| Param | Ý nghĩa |
|---|---|
| `language_code` | BCP-47 (vd `["vi-VN"]`), case-insensitive exact match |
| `region_code` | ISO 3166-1 alpha-2 / UN M.49 |
| `accent` | regional accent (vd `["American","British"]`) |
| `gender` | `"female"`, `"male"`, `"neutral"` |
| `pitch` | `"low"`, `"medium"`, `"high"` |
| `persona` | archetype (vd `["Narrator"]`, `["Warm, Friendly"]`) |
| `contexts` | usage domain (vd `["Audiobook","News"]`) |
| `type` | `"prebuilt"`/`"prompted"`/`"replicated"` |
| `search`, `page_size`, `page_token` | tìm tự do + phân trang |

Field trả về của mỗi voice (theo ví dụ in trong docs): **`id`, `display_name`, `language_code`, `accent`, `gender`, `pitch`, `description`** (+ `type`, `sample_audio` cho voice prompted).

**Chú ý sai lệch so với câu hỏi:**
- Không có field `name` — dùng **`id`** (prebuilt, vd `"Kore"`) + **`display_name`**.
- Field ngôn ngữ là **`language_code`** (số ít), không phải `language_codes`.
- **`persona` là filter**, không nhất thiết là field trả về; mô tả nằm ở **`description`**.

Ví dụ query giọng nữ Bắc trầm kiểu narrator:

```sh
curl -G "https://generativelanguage.googleapis.com/v1beta/voices" \
  -H "x-goog-api-key: $GEMINI_API_KEY" \
  --data-urlencode "language_code=vi-VN" \
  --data-urlencode "gender=female" \
  --data-urlencode "pitch=low" \
  --data-urlencode "persona=Narrator"
```

**30 voice prebuilt** (có công bố): `Zephyr, Puck, Charon, Kore, Fenrir, Leda, Orus, Aoede, Callirrhoe, Autonoe, Enceladus, Iapetus, Umbriel, Algieba, Despina, Erinome, Algenib, Rasalgethi, Laomedeia, Achernar, Alnilam, Schedar, Gacrux, Pulcherrima, Achird, Zubenelgenubi, Vindemiatrix, Sadachbia, Sadaltager, Sulafat` — **không có voice nào gắn nhãn locale/giới tính/tuổi** trong bảng này.

- **Danh sách giọng `vi-VN` (Extended Voice Library) không được docs công bố** → phải query `GET /v1beta/voices?language_code=vi-VN` bằng key thật. Voice design (`voice_...`, 200 voice/project, TTL 1 năm) và voice remixing có sẵn nếu cần tạo giọng Bắc theo mô tả — xem <https://ai.google.dev/gemini-api/docs/voice-design>.

---

## 5. ASR `gemini-3.5-transcribe`

**VERIFIED.**

Nguồn: <https://ai.google.dev/gemini-api/docs/transcribe> + model page <https://ai.google.dev/gemini-api/docs/models/gemini-3.5-transcribe>

> "Gemini 3.5 Transcribe is a speech-to-text model... automatic language identification, speaker diarization, **word-level timestamps**, and custom vocabulary biasing."

- **Endpoint**: Interactions API `POST /v1beta/interactions`, `model="models/gemini-3.5-transcribe"`, `input` là audio (`file_uri` hoặc inline base64). Có `client.files.upload` cho file > 20 MB.
- **Word-level timestamps: CÓ**, nhưng phải bật rõ và chỉ ở **verbatim mode**:

```json
"generation_config": {
  "transcription_config": {
    "mode": {
      "type": "verbatim",
      "timestamp_granularities": ["word"]
    }
  }
}
```

  Timestamps trả về dạng annotation `word_info` (field `text`, `speaker`, `start_offset`, `end_offset`). Lưu ý docs: *"Enabling word-level timestamps may degrade overall transcription accuracy."* và *"Incompatible with custom vocabulary."*

- **Language param**: `transcription_config.language_codes` (BCP-47 array, vd `["vi-VN"]`); bỏ trống `[]` → auto-detect. **KHÔNG có** param `language="vi"` hay `verbose_json` (đó là shape OpenRouter/Whisper). `vi-VN` nằm trong bảng supported languages.
- **Response format**: không có `verbose_json`/`text` kiểu Whisper. Output là `response.output_text` + annotation `word_info`. Có **hai mode**: `verbatim` (mặc định) và `smart` (gọt filler, format số/ngày). `smart` **không dùng được** với timestamps/diarization.
- **Giá**: input **$2.00/M hoặc $0.003/min (audio)** · output **$12.00/M hoặc $0.002/min (text)**; hiệu dụng ~$0.005/min. (Có thêm `gemini-3.5-transcribe-live` cho streaming, $3.50/$21.00.)

> "Estimated pricing is based on 25 audio tokens per second for input and 175 text tokens per minute for output, for an effective blended rate of ~$0.005 per min for Transcribe."

**Hệ quả cho CER score:** để lấy word timestamps (dùng pause repair), adapter phải gọi `timestamp_granularities=["word"]` + `mode.type="verbatim"`; nếu chỉ cần text để tính CER, gọi mặc định (verbatim) là đủ. Không thể dùng `smart` khi cần timestamps.

---

## 6. Text `gemini-3.5-flash-lite`

**VERIFIED.**

Nguồn: <https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite>

- **Giá**: input **$0.30/M** (text/image/video/audio) · output **$2.50/M** (Standard).
- **Token limits**: input **1.048.576** · output **65.536**.

---

## 7. Billing audio TTS — "25 token/giây"

**VERIFIED.**

Nguồn: <https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash-tts#pricing>

| Tier | Input (text) | Output (audio) | Ghi chú |
|---|---|---|---|
| Standard | **$0.50/M** (hết 31/12/2026; $1.00 từ 1/1/2027) | **$9.00/M** (hết 31/12/2026; $18.00 từ 1/1/2027) | Free tier: miễn phí |
| Batch | $0.25/M | $4.50/M | |
| Flex | $0.25/M | $4.50/M | |
| Priority | $0.90/M | $16.20/M | |

> Footnote pricing: *"Audio tokens correspond to 25 tokens per second of audio."*
> Và dòng tương đương: *"Equivalent to $0.00225 per 10s audio"* (hết 31/12/2026).

Kiểm tra phép toán: $9.00/M × (25 token/s × 10 s = 250 token) = **$0.00225 / 10s** ✓. Vậy **"audio = 25 token/giây" là fact đúng** cho billing output TTS (đồng thời cũng là tỷ lệ 25 audio token/giây cho **ASR input**).

→ Con số "≈$0.81/giờ audio" trong `idea.md` khớp: $9/M × 25 × 3600 = $0.81/giờ.

---

## 8. Error & rate limit

**VERIFIED** (mã lỗi + ngữ nghĩa). **UNVERIFIED** (RPM/RPD số cụ thể, bill khi lỗi, timeout).

Nguồn: <https://ai.google.dev/gemini-api/docs/api-errors> (Interactions) · <https://ai.google.dev/gemini-api/docs/troubleshooting>

**Mã lỗi Interactions API:**

| code | HTTP | Ý nghĩa |
|---|---|---|
| `invalid_request` | 400 | payload sai |
| `failed_precondition` | 400 | thiếu điều kiện (vd chưa bật billing) |
| `permission_denied` | 403 | key sai / project bị giới hạn |
| `not_found` / `model_not_found` | 404 | resource/model không tồn tại |
| `rate_limit_exceeded` / `too_many_requests` | 429 | quá RPM/TPM |
| `quota_exceeded` | 429 | quá RPD |
| `cancelled` | 499 | client hủy |
| `api_error` | 500 | lỗi server |
| `unimplemented` | 501 | tính năng chưa hỗ trợ |
| `service_unavailable` | 503 | quá tải tạm thời |
| `deadline_exceeded` | 504 | quá deadline |

**generateContent API** thêm: **402 RESOURCE_EXHAUSTED** (*"Your Prepay credit balance is depleted"*), 400 INVALID_ARGUMENT/FAILED_PRECONDITION, 403 PERMISSION_DENIED, 404, 429 RESOURCE_EXHAUSTED.

- **Không có 401** trong danh sách Gemini — key sai trả về **400/403** (vd *"API key not valid"*).
- **429 & Retry-After:** docs Gemini **không ghi header `Retry-After`** chuẩn. Thay vào đó error body có thể chứa `google.rpc.RetryInfo.retryDelay` (duration) — nguồn thứ cấp xác nhận, nhưng docs chính thức chỉ khuyên **exponential backoff + jitter**. → Coi `Retry-After` header là **không đảm bảo**, phải đọc `retryDelay` trong body nếu có.
- **RPM/RPD mặc định:** docs rate-limits **không công bố số cho `gemini-3.8-flash-tts`**; chỉ nói "view in AI Studio", giới hạn theo **project** (không theo key), có free tier (miễn phí) và spend-based limit (429 RESOURCE_EXHAUSTED) cho paid tier. → **UNVERIFIED** (phải xem trong AI Studio bằng key thật).
- **Generation lỗi có bị bill không:** **không có câu trả lời** trong docs Gemini (khác OpenRouter có ghi rõ "502 not billed"). → **UNVERIFIED**.
- **Timeout cho 1 request TTS 70–120s:** không có con số timeout tối đa được docs công bố. Có code `deadline_exceeded`→504 (dùng server default). Output 16.384 token ≈ 11 phút nên 70–120s nằm trong trần token. → **UNVERIFIED** (phải đo latency thực tế).

---

## 9. Khu vực / khoá

**VERIFIED.**

- Một **`GEMINI_API_KEY`** (AI Studio key) truyền qua header **`x-goog-api-key`** dùng chung cho **cả TTS và transcribe** (cả hai đều là `/v1beta/interactions`, cùng một key). Không cần key riêng cho transcribe.
- **Bắt buộc `v1beta`** cho TTS (note trên model page). transcribe cũng dùng `v1beta`.
- **Không cần region/base URL riêng**: endpoint toàn cục `https://generativelanguage.googleapis.com`. Không có ghi chú region đặc biệt cho TTS trong docs Gemini Developer API.
- Lưu ý nhỏ: ví dụ transcribe REST dùng `"model": "models/gemini-3.5-transcribe"` (có tiền tố `models/`), trong khi TTS dùng `"model": "gemini-3.8-flash-tts"` (không tiền tố). Cả hai có vẻ đều chấp nhận; để chắc chắn, test bằng key thật (xem câu hỏi).

---

## Ảnh hưởng tới thiết kế adapter

1. **TTS dùng Interactions API, không dùng `generateContent`.** Adapter `GeminiTTSProvider` gọi `POST /v1beta/interactions` với `response_format={"type":"audio"}`, `input[].content[].text` + `annotations[]={"type":"speech_metadata","style":...}`, `generation_config.speech_config=[{"voice":...}]`. `stream` là flag trên cùng endpoint, không phải endpoint riêng.
2. **Bỏ `text_normalization=disabled` khỏi normalize.** Param này không có trong Gemini. Thay bằng: (a) chuẩn hoá số/ngày thành chữ ở tầng `normalize.py` nếu muốn chắc chắn; (b) hoặc chấp nhận model đọc verbatim rồi đo lại bằng ASR-CER.
3. **Capability contract cho Gemini direct:**
   `supports_angle_tags: true`, `supports_caps_emphasis: true`, `supports_style: true` (qua `speech_metadata.style`), `supports_voice_catalog: true` (`GET /v1beta/voices`), `output_formats: ["wav","l16","mulaw","alaw"]`, `sample_rates: [24000,16000,8000]`, `pricing: {input: 0.50, output: 9.00}` (per 1M token), `max_prompt_tokens: 8192`, `max_completion_tokens: 16384`.
4. **Mặc định `response_format` unary → `audio/wav`** (có header, tự mô tả), rồi convert sang PCM canonical nội bộ bằng ffmpeg — giống như khuyến nghị với OpenRouter. Tránh rủi ro `l16` thiếu header.
5. **Cost meter:** Gemini direct trả `usageMetadata` (token in/out) trong response Interactions; cost = (input_tokens×$0.50 + output_tokens×$9.00)/1M (Standard, hết 2026). Fallback: **25 token/giây audio** (đã verified) × $9/M. Lưu cả `requestId`/`usageMetadata`.
6. **ASR dùng shape Gemini, không phải Whisper.** `GeminiASRProvider` gọi `/v1beta/interactions` với `model=models/gemini-3.5-transcribe`, `transcription_config.language_codes=["vi-VN"]`, `mode.timestamp_granularities=["word"]` khi cần pause repair (verbatim). Không có `verbose_json`. `supports_word_timestamps: true`, `languages: ["vi-VN", ...85+]`, `pricing: {input: 2.00, output: 12.00}` (hoặc $0.003/min + $0.002/min).
7. **Text:** `GeminiTextProvider` → `gemini-3.5-flash-lite`, pricing $0.30/$2.50, `max_output_tokens: 65536`.
8. **Retry policy:** 429/500/503/504 → transient, backoff + jitter, đọc `retryDelay` trong body nếu có (không tin header `Retry-After`). 400/402/403/404 → fail-fast. **Không mặc định "lỗi là free"** (Gemini không cam kết như OpenRouter 502).
9. **Voice:** Phase 1 cần audition `GET /v1beta/voices?language_code=vi-VN&gender=female&pitch=low`. Nếu chưa đạt, có thể dùng **Voice design** (`POST /v1beta/voices`, `type="prompted"`) để tạo giọng nữ Bắc trầm cố định `voice_...`, lưu ID vào `voices.yaml` (TTL 1 năm, reset khi dùng).

## Câu hỏi phải test bằng key thật

1. `wav` trả về có đúng **24 kHz, mono, 16-bit PCM, RIFF header** không? (`ffprobe`)
2. `sample_rate=16000`/`8000` có được chấp nhận và output có đúng rate không?
3. Số/ngày/viết tắt ("2026", "3/2", "ĐT") trong `text` có bị model **đọc giãn ra** không? (Vì không có `text_normalization`.) A/B 2 file có/không chuẩn hoá số.
4. `<short pause>`, `<long pause>` có sống sót và tạo pause đúng không? Viết HOA một từ tiếng Việt có tạo nhấn không? Đo `silencedetect` + nghe.
5. `style` có làm giọng "chậm, trầm, trang trọng" đúng ý khi đọc tiếng Việt không, hay bị bỏ qua?
6. `GET /v1beta/voices?language_code=vi-VN&gender=female&pitch=low&persona=Narrator` trả về **bao nhiêu voice**, field cụ thể (`id`, `display_name`, `gender`, `pitch`, `description`) là gì? Có giọng nữ Bắc trầm hợp bài thơ không?
7. `model` trong request transcribe cần tiền tố `models/` hay không (TTS dùng `gemini-3.8-flash-tts` không tiền tố, transcribe docs dùng `models/gemini-3.5-transcribe`)?
8. `transcription_config.mode.timestamp_granularities=["word"]` trả `word_info` có `start_offset`/`end_offset` không; CER so với `output_text` có khớp không?
9. 429 trả về: body có `retryDelay`/`RetryInfo` không, có header `Retry-After` không? Chạy 2 take song song để gây 429.
10. Cost thật của 1 take 70–120s: `usageMetadata` token in/out là bao nhiêu, có đúng 25 token/giây output không?
11. Request TTS ~120s audio có bị **504/timeout** không? Đo latency; thử cả `stream:true`.
12. Lỗi 500/503 có bị bill không? So usage trước/sau khi cố tình gây lỗi.
13. Voice design `POST /v1beta/voices` (type="prompted") tạo giọng nữ Bắc: `sample_audio` preview có nghe đúng không, ID `voice_...` dùng lại trong TTS có ổn định không?

## Nguồn

- TTS guide: <https://ai.google.dev/gemini-api/docs/speech-generation>
- TTS (generateContent legacy): <https://ai.google.dev/gemini-api/docs/generate-content/speech-generation>
- Model `gemini-3.8-flash-tts`: <https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash-tts>
- Transcribe guide: <https://ai.google.dev/gemini-api/docs/transcribe>
- Model `gemini-3.5-transcribe`: <https://ai.google.dev/gemini-api/docs/models/gemini-3.5-transcribe>
- Model `gemini-3.5-flash-lite`: <https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite>
- Audio understanding: <https://ai.google.dev/gemini-api/docs/audio>
- Voice design: <https://ai.google.dev/gemini-api/docs/voice-design>
- Rate limits: <https://ai.google.dev/gemini-api/docs/rate-limits>
- API errors (Interactions): <https://ai.google.dev/gemini-api/docs/api-errors>
- Troubleshooting / retry: <https://ai.google.dev/gemini-api/docs/troubleshooting>
- generateContent API reference: <https://ai.google.dev/api/generate-content>
- Proto `generative_service.proto`: <https://github.com/googleapis/googleapis/blob/master/google/ai/generativelanguage/v1beta/generative_service.proto>

## Đã kiểm chứng live (2026-11-29)

Chạy thật với `gemini-3.8-flash-lite-tts` + `gemini-3.5-transcribe` qua `GEMINI_API_KEY`.

- **Voice `vi-VN`**: `GET /v1beta/voices?language_code=vi-VN` → **40** voice; `gender=female` → 23; `pitch=low` → 22; `female&low` → **5**; `persona=Narrator` → **0** (persona thật là "High-Trust Advisor…"). Không có nhãn Bắc/Nam (`region_code=VN`, `accent=Vietnamese`).
- **TTS response** (`POST /v1beta/interactions`): audio base64 ở `steps[].content[].data`; token usage ở key **`usage`** (không phải `usageMetadata`), dạng `{total_tokens, total_input_tokens, total_output_tokens, input_tokens_by_modality:[{modality,tokens}]}`. WAV trả về đúng **24 kHz mono s16le**.
- **ASR request** (`model: "models/gemini-3.5-transcribe"`):
  ```json
  {"input":[{"type":"user_input","content":[{"type":"audio","data":"<base64>","mime_type":"audio/wav"}]}],
   "generation_config":{"transcription_config":{"language_codes":["vi-VN"],
     "mode":{"type":"verbatim","timestamp_granularities":["word"]}}}}
  ```
  Response: text ở `steps[0].content[0].text`; word timestamps ở `steps[0].content[0].annotations[]` với `type:"word_info"`, `text`, `start_offset`, `end_offset` (dạng `"0.400s"`).
- **Tag không bị đọc**: transcript của take có `<short pause>` **không** chứa "short pause"/"long pause" → OK.
- **Free tier / billing**: TTS giới hạn **10 request/ngày** ở Free Tier; gói **Prepay** yêu cầu số dư > 0 — Google Cloud credit chỉ được áp dụng khi Prepay > 0.

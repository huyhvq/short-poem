# Implementation Plan — Gemini Chat Assistant

Tài liệu này chia việc triển khai [spec.md](file:///home/huyhvq/workspace/short-poem/.scratch/gemini-chat-assistant/spec.md) thành 4 pha nhỏ, độc lập về kiểm thử và giữ `pytest` + `node --test` xanh sau mỗi pha.

---

## Phase 1: Config, `ChatProvider` Contract & `GeminiChatProvider` Streaming

**Mục tiêu:** Xây dựng tầng provider chat hỗ trợ multi-turn, function calling và SSE streaming theo đúng chuẩn adapter của `pipeline/provider.py` (`ADR-0008`).

### Các file cần sửa / tạo
1. **`presets/providers.yaml`** & **`.env.example`**
   - Thêm khối `gemini.chat` trong `presets/providers.yaml` (model mặc định `gemini-3.5-flash` hoặc đồng bộ bảng giá verified của `gemini.text` / `gemini.chat`, `max_output_tokens: 65536`, `temperature: null`).
   - Ghi chú `CHAT_MODEL`, `CHAT_TEMPERATURE`, `CHAT_MAX_OUTPUT_TOKENS` (tuỳ chọn, fallback về `TEXT_*`) trong `.env.example`.
2. **`pipeline/config.py`**
   - Thêm các field `chat_provider`, `chat_model`, `chat_max_output_tokens`, `chat_temperature` vào `Config`, đọc từ `CHAT_*` hoặc `gemini.chat` và fallback về `text_*`.
   - Thêm `Config.chat_pricing()`.
3. **`pipeline/types.py`**
   - Thêm `ChatCapabilities`, `ChatToolCall`, `ChatStreamChunk` (delta text / tool call / usage / finish), và `ChatResult`.
4. **`pipeline/provider.py`**
   - Thêm `ChatProvider` ABC với phương thức `stream_chat(messages, *, system_instruction=None, tools=None, **options) -> AsyncIterator[ChatStreamChunk]`.
   - Thêm `register_chat`, `make_chat`, `available_chat`.
5. **`pipeline/chat.py`** (mới)
   - Implement `GeminiChatProvider(SharedAsyncClientMixin, ChatProvider)` gọi `POST {base_url}/v1beta/models/{model}:streamGenerateContent?alt=sse`.
   - Parse chuẩn dòng SSE (`data: ...`), tách `text` delta, `functionCall`, `usageMetadata`, `responseId`; tái sử dụng `estimate_text_cost()` trong `pipeline/text.py` (hoặc hàm dùng chung trong `pipeline/usage.py`) để tính `Cost`.
   - Implement `build_chat_provider(config, *, fake=False)` và `ChatConfigError`, đăng ký `"gemini"`.
6. **`pipeline/fakes.py`**
   - Thêm `FakeChatProvider(ChatProvider)` hỗ trợ scripted responses (text chunks + tool calls + usage/cost + simulated errors) và đăng ký `"fake"`.

### Verification Phase 1
- Tạo `tests/test_chat_provider.py`: test `GeminiChatProvider` qua `httpx.MockTransport` (multi-chunk SSE text + `functionCall`, lỗi 400/429/5xx, cost calculation), test `Config.load()` fallback `CHAT_MODEL` → `TEXT_MODEL`, test `FakeChatProvider`.
- Chạy `pytest tests/test_chat_provider.py tests/test_config.py tests/test_provider_contract.py`.

---

## Phase 2: Chat Store, Tool Declarations & Orchestration Loop

**Mục tiêu:** Xây dựng persistence (`_chat_sessions/` và `jobs/<id>/chat.json`), bộ tool đọc ngữ cảnh / tra cứu catalog giọng / kiểm tra giới hạn thơ / phát UI actions, và vòng lặp tool calling.

### Các file cần sửa / tạo
1. **`pipeline/chat_store.py`** (mới)
   - Validate `session_id` (an toàn chống path traversal, dùng pattern chặt `^[A-Za-z0-9_-]{4,64}$`).
   - Lưu/đọc/cập nhật atomic (temp + `os.replace` + lock) cho:
     - `jobs/_chat_sessions/<session_id>.json` (draft session)
     - `jobs/<job_id>/chat.json` (job-scoped chat)
   - Hàm `attach_session_to_job(jobs_root, session_id, job_id, *, expected_owner_sub=None)` để chuyển lịch sử nháp vào thư mục **Job** khi Render.
   - Hàm `build_gemini_contents(messages)` dựng lại lịch sử `contents` chuẩn Gemini từ các lượt user/assistant đã lưu.
2. **`pipeline/chat_tools.py`** (mới)
   - Định nghĩa Gemini `functionDeclarations` cho 6 tools:
     - `get_studio_context`
     - `search_voice_catalog`
     - `preview_poem_settings`
     - `update_composer_form`
     - `request_render_confirmation`
     - `request_job_action_confirmation`
   - Định nghĩa `build_chat_system_prompt()` tuân thủ `GLOSSARY.md`:
     - Quy tắc tách bạch **Giọng** (nhân khẩu học) vs **Style** (cảm xúc/nhịp độ, ngắn gọn súc tích),
     - Quy tắc xử lý **Bài thơ** dài > `32 Dòng` / `280 Tiếng` (đề xuất trích đoạn hoặc chia khổ 4–8 dòng),
     - Quy tắc kiểm tra catalog giọng khi `voices.yaml` chưa có giọng phù hợp,
     - Quy tắc **luôn** dùng `request_render_confirmation` / `request_job_action_confirmation` cho hành động tốn phí, không tự bịa kết quả render.
   - Implement `ChatOrchestrator.stream_turn(...)`:
     - Chạy multi-turn tool loop (tối đa `MAX_TOOL_ROUNDS = 5`), stream text delta và emit sự kiện `tool_status`, `ui_actions`, `confirmation`, `done`, đồng thời ghi lại vào `chat_store`.
     - Validate mọi tham số trong `update_composer_form` (`rhythm_book`, `mix_book`, `takes_max`, `validate_voice_id`, `validate_respell_entries`, `normalize_music_choice`).

### Verification Phase 2
- Tạo `tests/test_chat_orchestrator.py`: test `chat_store` (atomic read/write, path-traversal rejection, `attach_session_to_job`), test `ChatOrchestrator` với `FakeChatProvider` + `voice_catalog_fetcher` giả lập cho các kịch bản:
  - Dán bài thơ + yêu cầu "giọng nam trầm 65 tuổi" → gọi `search_voice_catalog` → gọi `preview_poem_settings` → gọi `update_composer_form` → gọi `request_render_confirmation`.
  - Dán bài thơ 34 dòng → `preview_poem_settings` báo vượt 32 dòng → Gemini đề xuất trích đoạn.
  - Hậu kỳ Job đã hoàn thành → gọi `request_job_action_confirmation` (`remix` / `select_take`).

---

## Phase 3: FastAPI Chat Endpoints & Render Integration

**Mục tiêu:** Expose các route chat SSE + session/job history trên `pipeline.api`, gắn `chat_session_id` vào `POST /api/render`, và bảo đảm tuân thủ OIDC auth hiện có.

### Các file cần sửa / tạo
1. **`pipeline/api/schemas.py`**
   - Mở rộng `RenderRequest` thêm `chat_session_id: str | None = None`.
   - Thêm `ChatStreamRequest`, `ChatConfirmationUpdateRequest`.
2. **`pipeline/api/chat_routes.py`** (mới)
   - `POST /api/chat/stream` → trả `StreamingResponse(..., media_type="text/event-stream")` gọi `ChatOrchestrator.stream_turn(...)`.
   - `GET /api/chat/sessions/{session_id}` → đọc lịch sử draft session.
   - `GET /api/jobs/{job_id}/chat` → đọc `jobs/<job_id>/chat.json` (trả rỗng hợp lệ nếu Job chưa có chat).
   - `POST /api/chat/confirmations/{confirmation_id}` → cập nhật trạng thái `executed` / `dismissed` cho thẻ xác nhận trong session hoặc Job.
3. **`pipeline/api/app.py`**
   - Thêm tham số `chat_provider=None` vào `create_app(...)` (tương tự `text_provider`, fallback `build_chat_provider(config)` hoặc `FakeChatProvider` khi test), lưu `app.state.chat_provider`, đóng `aclose()` trong `lifespan`.
   - Include `chat_routes` router.
   - Trong `POST /api/render`: nếu `body.chat_session_id` được gửi kèm, gọi `attach_session_to_job(...)` sau khi tạo `job_dir` và manifest thành công.
   - Kiểm tra `load_recent()` (`pipeline/recent.py`) bỏ qua thư mục `_chat_sessions` (hiện `recent.py` chỉ đọc thư mục có `manifest.json`, nhưng cần xác nhận bằng test).

### Verification Phase 3
- Tạo `tests/test_api_chat.py`: test toàn bộ HTTP/SSE contract qua `create_app(..., chat_provider=FakeChatProvider(...))` + `TestClient`:
  - SSE stream format và các event types (`session`, `tool_status`, `delta`, `ui_actions`, `confirmation`, `done`).
  - `POST /api/render` với `chat_session_id` di chuyển `jobs/_chat_sessions/<id>.json` → `jobs/<job_id>/chat.json` và giữ nguyên khi mở lại `GET /api/jobs/{job_id}/chat`.
  - `GET /api/jobs` (`load_recent`) không bị nhiễu bởi `jobs/_chat_sessions`.
  - Auth OIDC (nếu bật) chặn request chat chưa đăng nhập (`401`).
- Chạy full `pytest`.

---

## Phase 4: Frontend Drawer Chat, Live UI Sync, Undo & JS Tests

**Mục tiêu:** Hoàn thiện giao diện **Trợ lý Gemini** bên phải Studio, tiêu thụ SSE stream, đồng bộ Form + Auto-Preview + Giọng tạm + Hoàn tác + Xác nhận Render/Remix + Nạp lịch sử theo Job.

### Các file cần sửa / tạo
1. **`pipeline/api/static/core.js`** & **`pipeline/api/static/chat_core.js`** (mới — pure ESM logic để test bằng `node --test`)
   - Parser SSE cho `fetch()` `ReadableStream` (`parseSseStreamChunk` / `extractChatEvents`).
   - Logic áp `apply_form_patch` lên snapshot Form state + chụp/khôi phục snapshot **Hoàn tác**.
   - Helper quản lý option giọng tạm từ catalog trong danh sách giọng.
   - Mở rộng `buildRenderPayload` hỗ trợ optional `chat_session_id`.
2. **`pipeline/api/static/api.js`**
   - Thêm `streamChat(payload, handlers, { signal })`, `getChatSession(sessionId)`, `getJobChat(jobId)`, `updateChatConfirmation(confirmationId, body)`.
3. **`pipeline/api/static/index.html`** & **`pipeline/api/static/styles.css`**
   - Thêm nút **Trợ lý Gemini** trên `.topbar-right`.
   - Thêm `#chat-drawer` (slide-over bên phải với backdrop, header ngữ cảnh Job/Bản thảo, cost badge, nút Cuộc trò chuyện mới, danh sách tin nhắn, starter prompt gợi ý, composer textarea + nút gửi/huỷ).
   - CSS token hoá theo biến màu sẵn có trong `styles.css` (hỗ trợ cả Light & Dark theme, responsive trên mobile).
4. **`pipeline/api/static/app.js`** & **`pipeline/api/static/chat.js`** (mới)
   - Khởi tạo controller cho Chat Drawer:
     - Duy trì `chatSessionId` cho bản thảo mới hoặc `activeJobId` khi đang xem một **Job**.
     - Khi nhận `ui_actions` (`apply_form_patch`): chụp snapshot Undo, cập nhật tất cả control trên `#render-form` (bao gồm tự tạo `<option data-catalog-temp="true">` nếu chọn giọng catalog chưa có trong `voices.yaml`, cập nhật `respell`, `intro`, `rhythm`, `mix_preset`, `music`, `takes`, `style`), và tự kích hoạt `runPreview()`.
     - Khi nhận `confirmation`: render thẻ xác nhận (**Render ngay** / **Remix ngay** / **Chọn Take & Remix** / **Regenerate Dẫn thơ**); khi user bấm, thực thi đúng action UI tương ứng (`startRenderFlow()` / `remix` / `selectTake` / `retryIntro`) và đánh dấu thẻ là `"executed"`.
     - Khi chuyển Job từ **Lịch sử Render** hoặc reset về bản thảo mới: tự đồng bộ ngữ cảnh & lịch sử chat tương ứng.

### Verification Phase 4
- Thêm `tests/ui_chat.test.mjs` test toàn bộ pure logic trong `chat_core.js` và `core.js` (`node --test tests/*.test.mjs`).
- Mở rộng `tests/test_ui_serving.py` kiểm tra server serve các file static mới (`/static/chat.js`, `/static/chat_core.js`).
- Chạy full suite: `pytest` và `node --test tests/*.test.mjs` (trong Docker / venv).

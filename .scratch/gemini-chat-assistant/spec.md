Status: ready-for-agent

# Gemini Chat Assistant: Trợ lý hội thoại tối ưu cấu hình & điều khiển UI để Render TTS

## Problem Statement

Hiện tại người dùng Console đã có thể tự điền **Bài thơ**, chọn **Giọng**, chỉnh **Style**, **Preset nhịp**, **Preset mix**, **Dẫn thơ** và **Respell** trên giao diện. Tuy nhiên quy trình thủ công này vẫn đòi hỏi người dùng tự hiểu các khái niệm kỹ thuật của pipeline:

1. **Rào cản tối ưu cấu hình theo ngữ cảnh Bài thơ:** Khi có một **Bài thơ** cụ thể và mong muốn cảm xúc bằng ngôn ngữ tự nhiên (ví dụ: *"đọc đoạn thơ này bằng giọng nam trầm 65 tuổi hồi tưởng về cuộc chiến..."*), người dùng phải tự dịch yêu cầu đó thành **Style** tiếng Anh tách bạch nhân khẩu học (`GLOSSARY.md`), tự đoán **Preset nhịp**, **Preset mix**, **Dẫn thơ**, **Respell** và viết câu dẫn sao cho tự nhiên.
2. **Tìm Giọng phù hợp mất nhiều thao tác:** `presets/voices.yaml` hiện chỉ lưu sẵn một số **Giọng** nhất định; để tìm một **Giọng** mới (như giọng nam trầm) trong catalog `vi-VN` của **Provider**, người dùng phải tự mở ngăn nâng cao, tải catalog, lọc tay và đối chiếu mô tả từng giọng.
3. **Thiếu cảnh báo & biên tập khi Bài thơ vượt ngưỡng:** Pipeline giới hạn tối đa `32 Dòng` và `280 Tiếng` (`pipeline/normalize.py`). Nếu người dùng dán cả bài dài (như *Tây Tiến* 34 **Dòng**), form chỉ báo lỗi sau khi gửi; chưa có trợ lý giúp chọn trích đoạn hoặc chia **Khổ** 4–8 **Dòng** phù hợp.
4. **Chưa có luồng hội thoại liên tục gắn với từng Job:** Người dùng cần một không gian chat nhiều lượt lưu lại được quá trình trao đổi từ lúc soạn thảo đến khi **Render** và hậu kỳ (**Auto-pick** / chọn **Take** / **Remix** / retry **Dẫn thơ**).

## Solution

Bổ sung **Trợ lý Gemini Chat** dạng slide-over drawer bên phải giao diện Console hiện tại, kết nối backend FastAPI với Gemini `streamGenerateContent` (SSE token-by-token + multi-turn `contents` + `functionDeclarations`):

1. **Hội thoại tự nhiên → Tối ưu thông số & Cập nhật UI tức thì:** Người dùng dán **Bài thơ** và nêu yêu cầu cảm xúc/nhân vật/bối cảnh. Gemini tự động gọi tool tra cứu cấu hình hệ thống (**Preset nhịp**, **Preset mix**, kho nhạc nền, **Respell** Global, **Giọng** đã lưu và catalog giọng `vi-VN`), chọn **Giọng** khớp nhất, tối ưu **Style**, **Dẫn thơ**, **Preset nhịp**, **Preset mix**, **Respell** và trả về các chỉ thị cập nhật UI ngay lập tức.
2. **Xem trước (0đ) tự động & Xác nhận trước khi tốn phí:** Ngay khi nhận chỉ thị cập nhật từ Gemini, UI điền sẵn toàn bộ form (kèm nút **Hoàn tác** để khôi phục trạng thái trước đó) và tự chạy `Xem trước (0đ)` (`POST /api/preview`) để hiển thị **Văn bản đọc**, **Pause plan** và chi phí dự kiến. Mọi hành động gọi TTS/ASR/xử lý có tính phí hoặc thay đổi audio cuối (**Render**, **Remix**, chọn **Take**, retry **Dẫn thơ**) luôn hiển thị thẻ xác nhận trong tin nhắn chat (ví dụ nút **Render ngay**) để người dùng tự bấm kích hoạt.
3. **Chọn Giọng tạm từ Catalog không ghi đè `voices.yaml`:** Nếu **Giọng** Gemini chọn đến từ catalog `vi-VN` (`/api/voices/catalog`) và chưa lưu trong `presets/voices.yaml`, UI tự thêm lựa chọn tạm thời vào dropdown `#voice-select` để **Render** ngay cho **Job** đó mà không tự ý sửa file cấu hình chung.
4. **Hỗ trợ cả Composer lẫn Hậu kỳ Job + Lưu lịch sử theo Job:** Backend stream phản hồi từng chữ qua SSE; lịch sử hội thoại bản nháp lưu ở session tạm trên server (`jobs/_chat_sessions/<session_id>.json`) và tự động chuyển thành `jobs/<job_id>/chat.json` ngay khi **Render** tạo **Job**. Mở lại một **Job** cũ từ **Lịch sử Render** sẽ nạp lại đúng lịch sử chat của **Job** đó để tinh chỉnh tiếp.

## User Stories

### A. Giao diện Drawer Chat & Cập nhật UI

1. Là một người dùng Console, tôi muốn bấm nút **Trợ lý Gemini** trên thanh topbar để mở slide-over drawer bên phải mà vẫn nhìn thấy Form soạn thảo và Kết quả Studio, so that tôi vừa chat vừa quan sát từng ô cấu hình và Preview cập nhật theo thời gian thực.
2. Là một người dùng, tôi muốn thấy phản hồi của Gemini hiện dần từng chữ (SSE streaming) kèm trạng thái khi Gemini đang chạy tool tra cứu giọng/preset, so that tôi biết trợ lý đang làm việc thay vì chờ màn hình đứng yên.
3. Là một người dùng, tôi muốn UI tự điền sẵn các trường Gemini vừa tối ưu (**Bài thơ**, **Tên bài**, **Tác giả**, **Giọng**, **Style**, **Preset nhịp**, **Preset mix**, **Nhạc nền**, **Dẫn thơ**, **Respell**, số **Take**) và tự chạy **Xem trước (0đ)**, so that tôi thấy ngay **Văn bản đọc** và chi phí dự kiến mà không phải copy-paste thủ công.
4. Là một người dùng, tôi muốn có nút **Hoàn tác** ngay trên thẻ hành động của lượt chat vừa áp dụng lên Form, so that nếu tôi đổi ý, tôi có thể quay lại nguyên trạng Form trước lượt chat đó chỉ bằng một cú bấm.
5. Là một người dùng, tôi muốn thấy rõ chi phí USD ước tính của từng lượt chat và tổng chi phí chat trong phiên, so that tôi kiểm soát được ngân sách tương tự cost meter của **Job**.

### B. Tối ưu Prompt, Chọn Giọng & Xử lý Bài thơ dài

6. Là một người dùng, tôi muốn dán một **Bài thơ** và mô tả tự nhiên như *"đọc giọng nam trầm 65 tuổi hồi tưởng về cuộc chiến, có nhạc nền trầm lắng"*, so that Gemini tự viết **Style** chuẩn sắc thái cảm xúc (tách bạch đặc điểm nhân khẩu học của **Giọng** theo `GLOSSARY.md`), soạn **Dẫn thơ** và chọn **Preset mix**/**Nhạc nền**/**Preset nhịp** phù hợp.
7. Là một người dùng, tôi muốn Gemini tự tra cứu cả `presets/voices.yaml` lẫn catalog giọng `vi-VN` của **Provider** (lọc theo `gender`/`pitch`), so that ngay cả khi `voices.yaml` chưa lưu giọng nam, trợ lý vẫn tìm được đúng **Giọng** nam trầm từ catalog và điền tạm vào dropdown UI để **Render**.
8. Là một người dùng, tôi muốn khi tôi dán một **Bài thơ** vượt ngưỡng `32 Dòng` hoặc `280 Tiếng` (ví dụ toàn bài *Tây Tiến* 34 **Dòng**), Gemini tự phát hiện giới hạn và gợi ý trích đoạn tiêu biểu hoặc cách chia **Khổ** 4–8 **Dòng** trước khi áp lên Form, so that **Render** không bị lỗi giới hạn.

### C. Kích hoạt TTS & Hậu kỳ Job qua Xác nhận

9. Là một người dùng, tôi muốn mọi hành động sinh audio hoặc đổi thành phẩm (**Render**, **Remix**, chọn **Take**, **Regenerate Dẫn thơ**) luôn hiển thị thẻ xác nhận rõ ràng trong bong bóng chat (kèm tóm tắt cấu hình / chi phí dự kiến nếu có), so that tôi chỉ tốn phí API TTS/ASR khi tự tay bấm **Render ngay**.
10. Là một người dùng đã **Render** xong một **Job**, tôi muốn chat tiếp với Gemini về **Job** đang mở (ví dụ: *"Take 2 hơi nhanh, đổi nhạc sang Thiền trầm và chọn Take 1 để remix lại"*), so that Gemini đọc trạng thái **Take**/**Score**/lỗi của **Job** và đưa nút xác nhận **Chọn Take & Remix** ngay trong chat.

### D. Lưu trữ Lịch sử Hội thoại theo Job

11. Là một người dùng bắt đầu ở trạng thái *"Bản thảo mới"* (chưa có `job_id`), tôi muốn cuộc trò chuyện vẫn được lưu tạm trên server theo `session_id` và tự động gắn vào `jobs/<job_id>/chat.json` ngay khi tôi bấm **Render**, so that toàn bộ quá trình lên ý tưởng không bị mất sau khi tạo **Job**.
12. Là một người dùng mở lại một **Job** từ **Lịch sử Render**, tôi muốn khung chat tự nạp lịch sử `jobs/<job_id>/chat.json` của **Job** đó và giữ ngữ cảnh **Job** đang chọn, so that tôi có thể xem lại các prompt đã trao đổi và tinh chỉnh tiếp.
13. Là một người dùng, tôi muốn có nút **Cuộc trò chuyện mới** trong drawer chat để bắt đầu luồng trao đổi mới sạch sẽ bất cứ lúc nào.

## Implementation Decisions

### 1. Chat Provider & Cấu hình (`pipeline/config.py`, `presets/providers.yaml`, `pipeline/chat.py`, `pipeline/provider.py`)

- **Cấu hình `gemini.chat`:**
  - Thêm mục `gemini.chat` trong `presets/providers.yaml` (cùng bảng giá `pricing`, `max_output_tokens`, `temperature`) với model mặc định (hoặc override qua biến môi trường `CHAT_MODEL`, `CHAT_TEMPERATURE`, `CHAT_MAX_OUTPUT_TOKENS`; nếu `CHAT_MODEL` không set trong `.env` thì đọc `gemini.chat.model` và fallback về `TEXT_MODEL` / `gemini.text.model`).
  - Dùng chung `GEMINI_API_KEY` và `gemini_base_url()`.
- **Adapter tách biệt (`ChatProvider`):**
  - Định nghĩa `ChatProvider` ABC và đăng ký qua registry (`register_chat`, `make_chat`, `available_chat`) trong `pipeline/provider.py`, giữ nguyên triết lý `ADR-0008` (pipeline/API không gọi SDK trực tiếp).
  - `GeminiChatProvider` gọi endpoint `POST {base_url}/v1beta/models/{model}:streamGenerateContent?alt=sse` bằng `httpx.AsyncClient`, hỗ trợ:
    - `systemInstruction` (chứa vai trò trợ lý đọc thơ tiếng Việt, thuật ngữ `GLOSSARY.md`, quy tắc tách **Giọng** vs **Style**, giới hạn `32 Dòng`/`280 Tiếng`, và nguyên tắc không tự ý chạy TTS khi chưa xác nhận).
    - Multi-turn `contents` (`user`, `model` kèm `functionCall`, `user`/`function` kèm `functionResponse`).
    - `tools` (`functionDeclarations`) theo Gemini REST schema.
    - Parse SSE stream (`data: {...}\n\n`) để trích từng text delta chunk, `functionCall` parts, `usageMetadata`, `responseId`, và tính `Cost` ước tính theo bảng giá `config.chat_pricing()`.
  - `FakeChatProvider` trong `pipeline/fakes.py` (đăng ký `"fake"`) hỗ trợ kịch bản scripted multi-turn / tool-call / streaming chunks để kiểm thử API hoàn toàn offline không chạm mạng.

### 2. Kiến trúc Tool Calling & Điều khiển UI (`pipeline/chat_tools.py`)

Gemini được cấp hai nhóm function declaration chạy trên server trong vòng lặp tool loop (giới hạn tối đa `MAX_TOOL_ROUNDS = 5` mỗi lượt để tránh vòng lặp vô hạn):

- **Nhóm A — Tool đọc ngữ cảnh (Server-executed, 0đ, không đổi trạng thái UI):**
  1. `get_studio_context()`: Trả về trạng thái hiện tại của Form UI (do client gửi lên trong request chat), danh sách **Preset nhịp**, **Preset mix**, danh mục **Giọng** đã lưu (`voices.yaml`), danh sách track nhạc nền trong `music/`, và thông tin tóm tắt **Job** đang mở (nếu có `job_id`: `state`, `takes[]` với `score`/`asr_status`/`selected`, `intro`, `errors`, `final`).
  2. `search_voice_catalog(gender?, pitch?)`: Truy vấn danh sách giọng `vi-VN` từ `voice_catalog_fetcher` (nếu có trong app state/tests) hoặc `list_voices(config, language_code="vi-VN", gender=..., pitch=...)` (khi có `GEMINI_API_KEY`). Trả về tối đa ~20 ứng viên kèm `id`, `display_name`, `gender`, `pitch`, `description`/`notes`, `saved`.
  3. `preview_poem_settings(poem, title?, author?, rhythm?, respell?, apply_global_respell?, speech_text?, takes?)`: Gọi trực tiếp `normalize()` + `validate_poem_limits()` (0đ) để kiểm tra xem **Bài thơ** có vượt `32 Dòng` / `280 Tiếng` hay chứa tag không hợp lệ không, trả về `line_count`, `syllable_count`, `meter`, `estimated_duration_s`, `estimated_cost_usd` hoặc lỗi validation để Gemini tự điều chỉnh/đề xuất trích đoạn trước khi trả lời người dùng.

- **Nhóm B — Tool tác động UI (Collected as structured UI Actions gửi về Frontend):**
  1. `update_composer_form(poem?, title?, author?, voice?, voice_label?, voice_gender?, voice_pitch?, style?, rhythm?, mix_preset?, music?, takes?, intro_enabled?, intro_text?, intro_style?, respell?, apply_global_respell?, bypass_cache?)`:
     - Backend validate các tham số hợp lệ (`rhythm` thuộc `rhythm_book`, `mix_preset` thuộc `mix_book`, `takes` trong `1..takes_max`, `voice_id` hợp lệ theo `validate_voice_id`, `music` hợp lệ nếu có, `respell` hợp lệ).
     - Ghi nhận action `apply_form_patch` trả về Frontend qua SSE event. Backend trả tool result `"ok"` kèm cảnh báo nếu bài thơ chưa đạt/vượt giới hạn để Gemini xử lý tiếp trong cùng lượt nếu cần.
  2. `request_render_confirmation(summary, estimated_cost_usd?)`:
     - Không gọi `/api/render` từ server. Thu thập action `confirm_action` với `kind: "render"` kèm tóm tắt cấu hình để Frontend hiển thị nút **Render ngay** trong bong bóng chat.
  3. `request_job_action_confirmation(action, summary, take_index?, mix_preset?, music?, intro_text?, intro_style?)`:
     - Dùng cho hậu kỳ **Job** đang mở (`action` thuộc `"select_take" | "remix" | "retry_intro"`).
     - Thu thập action `confirm_action` tương ứng để Frontend hiển thị nút xác nhận (**Chọn Take & Remix** / **Remix ngay** / **Tạo lại Dẫn thơ**).

### 3. Lưu trữ Hội thoại (`pipeline/chat_store.py`)

- **Vị trí file & An toàn đường dẫn:**
  - Draft sessions (chưa gắn **Job**): lưu tại `jobs/_chat_sessions/<session_id>.json` (validate `session_id` bằng regex an toàn tương tự `resolve_job_dir`, chặn tuyệt đối path traversal; dùng `_chat_sessions` không trùng pattern `job-*` của `pipeline/recent.py`).
  - Job chat: lưu tại `jobs/<job_id>/chat.json` (dùng `resolve_job_dir(jobs_root, job_id)` để bảo đảm **Job** hợp lệ).
  - Ghi file atomic (temp file + `os.replace`) với lock theo session/job.
- **Schema JSON thống nhất (`schema_version: 1`):**
  - `session_id`, `job_id` (nullable), `created_at`, `updated_at`, `created_by` (nếu OIDC bật, kế thừa mô hình owner của `app.py`), `total_cost_usd`, `messages[]`.
  - Mỗi message lưu: `id`, `role` (`"user" | "assistant"`), `text`, `created_at`, `model`, `cost_usd`, `usage` (`input_tokens`, `output_tokens`), `tool_calls[]` (tóm tắt tool đã gọi), `ui_actions[]`, `pending_confirmation` (nullable, gồm trạng thái `status: "pending" | "executed" | "dismissed"`), và `gemini_parts` (hoặc cấu trúc chuẩn để tái dựng multi-turn `contents` chính xác).
- **Gắn Session với Job khi Render:**
  - `RenderRequest` thêm field tuỳ chọn `chat_session_id: str | None = None`.
  - Khi `POST /api/render` tạo thành công `job_id`, nếu có `chat_session_id` hợp lệ và file `jobs/_chat_sessions/<session_id>.json` tồn tại (và khớp quyền nếu OIDC bật), di chuyển/ghi nội dung sang `jobs/<job_id>/chat.json` (cập nhật `job_id`), và trả thêm `chat_session_attached: true` trong response `202`.
  - Khi `DELETE /api/jobs/{job_id}` chạy, thư mục `jobs/<job_id>/` bị xoá nên `chat.json` tự động dọn sạch theo **Job**.

### 4. API Contracts

- **`POST /api/chat/stream` (SSE `text/event-stream`):**
  - Request JSON (`ChatStreamRequest`):
    - `message: str` (non-empty)
    - `session_id: str | None = None` (nếu rỗng và không có `job_id`, server tự cấp `session_id` mới)
    - `job_id: str | None = None` (nếu đang mở **Job** cụ thể, đọc/ghi trực tiếp `jobs/<job_id>/chat.json`)
    - `form_state: dict` (snapshot hiện tại của Composer form trên UI để Gemini biết người dùng đang soạn gì)
  - SSE Events phát lần lượt:
    - `event: session` → `{ session_id, job_id }`
    - `event: tool_status` → `{ tool, status: "running" | "done" | "error", label }` (hiển thị trạng thái đang tra cứu giọng/kiểm tra bài thơ)
    - `event: delta` → `{ text }` (từng đoạn text stream từ Gemini)
    - `event: ui_actions` → `{ actions: [...] }` (ví dụ `{ type: "apply_form_patch", patch: {...} }`)
    - `event: confirmation` → `{ confirmation: { id, kind, summary, payload, status: "pending" } }`
    - `event: done` → `{ message_id, text, cost_usd, total_cost_usd, usage, session_id, job_id }`
    - `event: error` → `{ detail, code? }`
- **`GET /api/chat/sessions/{session_id}`:** Tải lại lịch sử hội thoại bản nháp (404 nếu chưa tồn tại).
- **`GET /api/jobs/{job_id}/chat`:** Tải lịch sử `jobs/<job_id>/chat.json` của **Job** (trả `{ job_id, messages: [], total_cost_usd: 0.0 }` nếu **Job** cũ chưa từng chat).
- **`POST /api/chat/confirmations/{confirmation_id}` (hoặc cập nhật qua `POST /api/jobs/{job_id}/chat/confirmations/{confirmation_id}` / `session_id`):** Đánh dấu thẻ xác nhận là `"executed"` hoặc `"dismissed"` sau khi UI thực hiện xong hành động (để tải lại trang không hiện lại nút bấm đã thực thi nếu không muốn, hoặc giữ badge "Đã thực hiện").
- **`POST /api/render`:** Mở rộng `RenderRequest` thêm `chat_session_id: str | None = None`.

### 5. UI Console Interactions (`index.html`, `app.js`, `chat.js`, `api.js`, `styles.css`)

- **Topbar & Drawer:**
  - Nút **Trợ lý Gemini** ở `.topbar-right` (có phím tắt tuỳ chọn và badge trạng thái khi đang stream).
  - Drawer trượt từ phải (`#chat-drawer`, tái sử dụng pattern modal/drawer của `#history-drawer`) với:
    - Header: Tiêu đề + nhãn ngữ cảnh (`Bản thảo mới` hoặc tên/ID **Job** đang mở) + badge tổng chi phí chat + nút **Cuộc trò chuyện mới** + nút Đóng.
    - Vùng danh sách tin nhắn: hiển thị user prompt, assistant markdown/text cơ bản (an toàn XSS qua `escapeHtml`), chip trạng thái tool đã chạy (vd. *"Đã tra cứu catalog giọng nam trầm"*), badge chi phí lượt chat, thẻ **Đã cập nhật Form** kèm nút **Hoàn tác**, và thẻ xác nhận **Render ngay** / **Remix ngay** / **Chọn Take #N**.
    - Gợi ý nhanh (starter chips khi hội thoại trống), ô nhập prompt đa dòng (Enter để gửi, Shift+Enter xuống dòng) và nút Gửi / Dừng.
- **Tích hợp Giọng tạm từ Catalog:**
  - Khi `apply_form_patch` có `voice` chưa xuất hiện trong `#voice-select`, UI tự chèn `<option data-catalog-temp="true">` với nhãn từ `voice_label` (hoặc `voice_id` + badge *"Catalog (tạm)"*), chọn option đó, và cập nhật trạng thái nút nghe thử mẫu (chỉ enable nếu `sample_available`).
- **Tích hợp Undo & Auto-Preview:**
  - Trước khi áp `apply_form_patch`, UI chụp snapshot trạng thái Composer hiện tại (bao gồm `speechText`, `speechTextEdited`, `rhythmConfig`, `respell`, `voice`, v.v.) gắn với `message_id` đó để nút **Hoàn tác** khôi phục chính xác.
  - Sau khi áp patch vào Form, nếu trường `poem` không rỗng, UI tự gọi `runPreview()` (`POST /api/preview`) để cập nhật khung **Preview (0đ)**.
- **Liên kết Session ↔ Job:**
  - Lưu `chatSessionId` hiện tại trong `sessionStorage` (hoặc tái nạp từ server qua query/state) khi đang soạn thảo mới; khi `startRender()` được gọi (dù bấm từ nút **Render** gốc hay nút **Render ngay** trong chat), truyền kèm `chat_session_id`. Khi Job mới được tạo và load vào UI, tự động chuyển ngữ cảnh chat sang `job_id` đó.
  - Khi người dùng chọn một Job cũ từ **Lịch sử Render**, tự động fetch `GET /api/jobs/{job_id}/chat` để đồng bộ khung chat theo **Job** đang xem.

## Testing Decisions

- **Seam 1 (HTTP / API Integration qua `create_app` + `TestClient`):**
  - Inject `FakeChatProvider` (hỗ trợ streaming delta + scripted tool calls) và `voice_catalog_fetcher` giả lập vào `create_app(..., chat_provider=...)`.
  - Kiểm thử:
    1. `POST /api/chat/stream` phát đúng chuỗi SSE events (`session`, `tool_status`, `delta`, `ui_actions`, `confirmation`, `done`) và tính `cost_usd`.
    2. Tool loop gọi `search_voice_catalog` + `preview_poem_settings` + `update_composer_form` + `request_render_confirmation`, đảm bảo **không** tự tạo Job / không gọi `TTSProvider` nếu chưa gọi `POST /api/render`.
    3. Validation an toàn: từ chối `session_id` / `job_id` path traversal (`400`), kiểm tra quyền OIDC khi bật auth.
    4. Lưu lịch sử nháp ở `jobs/_chat_sessions/<session_id>.json`, di chuyển sang `jobs/<job_id>/chat.json` khi `POST /api/render` kèm `chat_session_id`, và nạp lại qua `GET /api/jobs/{job_id}/chat`.
- **Seam 2 (Gemini Chat Provider HTTP Contract qua `httpx.MockTransport`):**
  - Kiểm thử `GeminiChatProvider` gửi đúng payload `systemInstruction`, `contents`, `tools` tới `:streamGenerateContent?alt=sse`, parse đúng multi-chunk SSE JSON (bao gồm text delta, `functionCall`, `usageMetadata`), xử lý lỗi HTTP 4xx/5xx/429 fail-fast hoặc retry hợp lệ, và tính `Cost` theo `presets/providers.yaml`.
- **Seam 3 (UI Pure Logic ESM qua `node --test`):**
  - Kiểm thử pure helper functions trong module UI mới (`chat_core.js` / `core.js`): parse SSE stream chunk, áp `apply_form_patch` & chụp/khôi phục snapshot **Hoàn tác**, chèn option giọng tạm từ catalog vào danh sách giọng, build `RenderRequest` kèm `chat_session_id`.

## Out of Scope

- Tự động gọi **Audition** TTS hoặc tự ghi đè file `presets/voices.yaml` từ trong chat mà không qua thao tác lưu của người dùng.
- Upload file âm thanh hoặc file văn bản trực tiếp vào khung chat (người dùng dán văn bản **Bài thơ** vào ô chat hoặc soạn ở Composer).
- Hỗ trợ nhà cung cấp chat ngoài Gemini direct (`ADR-0009`).
- Thay đổi manifest `schema_version: 2` của `manifest.json` (lịch sử chat nằm ở file `chat.json` riêng cạnh manifest).

## Further Notes

- Thuật ngữ UI và system prompt của Gemini phải tuân thủ `GLOSSARY.md` (dùng **Bài thơ**, **Dòng**, **Khổ**, **Tiếng**, **Văn bản đọc**, **Dẫn thơ**, **Giọng**, **Style**, **Take**, **Preset nhịp**, **Preset mix**, **Remix**, **Final**, **Score**, **Auto-pick**).
- Cần giữ pass 100% toàn bộ test hiện có (`pytest` và `node --test`) ở mỗi pha triển khai.

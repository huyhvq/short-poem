# 09: API preview + điều khiển Take/intro

**What to build:** Người dùng xem trước 0đ trước khi render; đổi Take hoặc Preset mix để remix miễn phí; render thêm Take vào Job hiện tại; gợi ý và retry Dẫn thơ.

**Blocked by:** 02 — CLI preview + Preset nhịp; 08 — API render + SSE

**Status:** ready-for-agent

- [ ] `normalize-preview` trả Văn bản đọc, Pause plan và estimated cost; không gọi provider.
- [ ] Select Take + Preset mix → remix từ cache, không gọi TTS; manifest cập nhật selected take và Final.
- [ ] Append Take chỉ sinh đúng số Take được yêu cầu, nối vào Job hiện tại, không làm lại phần đã xong.
- [ ] Intro suggest trả draft; intro retry chỉ retry intro rồi resume mix.
- [ ] Lỗi mix/intro trả state `partial` hoặc `failed` kèm error rõ; Take được giữ.
- [ ] API test cho các luồng trên với fake provider.

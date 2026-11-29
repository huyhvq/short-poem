# 06: Dẫn thơ — gợi ý, render, retry

**What to build:** Người dùng xin gợi ý Dẫn thơ, sửa lại rồi render cùng Giọng/Style với Bài thơ; Dẫn thơ ghép với bài bằng 0,9 giây im lặng. Tắt được; nếu Dẫn thơ lỗi thì giữ Take và chỉ retry intro.

**Blocked by:** 01 — Provider core; 03 — Job store

**Status:** ready-for-agent

- [ ] Suggest trả draft ≤35 từ, 1–3 câu, chỉ dùng title/author/Bài thơ, không bịa tiểu sử và không sáo rỗng.
- [ ] Suggest không tự render và không tự gọi TTS.
- [ ] Render Dẫn thơ dùng đúng nội dung người dùng đã sửa, cùng Giọng và Style với Bài thơ.
- [ ] Ghép Dẫn thơ → 0,9 giây im lặng → Bài thơ.
- [ ] Tắt Dẫn thơ: không gọi text/TTS intro và Job không có điều kiện fail intro.
- [ ] Dẫn thơ lỗi: Job `failed` nhưng giữ các Take; retry intro rồi resume mix.
- [ ] Config chọn text provider/model; transient retry dùng policy chung.

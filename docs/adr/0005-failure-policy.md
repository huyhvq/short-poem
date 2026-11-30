# Best-effort jobs with explicit intro failure

**Job** dùng state `queued/running/partial/done/failed`. Lỗi transient (429, 500/502/503/504, timeout) được retry tối đa 2 lần, chỉ stage đó; 429 đọc `retryDelay` trong body, ngắn thì clamp 1–8 giây, còn quota ngày hoặc `retryDelay` > 8 giây thì fail-fast; **Take** hard-fail vẫn được giữ nhưng loại khỏi **Auto-pick**; ASR lỗi khiến take thành **Unscored** chứ không fail job; nếu tất cả take hard-fail, UI vẫn hiện best-effort kèm lý do. Riêng **Dẫn thơ** lỗi thì job `failed`, nhưng các take đã sinh vẫn được giữ và có thể retry intro rồi resume mix. Không auto-heal (không tự render lại take hard-fail).

## Consequences

- Không bao giờ tự tiêu thêm tiền ngoài số take người dùng yêu cầu.
- UI phải hiển thị trạng thái từng stage và lỗi riêng, không chỉ một thông báo chung.
- Job `failed` vì intro vẫn có thể tiếp tục mà không gọi lại TTS cho bài thơ.

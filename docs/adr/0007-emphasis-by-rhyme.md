Status: superseded by ADR-0012

# Emphasis by rhyme syllable, not word segmentation

Auto **Nhấn** là **Tiếng** cuối của mỗi **Dòng** (vị trí gieo vần), được viết HOA trong **Văn bản đọc**. Người dùng có thể override bằng cách chọn một span trong preview; normalizer viết HOA đúng span đó. Không dùng word tokenizer ở Phase 1 vì segmentation tiếng Việt không đáng tin và có thể tách compound; LLM gợi ý nhấn để sau.

## Consequences

- Mỗi **Dòng** có tối đa một **Nhấn** mặc định.
- Nếu **Tiếng** cuối là hư từ, người dùng override.
- Không phụ thuộc underthesea/pyvi.

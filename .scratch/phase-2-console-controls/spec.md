Status: ready-for-agent

# Phase 2 Console Controls: Văn bản đọc & Respell 2 tầng, Kho nhạc & Remix, Retry Score & Quản lý Job, Đa Giọng & Audition

## Problem Statement

Hiện tại người dùng Console đã có thể nhập **Bài thơ**, xem **Pause plan**, chọn **Preset nhịp**, gợi ý **Dẫn thơ** và **Remix** một phần, nhưng 4 nút thắt thực tế đang buộc người dùng phải xuống CLI hoặc sửa tay config ngoài giao diện:

1. **Không kiểm soát được từng chữ TTS sẽ đọc trước khi tốn tiền:** CLI và module chuẩn hoá đã có **Respell** cho từ Hán-Việt/tên riêng/từ khó đọc, nhưng UI chưa có chỗ khai báo **Respell** (cả dùng chung lẫn riêng cho từng **Bài thơ**) và cũng chưa cho phép sửa tay trực tiếp **Văn bản đọc** (`<short pause>`, `<breath>`, `<sigh>`, viết HOA **Nhấn**, ngắt chữ) sau khi bấm Preview.
2. **Nhạc nền bị khoá cứng một bài mặc định:** Tuy backend đã chấp nhận tham số nhạc nền theo **Job**, UI vẫn dùng cố định một file nhạc mặc định trong `.env` nên không thể chọn bài nhạc hợp tâm trạng từng **Bài thơ**, không upload/nghe thử kho nhạc được, và thao tác đổi **Preset mix** lại ép `selected_mode` thành `override` thay vì giữ **Auto-pick**.
3. **Bế tắc khi chấm điểm ASR lỗi hoặc danh sách Job phình to:** Nếu stage **Score** gặp lỗi ASR làm các **Take** rơi vào **Unscored** (hoặc người dùng chỉnh lại ngưỡng chấm), UI chưa có nút chạy lại **Score** trên các file audio **Take** sẵn có (0đ TTS), đồng thời danh sách **Job** gần đây thiếu lọc/tìm kiếm và không có thao tác xoá **Job** cũ.
4. **Bị bó hẹp ở một Giọng nữ Bắc duy nhất:** Chính sách Phase 1 trước đây (`ADR-0004`) khoá một giọng nữ trầm; việc thử giọng nam hay giọng miền Trung/Nam phải chạy script CLI riêng, lọc cứng `female/low`, không nghe thử hay lưu `f0_band` trên UI được, và pipeline chấm **Score** hiện vẫn đọc `f0_band` của giọng mặc định thay vì **Giọng** thực tế của **Job**.

## Solution

Mở rộng Console và API thành bộ điều khiển đầy đủ trên nền pipeline sẵn có (`ADR-0010`, `ADR-0011`), giữ nguyên **Job** manifest làm nguồn chân lý:

1. **Kiểm soát 100% Văn bản đọc (2 tầng Respell + Sửa tay):** Cho phép người dùng cấu hình từ điển **Respell** dùng chung (Global) trên server áp dụng cho cả Web lẫn CLI, đồng thời thêm/ghi đè **Respell** riêng theo từng **Job** (kể cả tắt ngoại lệ một từ Global bằng `Từ = Từ`). Sau khi xem Preview (0đ), người dùng có thể sửa tay trực tiếp **Văn bản đọc** với trạng thái ghi đè tường minh và nút quay lại bản chuẩn hoá; Preview tự cảnh báo nếu số **Tiếng** lệch baseline.
2. **Kho nhạc nền & Remix 0đ tách bạch:** Biến thư mục nhạc nền trên server thành thư viện chọn/nghe thử/upload/xoá an toàn trên UI; lưu đường dẫn nhạc tương đối theo **Job**; và tách **Remix** (đổi **Preset mix** hoặc nhạc nền với giá 0đ) thành thao tác độc lập giữ nguyên chế độ chọn **Take** hiện tại (`auto`/`override`/`best_effort`) và giữ nguyên bài nhạc của **Job** qua mọi thao tác điều khiển.
3. **Chấm lại Score & Quản trị Job cũ:** Bổ sung nút **Chấm lại Score** tái sử dụng transcript ASR sẵn có (mặc định chỉ gọi ASR cho **Take** chưa có transcript / **Unscored**, kèm tuỳ chọn ép gọi lại ASR toàn bộ), chấm đúng `f0_band` theo **Giọng** của **Job**, cập nhật **Auto-pick** và tự **Remix** lại **Final** khi cần; đồng thời bổ sung tìm kiếm/lọc theo trạng thái và xoá **Job** cũ (giữ cache TTS dùng chung).
4. **Đa Giọng & Audition ngay trên UI:** Mở catalog **Giọng** (`vi-VN` nam/nữ, đa vùng miền) từ cấu hình giọng đã hiệu chuẩn `f0_band`, hỗ trợ phát nghe thử 0đ các mẫu có sẵn, và cung cấp ngăn khám phá/audition giọng mới trực tiếp từ **Provider** (nghe 1 câu mẫu, tự đo F0 và gợi ý `f0_band`, lưu và hot-reload ngay để dùng luôn không cần khởi động lại server).

## User Stories

### A. Văn bản đọc & Respell 2 tầng

1. As a người dùng Console, I want to nhập danh sách cặp **Respell** dùng chung (Global) ngay trên giao diện và lưu lâu dài trên server, so that các từ Hán-Việt/tên riêng quen thuộc tự động được sửa cách đọc ở mọi **Bài thơ** mới lẫn khi chạy CLI.
2. As a người dùng Console, I want to nhập các cặp **Respell** riêng cho **Bài thơ** hiện tại, so that cách đọc đặc thù chỉ áp dụng cho **Job** này mà không làm bẩn bộ quy tắc dùng chung.
3. As a người dùng Console, I want to ghi đè hoặc bỏ qua một quy tắc **Respell** Global ngay trong cấu hình của bài hiện tại (ví dụ đặt `Từ = Từ`), so that cùng một mặt chữ có thể đọc khác nhau tuỳ ngữ cảnh bài thơ.
4. As a người dùng Console, I want to xem danh sách các quy tắc **Respell** đang hợp nhất (Global + Theo bài, phân biệt rõ nguồn nào đang thắng) ở bước Preview (0đ), so that tôi biết chắc quy tắc nào sẽ tác động lên **Văn bản đọc**.
5. As a người dùng hệ thống, I want to chạy **Respell** chỉ trong một lượt thay thế duy nhất trước bước **Nhấn**, so that kết quả đổi từ thứ nhất không vô tình kích hoạt nhầm một quy tắc **Respell** thứ hai gây biến dạng chữ.
6. As a người dùng Console, I want to bấm **Xem trước (0đ)** để sinh **Văn bản đọc** từ **Văn bản gốc**, **Preset nhịp**, **Nhấn** và **Respell**, so that tôi có bản nền chuẩn xác trước khi quyết định có sửa tay thêm hay không.
7. As a người dùng Console, I want to chuyển vùng **Văn bản đọc** sang chế độ chỉnh sửa trực tiếp ngay trong bảng Preview, so that tôi có thể tự thêm/bớt tag như `<short pause>`, `<long pause>`, `<breath>`, `<sigh>`, đổi dấu câu hoặc viết HOA từ cần **Nhấn** ở từng vị trí chính xác.
8. As a người dùng Console, I want to thấy badge trạng thái rõ ràng khi đang dùng **Văn bản đọc** sửa tay cùng nút *"Tạo lại từ Normalize"*, so that việc đổi **Preset nhịp** hay **Respell** không âm thầm xoá mất phần tôi vừa sửa tay.
9. As a người dùng Console, I want to được hệ thống tự động giữ nguyên **Văn bản đọc** sửa tay khi bấm **Gợi ý Dẫn thơ** hoặc chỉnh **Preset mix** / **Nhạc nền**, so that công sức tinh chỉnh lời đọc bài thơ không bị mất trước khi bấm **Render**.
10. As a người dùng Console, I want to nhận cảnh báo ngay ở Preview (0đ) nếu **Văn bản đọc** sửa tay làm thay đổi số **Tiếng** so với **Văn bản gốc**, so that tôi biết trước việc **Score** sẽ chuyển sang chế độ đếm khoảng lặng dự phòng thay vì khớp từng từ.
11. As a người dùng Console, I want to gửi đúng **Văn bản đọc** sửa tay (hoặc cặp **Respell** hợp nhất) khi bấm **Render**, so that mọi **Take** của **Job** đều đọc chính xác 100% chuỗi chữ mà tôi đã duyệt và lưu dấu vết lại trong manifest.
12. As a người dùng mở lại **Job** cũ, I want to khôi phục lại cấu hình **Respell** theo bài và biết **Job** đó đã dùng bản chuẩn hoá hay **Văn bản đọc** sửa tay, so that tôi có thể render lại hoặc chỉnh tiếp dễ dàng.
13. As a người dùng CLI, I want to cấu hình CLI tự nạp **Respell** Global và hỗ trợ truyền cờ tắt/ghi đè tương tự UI, so that kết quả đọc giữa CLI và Console đồng nhất.

### B. Kho nhạc nền & Remix (0đ)

14. As a người dùng Console, I want to thấy danh sách toàn bộ file nhạc nền hiện có trong thư mục nhạc của server ngay trong form cấu hình **Job** và bảng điều khiển **Final**, so that tôi dễ dàng chọn bài nhạc hợp tông từng **Bài thơ**.
15. As a người dùng Console, I want to bấm phát nghe thử từng bài nhạc nền ngay trên trình duyệt (0đ) trước khi **Render** hoặc **Remix**, so that tôi kiểm tra được âm sắc, tiết tấu của nhạc mà không phải mở thư mục máy chủ.
16. As a người dùng Console, I want to upload file nhạc nền mới (`.mp3`, `.m4a`, `.wav`, `.flac`, `.ogg`) trực tiếp từ giao diện web, so that tôi bổ sung được kho nhạc mới mà không cần copy file thủ công vào container/server.
17. As a người dùng Console, I want to thấy thông báo lỗi rõ ràng nếu file upload sai định dạng, vượt dung lượng cho phép hoặc tên file không an toàn, và tự động tránh đè file trùng tên, so that kho nhạc luôn sạch và an toàn.
18. As a người dùng Console, I want to xoá các file nhạc phụ đã upload không còn dùng tới (trong khi file nhạc mặc định hệ thống được bảo vệ), so that danh sách chọn nhạc không bị rác.
19. As a người dùng Console, I want to đổi **Preset mix** hoặc đổi bài nhạc nền rồi bấm **Remix (0đ)** trên một **Job** đã render mà không tạo lại **Take**, so that tôi thử nhiều phối khí miễn phí.
20. As a người dùng Console, I want to thấy **Remix** giữ nguyên chế độ chọn **Take** hiện tại (`auto`, `best_effort`, hay `override`) nếu tôi không bấm chọn **Take** khác, so that việc chỉ đổi nhạc hay đổi **Preset mix** không làm mất trạng thái **Auto-pick** của **Job**.
21. As a người dùng Console, I want to thấy bài nhạc nền riêng của **Job** được giữ nguyên khi tôi **Retry Dẫn thơ**, **Remix** chỉ đổi **Preset mix**, hoặc chọn **Take** khác, so that hệ thống không tự quay về bài nhạc mặc định trong `.env`.
22. As a người dùng Console, I want to không thể chọn nhầm đường dẫn file tuỳ ý nằm ngoài thư mục nhạc của server qua API, so that ứng dụng local luôn an toàn trước input sai lệch.

### C. Chấm lại Score & Quản lý Job cũ

23. As a người dùng Console, I want to bấm nút **Chấm lại Score** trên một **Job** đã có **Take** khi stage **Score** bị lỗi hoặc có **Take** ở trạng thái **Unscored**, so that tôi cứu được việc chấm điểm và **Auto-pick** mà không mất tiền render lại TTS.
24. As a người dùng Console, I want to mặc định thao tác **Chấm lại Score** tái sử dụng các transcript ASR đã lưu từ lần trước (0đ) và chỉ gọi **Provider** ASR cho những **Take** chưa có transcript, so that tôi không phải trả tiền ASR lặp lại cho các **Take** đã chấm thành công.
25. As a người dùng Console, I want to đánh dấu tuỳ chọn *"Ép gọi lại ASR cho tất cả Take"* khi chạy lại **Score**, so that tôi có thể chấm lại từ đầu nếu nghi ngờ lần nhận dạng trước bị sai hoặc vừa đổi cấu hình ASR.
26. As a người dùng Console, I want to hệ thống dùng đúng `f0_band` của **Giọng** thực tế được lưu trong **Job** mỗi khi chấm **Score** (cả lúc render ban đầu, lúc append **Take**, lẫn lúc chấm lại), so that các giọng nam hay giọng nữ cao không bị chấm trượt cao độ theo giọng mặc định cũ.
27. As a người dùng Console, I want to sau khi **Chấm lại Score**, nếu **Job** chưa bị `override` chọn **Take** thủ công thì **Auto-pick** được cập nhật và **Final** tự động được **Remix** lại theo **Take** thắng mới (trừ khi **Dẫn thơ** đang lỗi theo `ADR-0005`), so that audio cuối cùng luôn đồng bộ với bảng điểm mới nhất.
28. As a người dùng Console, I want to thấy bảng lỗi và chi phí ASR phát sinh (nếu có) cập nhật ngay trong **Job** sau khi **Chấm lại Score**, so that cost meter và log chẩn đoán luôn trung thực.
29. As a người dùng Console, I want to tìm kiếm danh sách **Render gần đây** theo **Tên bài**, tác giả, hoặc **Job ID**, so that tôi nhanh chóng mở lại đúng bài giữa hàng chục lần render cũ.
30. As a người dùng Console, I want to lọc danh sách **Render gần đây** theo trạng thái (`done`, `partial`, `failed`, `running`), so that tôi tìm ngay được các **Job** lỗi cần xử lý hoặc các bản hoàn chỉnh.
31. As a người dùng Console, I want to bấm nút **Xoá** trên một **Job** cũ ở danh sách **Render gần đây** (có hộp thoại xác nhận trước khi xoá), so that tôi dọn gọn dung lượng ổ đĩa cho các lần thử nghiệm không giữ lại.
32. As a người dùng Console, I want to nhận phản hồi lỗi rõ ràng (409) nếu cố xoá một **Job** đang xếp hàng hoặc đang render, và yên tâm rằng các **Job** khác hay cache TTS dùng chung vẫn giữ nguyên sau khi xoá một **Job**, so that dữ liệu đang chạy hoặc cache tiết kiệm chi phí không bao giờ bị phá hỏng.

### D. Đa Giọng đọc & Audition trên UI

33. As a người dùng Console, I want to chọn **Giọng** đọc từ danh sách nhiều giọng đã cấu hình (bao gồm giọng nữ/nam, Bắc/Trung/Nam kèm mô tả và nhãn giới tính/cao độ), so that mỗi **Bài thơ** có thể cất lên bằng màu giọng phù hợp nhất.
34. As a người dùng Console, I want to bấm nút **Nghe thử** ngay cạnh dropdown **Giọng** (phát file mẫu đã lưu từ trước ở mức giá 0đ nếu có), so that tôi phân biệt nhanh chất giọng trước khi render cả **Bài thơ**.
35. As a người dùng Console, I want to mở ngăn *"Khám phá & Audition giọng mới (`vi-VN`)"* để tải danh sách giọng tiếng Việt từ **Provider** và lọc theo giới tính hoặc cao độ (nam/nữ, trầm/vừa/cao), so that tôi tìm được giọng mới đúng ý mà không cần nhớ mã kỹ thuật hay mở CLI.
36. As a người dùng Console, I want to chọn một giọng mới từ kết quả khám phá, nhập/chỉnh câu đọc thử và **Style**, rồi bấm **Audition thử 1 câu** (thấy rõ chi phí TTS phát sinh cho câu thử đó), so that tôi kiểm tra được chất giọng thật qua đúng **Style** đọc thơ.
37. As a người dùng Console, I want to thấy kết quả đo `f0_median` và khoảng `f0_band` hệ thống gợi ý ngay sau khi chạy audition 1 câu mẫu, so that tôi có số liệu chuẩn phục vụ **Score** thay vì phải ước đoán mò.
38. As a người dùng Console, I want to chỉnh tên hiển thị (`label`), ghi chú hoặc tinh chỉnh `[f0_min, f0_max]` rồi bấm **Lưu vào danh mục Giọng**, so that giọng mới xuất hiện ngay lập tức trong dropdown chính (hot-reload) để **Render** và chấm **Score** mà không cần khởi động lại server.
39. As a người dùng CLI audition, I want to chạy tool audition dòng lệnh với bộ lọc giới tính/cao độ tuỳ chọn thay vì bị khoá cứng ở nữ trầm, so that quy trình CLI và UI dùng cùng một logic khám phá giọng Phase 2.

## Implementation Decisions

### Domain & Persistence Contracts

- **Respell 2 tầng (Global + Theo Job):**
  - Kho **Respell** dùng chung (Global) lưu dạng map `source -> target` trên đĩa tại cấu hình server, nạp mặc định cho cả pipeline chuẩn hoá lẫn CLI (trừ khi tắt cờ Global).
  - Nâng cấp bộ áp dụng **Respell** sang thay thế một lượt (single-pass regex sắp theo độ dài `source` giảm dần, biên giới từ, không phân biệt hoa/thường) chạy trước bước **Nhấn**, loại bỏ lỗi thay nối tiếp dây chuyền.
  - Hợp nhất theo thứ tự: Global trước, tầng theo **Job** ghi đè cùng từ khoá (so khớp không phân biệt hoa/thường); nếu tầng theo **Job** đặt `target` trùng với `source` (không phân biệt hoa/thường), quy tắc Global tương ứng bị tắt riêng cho **Job** đó mà không sửa Global.
  - Lưu cả `respell` theo **Job** và bản snapshot `respell_applied` trong manifest của **Job** để tái lập lịch sử render chính xác.

- **Văn bản đọc sửa tay vs Normalize baseline:**
  - Chuẩn hoá vẫn chạy trước trên **Văn bản gốc**, **Preset nhịp**, **Nhấn** và **Respell** hợp nhất để tạo baseline `meter`, `syllable_counts`, và `pause_plan`.
  - Khi người dùng gửi `speech_text` sửa tay tường minh lúc preview hoặc render:
    - Hệ thống lưu nguyên văn chuỗi sửa tay đó vào bản **Văn bản đọc** của **Job** và manifest (`speech_text_edited: true`), truyền thẳng cho TTS (đảm bảo `ADR-0001` tự tách `take_id` cache theo nội dung đọc thực).
    - **Score** dùng đúng **Văn bản đọc** sửa tay (đã bỏ `<...>`) cho CER và giữ `syllable_counts` + `pause_plan` từ baseline; nếu số **Tiếng** lệch với tổng `syllable_counts` ngoài sai số cho phép, Preview trả thêm warning tường minh và **Score** fallback sang đếm khoảng lặng sẵn có.
    - Hệ thống không tự ghi đè lại **Văn bản đọc** đã sửa tay trừ khi người dùng chủ động reset về chuẩn hoá tự động trên UI.

- **Kho nhạc nền & Tách Remix khỏi chọn Take:**
  - Bộ phân giải đường dẫn nhạc trên HTTP mọi lúc đều giới hạn tương đối trong kho nhạc của server (chặn path traversal, đường dẫn tuyệt đối ngoài kho nhạc, ký tự điều khiển) và chỉ nhận các định dạng `.mp3`, `.m4a`, `.wav`, `.flac`, `.ogg`.
  - Upload nhạc giới hạn 50 MB, chuẩn hoá tên file an toàn; trùng tên thì tự thêm hậu tố số thay vì ghi đè; bảo vệ track mặc định cấu hình ở server khỏi thao tác xoá.
  - Mọi thao tác hậu kỳ trên **Job** (`Remix`, chọn **Take**, retry **Dẫn thơ**) ưu tiên nhạc mới truyền vào → nhạc đã lưu trong manifest của **Job** → nhạc mặc định của server (chỉ fallback mặc định khi manifest cũ thiếu thông tin nhạc).
  - Tách riêng **Remix** (`POST /api/jobs/{id}/mix`) chỉ nhận `{ mix_preset?, music? }`: cập nhật `mix_preset`/`music` trong manifest, giữ nguyên hoàn toàn `selected_take`, `selected_mode`, `selected_reason`, và thực thi mix trên thread nền. Thao tác `select` giữ nguyên nghĩa chọn **Take** thủ công với `selected_mode = "override"`.

- **Chấm lại Score & Quản lý Job:**
  - Cấu hình cung cấp hàm tra cứu `voice_entry(voice_id)` theo từng **Giọng** để cả worker render, append **Take**, lẫn chấm lại **Score** luôn dùng đúng `f0_band` của **Giọng** ghi trong manifest.
  - Thao tác **Chấm lại Score** (`POST /api/jobs/{id}/score`) nhận `{ force_asr: bool = false }`: chặn 409 nếu **Job** đang chạy, 400 nếu chưa có **Take**; bảo tồn `override` nếu người dùng đã chọn **Take** thủ công, ngược lại cập nhật **Auto-pick**; tự động **Remix** lại **Final** khi stage `intro` không `failed` (`ADR-0005`) và cần đồng bộ bản cuối; cập nhật `stages.score`, `cost`, cost log, và `state`.
  - Thao tác xoá **Job** (`DELETE /api/jobs/{id}`) kiểm tra hợp lệ `job_id`, chặn 409 nếu `state` là `queued`/`running`, xoá đệ quy thư mục **Job**, và giữ nguyên cache TTS dùng chung.
  - Endpoint danh sách **Job** hỗ trợ tìm theo từ khoá (`q` khớp `job_id`/`title`/`author`) và lọc `state`, đồng thời trả thêm `author`, `voice`, `mix_preset`, `music`, `selected_mode`.

- **Đa Giọng & Audition trên UI (`ADR-0011`):**
  - Mở bộ lọc catalog **Giọng** trong audition để nhận `gender` và `pitch` tuỳ chọn thay vì khoá cứng nữ/trầm.
  - Lưu **Giọng** mới vào cấu hình danh mục giọng của server một cách an toàn (atomic write + khoá chống race), lưu kèm `f0_band` (mặc định gợi ý `[max(60, round(f0_median) - 30), round(f0_median) + 45]` hoặc theo người dùng chỉnh), lưu audio mẫu để phát lại 0đ, và hot-reload cấu hình giọng trên trạng thái app đang chạy (cả API lẫn worker).

### API Contracts

- **Respell Global:**
  - `GET /api/respell` → `{ entries: Record<string, string>, items: [{ source, target }] }`
  - `PUT /api/respell` nhận `{ entries: Record<string, string> }` → validate key/value không rỗng, ghi atomic, trả payload mới.
- **Preview & Render mở rộng:**
  - `PreviewRequest`, `JobPreviewRequest`, `RenderRequest` thêm `respell: Record<string, string> | None = None`, `apply_global_respell: bool = True`, `speech_text: str | None = None`.
  - Preview response trả thêm `respell_global`, `respell_job`, `respell_applied`, `speech_text_edited` và `warnings`.
- **Music & Remix:**
  - `GET /api/music` → `{ default: string, tracks: [{ name, path, size_bytes, url, is_default }] }`
  - `POST /api/music` (`multipart/form-data`, field `file`) → `201` trả metadata track.
  - `GET /api/music/{filename}` và `DELETE /api/music/{filename}`.
  - `POST /api/jobs/{id}/mix` nhận `{ mix_preset?, music? }` → `{ job }`.
- **Score Retry & Jobs:**
  - `POST /api/jobs/{id}/score` nhận `{ force_asr: bool = false }` → `{ job }`.
  - `GET /api/jobs?limit=50&q=...&state=...` và `DELETE /api/jobs/{id}`.
- **Multi-Voice & Audition:**
  - `GET /api/presets` bổ sung `sample_available` và `sample_url` cho mỗi giọng.
  - `GET /api/voices/catalog?gender=&pitch=` → danh sách ứng viên `vi-VN` kèm trạng thái đã lưu.
  - `POST /api/voices/audition` nhận `{ voice_id, style?, sample? }` → `{ voice_id, audio_url, duration_s, f0_median_hz, suggested_f0_band, cost_usd }`.
  - `POST /api/voices` nhận `{ voice_id, label, gender?, pitch?, f0_band: [int, int], notes?, model? }` → lưu, hot-reload, trả danh mục `voices` mới.
  - `GET /api/voices/samples/{voice_id}.wav` → stream WAV mẫu 0đ.

### UI Console Interactions

- Nút mở hộp/ngăn chỉnh **Respell** Global và bảng cặp **Respell** theo bài (kèm nút bỏ qua quy tắc Global cho bài hiện tại); vùng **Preview (0đ)** có chế độ sửa tay **Văn bản đọc** với thanh chèn nhanh tag markup (`<short pause>`, `<long pause>`, `<breath>`, `<sigh>`), badge trạng thái sửa tay và nút *"Tạo lại từ Normalize"*.
- Dropdown **Giọng** kèm nút **Nghe thử** mẫu 0đ + ngăn **Khám phá & Audition giọng mới (`vi-VN`)**; dropdown **Nhạc nền** kèm player nghe thử 0đ + nút upload/xoá track phụ; khu **Final / Remix** gọi endpoint **Remix** độc lập.
- Nút **Chấm lại Score** (và checkbox *"Ép gọi lại ASR"*) ở khu **Take & Score**; thanh tìm kiếm + lọc trạng thái + nút **Xoá** có xác nhận ở **Render gần đây**.

## Testing Decisions

- **Triết lý kiểm thử:** Kiểm thử hành vi quan sát được ở ranh giới công khai (HTTP status, JSON payload, file manifest/audio trên đĩa, cost breakdown/cost log, và pure UI state logic); không mock sâu nội bộ hay kiểm tra chi tiết cài đặt bên trong.
- **Seams kiểm thử chính (ít seam, đặt ở tầng cao nhất):**
  1. **Seam 1 (Chính — HTTP/Application qua `create_app` + `TestClient`):** Tận dụng seam tích hợp sẵn của API (tiền lệ ở bộ test API hiện tại) với `FakeTTSProvider`, `FakeASRProvider`, `FakeTextProvider`, mở rộng nhẹ tham số khởi tạo ứng dụng cho thư mục nhạc, audition, cấu hình presets trong `tmp_path` và adapter giả lập catalog giọng Gemini `/v1beta/voices`. Qua duy nhất seam này kiểm thử toàn bộ luồng end-to-end (Respell 2 tầng & single-pass, sửa tay Văn bản đọc & tách cache, upload/xoá/nghe nhạc & Remix giữ Auto-pick, Retry Score đúng `f0_band` từng giọng & `ADR-0005`, lọc/xoá Job giữ cache, Audition & hot-reload giọng mới).
  2. **Seam 2 (UI Logic ESM qua `node --test`):** Tận dụng seam pure JS modules (tiền lệ ở bộ test UI hiện có) để kiểm tra logic tạo payload **Render**/**Preview**, trạng thái sửa tay/reset **Văn bản đọc**, hợp nhất hiển thị **Respell**, lọc **Job**, và trạng thái chọn nhạc/giọng.
- **Tối thiểu seam phụ:** Không thêm seam nội bộ riêng lẻ trừ trường hợp CLI flags thuần tuý (audition filter / CLI respell flag) nếu không đi qua tầng API.

## Out of Scope

- Xuất phụ đề `.srt` hoặc video dọc `1080×1920`.
- Điều chỉnh EQ/highpass trong cấu hình **Preset mix** cho riêng giọng nam.
- Hỗ trợ TTS **Provider** thứ hai ngoài Gemini direct (`ADR-0009`).
- Thay đổi manifest schema version 2 hoặc phá tương thích **Job** Phase 1 cũ.

## Further Notes

- Toàn bộ thay đổi cần giữ pass 100% cho bộ test UI JS (`node --test`) và bộ `pytest` trong Docker ở mọi chặng.
- Các file cấu hình mẫu trên repo cho **Respell** Global và danh mục **Giọng** cần giá trị khởi tạo sạch, hợp lệ ngay khi chạy container mới.

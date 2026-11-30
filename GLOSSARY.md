# short-poem

Công cụ biến một bài thơ ngắn tiếng Việt thành audio đọc thơ chậm, trầm, có dẫn thơ và mix nhạc nền.

## Language

### Bài thơ và văn bản

**Bài thơ**:
Toàn bộ văn bản người dùng nhập cho một **Job**, gồm 4–8 **Dòng**.
_Avoid_: Poem input, textarea content

**Dòng**:
Một câu thơ trong **Bài thơ**, tương ứng một dòng văn bản người dùng nhập.
_Avoid_: Line, câu (khi nói về đơn vị dữ liệu)

**Khổ**:
Một nhóm **Dòng** được ngăn cách bằng dòng trống.
_Avoid_: Đoạn, stanza

**Tiếng**:
Một âm tiết tiếng Việt; đơn vị để đếm nhịp và tính tempo.
_Avoid_: Chữ, syllable

**Từ**:
Một đơn vị ngữ nghĩa gồm một hoặc nhiều **Tiếng**; đơn vị để chọn **Nhấn** và **Respell**.
_Avoid_: Word (khi đang nói về đơn vị âm tiết)

**Thể thơ**:
Cách tổ chức **Tiếng** theo **Dòng** mà **Preset nhịp** nhận diện, ví dụ lục bát, thất ngôn, tự do.
_Avoid_: Meter, form

**Nhịp**:
Quy tắc đặt **Ngắt** trong một **Dòng** dựa trên số **Tiếng**.
_Avoid_: Rhythm, meter

**Ngắt**:
Một khoảng im lặng ngắn bên trong một **Dòng**.
_Avoid_: Pause, break

**Nghỉ dòng**:
Khoảng im lặng sau một **Dòng**, trừ **Dòng** cuối.
_Avoid_: Line pause, newline pause

**Nghỉ khổ**:
Khoảng im lặng dài hơn **Nghỉ dòng**, đặt giữa hai **Khổ**.
_Avoid_: Stanza pause

**Pause plan**:
Danh sách có thứ tự các vị trí im lặng mong muốn trong **Bài thơ**, kèm độ dài mục tiêu cho từng vị trí.
_Avoid_: Pause map, silence map

**Nhấn**:
Chỗ được viết HOA trong **Văn bản đọc** để model nhấn khi đọc; mặc định là **Tiếng** cuối **Dòng**, hoặc một span người dùng chọn.
_Avoid_: Emphasis, stress

**Văn bản gốc**:
Văn bản **Bài thơ** trước chuẩn hoá, dùng để hiển thị và đối chiếu.
_Avoid_: Input text, raw text

**Văn bản đọc**:
Văn bản đã chuẩn hoá và **Respell**, là thứ TTS thực sự đọc.
_Avoid_: Speech text, TTS text

**Respell**:
Cách viết lại một **Từ** trong **Văn bản đọc** để model đọc đúng, không làm đổi **Văn bản gốc**.
_Avoid_: Pronunciation, phonetic

**Dẫn thơ**:
Đoạn giới thiệu ngắn đọc trước **Bài thơ**, cùng **Giọng** và **Style** với bài thơ.
_Avoid_: Intro, mở bài

### Render và audio

**Job**:
Một lần render từ **Bài thơ** đến **Final**, có thể mở lại sau.
_Avoid_: Render, session, task

**Take**:
Một lần sinh audio cho toàn bộ **Bài thơ** qua một **Provider**; được chấm điểm và chọn độc lập.
_Avoid_: Bản, version

**Attempt**:
Một lần gọi **Provider** trong một stage, có thể thành công hoặc fail; được ghi vào cost log của **Job**.
_Avoid_: Request, call

**Provider**:
Dịch vụ thực hiện một stage (TTS, ASR hoặc text), ví dụ Gemini direct; mỗi provider có capability, pricing và voice catalog riêng.
_Avoid_: Vendor, API

**Giọng**:
Danh tính giọng đọc gắn với một **Provider** và model, dùng cho cả **Dẫn thơ** và **Bài thơ** trong một **Job**.
_Avoid_: Voice, speaker

**Style**:
Cách đọc được giữ nguyên cho toàn bộ **Bài thơ** và **Dẫn thơ** trong một **Job**.
_Avoid_: Tone, emotion prompt

**Preset nhịp**:
Cấu hình **Nhịp**, **Ngắt**, **Nghỉ dòng**, **Nghỉ khổ** cho từng **Thể thơ**.
_Avoid_: Style preset, rhythm preset

**Preset mix**:
Cấu hình reverb, nhạc nền, ducking và loudness cho **Final**.
_Avoid_: Mix style, sound preset

**Final**:
Audio cuối cùng của một **Job**, gồm **Dẫn thơ** (nếu có) và **Bài thơ** đã mix.
_Avoid_: Output, master

### Chấm điểm

**Score**:
Điểm 0–1 cho một **Take**, gồm breakdown theo tiêu chí và các lý do trừ điểm.
_Avoid_: Rating, quality score

**Hard-fail**:
Điều kiện lỗi khiến một **Take** bị loại khỏi **Auto-pick**, nhưng vẫn được giữ để người dùng nghe.
_Avoid_: Reject

**Auto-pick**:
**Take** có **Score** cao nhất trong số không **Hard-fail**, được chọn mặc định.
_Avoid_: Best take, winner

**Best-effort Take**:
**Take** có **Score** cao nhất trong nhóm **Hard-fail**, chỉ được chọn khi mọi **Take** đều **Hard-fail**; manifest ghi `selected_mode: best_effort` kèm lý do.
_Avoid_: Fallback take, consolation

**Unscored**:
Trạng thái của một **Take** khi ASR không chạy được; take vẫn dùng được nhưng không có **Score**.
_Avoid_: Failed score

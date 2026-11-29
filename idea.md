# short-poemtry — Draft idea

> Trạng thái: **draft** · Cập nhật: 2026-11-28
> Tên tạm cho project. Mục đích của file này là chốt *ý tưởng + hướng kỹ thuật* trước khi viết code.

---

## 1. Vấn đề

Cần một công cụ biến **một đoạn thơ ngắn (4–8 câu)** thành **file audio đọc thơ chậm, trầm, ngắt nghỉ đúng nhịp**, kèm:

- một đoạn **"dẫn thơ"** ngắn (giới thiệu bài thơ) đọc cùng giọng;
- **chuẩn hoá pause / nhấn nhá** tự động, không phải sửa tay từng dấu;
- **nhiều take** rồi tự chọn bản tốt nhất (và người dùng vẫn override được);
- **ghép nhạc nền + reverb** theo preset kiểu "sân khấu".

Mục tiêu **không phải ngâm/thơ hát** — chỉ recitation: chậm, trầm, ngắt nghỉ. (Ngâm theo làn điệu là bài toán khác, TTS không làm được.)

---

## 2. Phạm vi

| Trong phạm vi | Ngoài phạm vi |
|---|---|
| Thơ 4–8 câu, tiếng Việt | Cả bài thơ dài / sách nói |
| 1 giọng đọc cố định cho 1 lần render | Nhiều giọng đối thoại |
| Dẫn thơ 1–3 câu (tự sinh hoặc nhập tay) | Podcast nhiều segment |
| Preset nhạc nền + reverb | Trộn nhạc phức tạp / mastering chuyên nghiệp |
| Console web chạy local (1 người dùng) | SaaS nhiều người dùng |

---

## 3. Quyết định đã chốt

| Hạng mục | Chọn | Lý do |
|---|---|---|
| Ngôn ngữ | **Python 3.11** | Tinh chỉnh ngưỡng chấm điểm nhanh, numpy cho F0, tái dùng script đã có |
| Web | **FastAPI + 1 file `index.html` thuần** | Không build step; `uvicorn` là chạy |
| Job/queue | `asyncio.Queue` + worker trong process | 1 máy, 1 người dùng; không cần Redis/Celery |
| Lưu trữ | `jobs/<id>/` + `manifest.json` | Copy ra dùng ngay, debug dễ |
| Cache | `cache/<sha1(text+voice+style)>.pcm` | Rerun/đổi mix **không tốn tiền** |
| Audio processing | `ffmpeg` (silence/loudness/mix) + `numpy` (F0) | Không cần DAW, không cần librosa |
| Model TTS | `gemini-3.8-flash-tts` | Bản đầy đủ diễn xuất tốt hơn Lite; chi phí không đáng kể ở quy mô này |
| Model kiểm | `gemini-3.5-transcribe` (ASR) + `gemini-3.5-flash-lite` (gợi ý nhấn / viết dẫn thơ) | Rẻ, đủ dùng |

---

## 4. Kiến trúc thư mục

```
short-poemtry/
  app.py                 # FastAPI: routes, SSE, worker
  pipeline/
    normalize.py         # chuẩn hoá pause / nhấn nhá (tất định)
    intro.py             # sinh + TTS đoạn dẫn thơ
    tts.py               # gọi Gemini, retry 429, cost meter, cache
    score.py             # ASR-CER + metric âm học -> chọn take
    mix.py               # ffmpeg graph + preset sân khấu
  presets/
    style.yaml           # nhịp lục bát / pause / emphasis
    mix.yaml             # reverb + music + ducking
    voices.yaml          # giọng đề xuất + ghi chú
    pronounce.yaml       # từ -> cách viết lại khi đọc
  static/index.html
  jobs/<id>/
    manifest.json
    speech_text.txt
    intro.wav
    poem.wav
    takes/take1.wav ...
    score.json
    final.wav
  cache/
```

---

## 5. Pipeline

```
POST /api/render {poem, title, author, voice, style_preset, mix_preset, takes}
  |
  [1] normalize    -> speech_text + pause_map + emphasis_map      (0đ, tất định)
  [2] intro        -> text dẫn thơ -> TTS                         (~$0.005)
  [3] takes        -> N bản đọc, chạy 2 song song                 (~$0.012/take)
  [4] score        -> ASR-CER + metric -> điểm từng take          (~$0.002/take)
  [5] autopick     -> take điểm cao nhất (người override 1 click)
  [6] mix          -> reverb + nhạc nền ducking + loudnorm        (0đ)
```

Stage 5→6 chạy lại **miễn phí** nhờ cache PCM: đổi preset mix / đổi take / đổi nhạc đều không gọi lại Gemini.

---

## 6. Chuẩn hoá pause & nhấn nhá (`normalize.py`)

Rule-based, **không dùng LLM** (LLM dễ bịa/nuốt chữ).

Thứ tự xử lý:

1. Chuẩn hoá: NFC, gộp space, mỗi dòng kết thúc bằng `.` `?` `!`, bỏ dấu phẩy cuối dòng.
2. Đếm âm tiết → nhận diện **lục bát** (xen kẽ 6–8) hoặc thất ngôn / tự do.
3. Chèn nhịp trong dòng (caesura) theo preset.
4. Chọn **1 từ nhấn/dòng**: người dùng chọn → từ gieo vần cuối dòng → LLM gợi ý (chỉ áp khi Accept).
5. Kiểm tra: không 2 tag liền nhau, không tag giữa từ; ước lượng độ dài `âm_tiết × 0.42s`.
6. Áp `pronounce.yaml` (map từ → cách viết lại cho TTS; UI vẫn hiện từ gốc).

Preset nhịp/pause (dự thảo):

```yaml
nhip:
  luc_bat:
    "6": [2, 4]     # ngắt sau âm tiết 2 và 4 -> 2/2/2
    "8": [4]        # -> 4/4
  that_ngon:
    "7": [2, 4]
  tu_do:
    "6": [3]
pause:
  cuoi_dong: "<short pause>"
  giua_kho:  "<long pause>"   # chỉ khi >= 2 khổ
  cuoi_bai:  ""               # KHÔNG tag ở câu cuối (tránh đuôi lửng)
```

Ví dụ text sau chuẩn hoá:

```
Đêm nay, trời lặng như tờ... <short pause>
Ta ngồi, đếm lại, <short pause> từng giờ đã QUA. <short pause>
```

Nguyên tắc: **tag thay cho newline** (model không đảm bảo ngắt theo xuống dòng), **viết HOA 1 từ/dòng** để nhấn, **`...` cho ngập ngừng**.

---

## 7. Đoạn "dẫn thơ"

- Nguồn: người dùng nhập tay, hoặc sinh bằng `gemini-3.5-flash-lite` từ `{title, author, poem}`.
- Độ dài mục tiêu: **≤ 35 từ**, 1–3 câu, không hứa hẹn sáo rỗng.
- Cùng `voice` + cùng `style` string với bài thơ để không lệch giọng.
- Ghép: intro → **0.9s im lặng** → bài thơ. Pause giữa intro và bài phải **dài hơn** pause giữa các dòng, nếu không người nghe tưởng cùng một khổ.

---

## 8. Tự chọn take tốt nhất (`score.py`)

Không để model "chấm cảm xúc" (không đáng tin). Chấm **lỗi khách quan** — loại lỗi tai người nghe thấy ngay nhưng phải nghe hết mới biết.

| Tiêu chí | Cách đo | Trọng số | Hard fail |
|---|---|---|---|
| Đúng chữ (nuốt/bịa/thừa) | ASR `gemini-3.5-transcribe` → CER vs text gốc (bỏ dấu, lowercase) | 0.40 | CER > 0.08 |
| Cấu trúc ngắt | `ffmpeg silencedetect` → số pause ≈ số dòng ±1, mỗi pause ≥ 0.22s | 0.15 | thiếu ≥ 2 pause |
| Nhịp đọc chậm | tổng giây / tổng âm tiết ∈ 0.38–0.52 | 0.15 | < 0.30 |
| Cao độ trầm | F0 median 85–125 Hz (nam) / 165–210 (nữ); phạt F0 std > 45 Hz (kiểu lên bổng) | 0.10 | — |
| Sạch, không vỡ tiếng | LUFS −20…−14, peak < −1 dBFS, noise floor < −50 dB | 0.10 | clip > 0.5% |
| Không cụt đầu/cuối | RMS 120ms cuối > −35 dB, click đầu | 0.10 | — |

Kết quả mỗi take:

```json
{"take": 3, "total": 0.91,
 "breakdown": {"cer": 0.012, "pauses": 0.95, "tempo": 0.88,
               "pitch": 0.93, "clean": 0.90, "integrity": 1.0},
 "rejected": false, "notes": ["pause thiếu ở dòng 5"]}
```

**ASR-CER là vũ khí chính**: TTS hay nuốt chữ Hán-Việt, và đó là lỗi duy nhất metric âm học không bắt được.

UI: grid take + waveform + điểm + lý do trừ điểm; auto-pick viền sáng; **người chốt cuối**, auto-pick chỉ là mặc định.

---

## 9. Mix "sân khấu" + nhạc nền (`mix.py`)

Preset khai báo, không hardcode:

```yaml
san_khau:                    # sân khấu lớn, trang trọng
  reverb: "aecho=0.8:0.88:45|90|150:0.40|0.25|0.12"
  music_db: -20
  duck: {threshold: 0.03, ratio: 8, attack: 20, release: 350}
  fade_out: 1.2
  lufs: -16
tho_am:                      # gần gũi, tự sự
  reverb: "aecho=0.9:0.45:18:0.10"
  music_db: -24
  fade_out: 0.6
  lufs: -18
thien_tram:                  # thiền, gần như khô + drone
  reverb: "aecho=0.9:0.60:25:0.18"
  music_db: -26
  duck: {threshold: 0.04, ratio: 6, attack: 30, release: 500}
  fade_out: 2.0
san_khau_kho:                # không reverb, để dựng video tự thêm
  reverb: null
  music_db: null
```

Graph ffmpeg (1 pass):

```
voice: highpass=f=85, loudnorm=I=-18:TP=-3            -> [v]
music: volume=<music_db>dB, afade in 2                -> [m]
[m] + [v] sidechaincompress=<duck>                    -> nhạc tự nhỏ khi có giọng
[v] + ducked -> amix=normalize=0 -> <reverb> -> loudnorm=<lufs> -> alimiter=0.95 -> afade out
```

Lưu ý:
- **`sidechaincompress` phải trước `amix`**, nhạc là input chính, giọng là sidechain.
- `aecho` đủ cho "sân khấu"; nâng cấp `afir` + IR (sinh bằng `anoisesrc` + `afade=exp`) nếu cần thật hơn.
- Nhạc do người dùng cấp (royalty-free); repo không bundle nhạc.

---

## 10. API & UI

```
POST /api/render              {poem, title, author, voice, style_preset,
                               mix_preset, takes, intro:{enabled,text?}, music?}
GET  /api/jobs/{id}/events    SSE: {stage, done, total, msg, cost_usd}
GET  /api/jobs/{id}           manifest: takes[], score[], final_url, cost
POST /api/jobs/{id}/select    {take, mix_preset}  -> remix từ cache
POST /api/jobs/{id}/normalize-preview  -> speech_text đã chèn tag (0đ)
GET  /api/presets             style / voice / mix
```

`index.html` 3 cột:

1. **Trái**: textarea thơ + title/author + voice/style/mix + số take → Render. Có nút **"Xem text đã chuẩn hoá"** để thấy pause/chữ HOA *trước khi* tốn tiền.
2. **Giữa**: grid take + waveform (Web Audio `decodeAudioData` + canvas, không cần lib) + điểm + lý do.
3. **Phải**: player final, tải WAV/MP3, **chi phí lần chạy**, log lỗi (429, CER fail).

---

## 11. Chi phí 1 lần render (8 câu)

| Stage | Tính toán | USD |
|---|---|---|
| Dẫn thơ (~20s) | 500 token | 0.005 |
| 5 take × ~70s | 5 × 1.750 token × $9/1M | 0.079 |
| ASR kiểm 5 take | ~6 phút × $0.005/min | 0.030 |
| Text model (nhấn + dẫn thơ) | — | ~0.001 |
| **Tổng** | | **~$0.115** |

Rerun đổi mix/take = **$0** (cache). Free tier đủ nếu giảm `takes` xuống 2–3.

Bảng giá tham chiếu (Gemini TTS, 28/11/2026):

| Model | Text in /1M | Audio out /1M | ≈ /giờ audio |
|---|---|---|---|
| 3.8 Flash-Lite TTS | $0.50 | $6.00 | $0.54 |
| 3.8 Flash-Lite TTS (Batch/Flex) | $0.25 | $3.00 | $0.27 |
| **3.8 Flash TTS** | $0.50 | **$9.00** | $0.81 |
| 3.8 Flash TTS (Batch/Flex) | $0.25 | $4.50 | $0.40 |
| 3.1 Flash TTS Preview | $1.00 | $20.00 | $1.80 |

> ⚠️ Giá promo đến **31/12/2026**; từ **1/1/2027** gần như gấp đôi.
> Billing: audio = **25 token/giây** → chi phí tỷ lệ với **số phút audio**, không phải số ký tự.

---

## 12. Milestone

| M | Nội dung | Nghiệm thu |
|---|---|---|
| M1 | `normalize.py` + `tts.py` + CLI | `python -m pipeline.render tho.txt --takes 5` → `takes/*.wav`, `speech_text.txt`, cost đúng |
| M2 | `score.py` | 3 bài mẫu: take nuốt chữ bị loại; take quá nhanh/thiếu pause bị trừ điểm đúng; in breakdown |
| M3 | `mix.py` + 4 preset | `final.wav` đúng LUFS, nhạc duck đúng, khác rõ giữa `san_khau` và `tho_am` |
| M4 | FastAPI + SSE + `index.html` | Render → thấy tiến trình từng stage → chọn take → tải final, không reload |
| M5 | Tinh chỉnh | Chốt ngưỡng CER/tempo/F0 bằng 3 bài thật, ghi vào `presets/score.yaml` |

Ước lượng: M1–M2 ~1 ngày · M3 ~nửa ngày · M4 ~1 ngày · M5 tùy tai.

---

## 13. Rủi ro & cách xử lý

| Rủi ro | Xử lý |
|---|---|
| Auto-score không đo được "cảm xúc" | Người chốt cuối; auto-pick chỉ là default |
| ASR chấm oan từ cổ/Hán-Việt | So sánh bỏ dấu, CER ngưỡng 8%, hiển thị chỗ lệch |
| Free tier RPM thấp → 429 | 2 request song song + backoff + cache theo hash |
| Model đọc sai tên riêng | `pronounce.yaml` (respell chỉ trong text gửi đi) |
| Nhạc lấn giọng ở câu ngắn | Ducking release 350ms, `amix normalize=0`, đo LUFS phần lời sau mix |
| Drift giọng giữa intro và bài | Cùng voice + cùng style string + cùng model; nếu vẫn lệch → Voice design lấy `voice_...` ID cố định |
| Model "lên bổng" kiểu ngâm | Phạt F0 std trong score; giảm `style` intensity; thêm pause tag |

---

## 14. Ghi chú kỹ thuật Gemini TTS (đã kiểm chứng từ docs)

- Model bắt buộc **API `v1beta`**; unary trả **WAV** mặc định, streaming trả **PCM `audio/l16`** 24 kHz mono.
- `text` là **lời đọc verbatim**: mọi chỉ dẫn cảm xúc phải nằm ở `speech_metadata.style`; nếu viết vào text, model sẽ **đọc to** câu đó.
- Tag hợp lệ trong text: `<short pause>`, `<long pause>`, `<breath>`, `<sigh>`, `<laugh>`… (dùng tag **tiếng Anh** kể cả khi đọc tiếng Việt).
- Giới hạn: input **8.192 token**, output **16.384 token** (~655s ≈ 11 phút) — 4–8 câu không bao giờ chạm.
- Tiếng Việt được hỗ trợ ở cả 3.8 Flash và Flash-Lite.
- Giọng: 30 voice studio + Extended Voice Library (lọc `language_code=vi-VN`, `gender`, `pitch`); Voice design tạo `voice_...` cố định (200 voice/project, TTL 1 năm kể từ lần dùng cuối).
- Style mặc định cho project:

```
slow, deep, solemn recitation, deliberate pacing, long pauses between lines
```

---

## 15. Câu hỏi mở

1. Vị trí repo: `C:\Users\huyhvq\workspace\short-poemtry` — ok chưa?
2. Mặc định **free tier** (2–3 take) hay **bật billing** (5 take)?
3. Nhạc nền: đã có file royalty-free chưa, hay console nhận upload mỗi lần render?
4. Có cần export kèm **video dọc 1080×1920** (waveform + tiêu đề) cho TikTok/YouTube Shorts không? (M6)
5. Có cần lưu **lịch sử bài đã làm** (thư viện) hay chỉ cần file trong `jobs/`?

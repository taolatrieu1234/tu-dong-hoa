# Kiến trúc Extension Điều khiển Trình duyệt bằng Giọng nói (Manifest V3 + Gemini API)

Tài liệu này mô tả kiến trúc 3 tầng hoàn chỉnh cho Chrome Extension điều khiển trình duyệt bằng giọng nói theo chuẩn **Manifest V3**, sử dụng **Gemini API** làm bộ não định tuyến kèm **cơ chế Fallback đa tầng** khi model gặp quá tải, cùng các phương án xử lý nút thắt kỹ thuật và bảo mật thực tế.

---

## 1. Tổng quan luồng xử lý 3 tầng

```text
[Người dùng nói]
      │
      ▼
Tầng 1: Side Panel / Offscreen (Thu âm + STT + VAD / Chống vọng loa)
      │  (Text đã debounce & gộp câu hoàn chỉnh)
      ▼
Tầng 2: Orchestrator (Background Service Worker)
      ├─► 2A. Fast Path (Rule / Regex) ──► Lệnh cố định (cuộn, dừng, tab...)
      └─► 2B. Gemini API Router + Fallback Chain
                (Kèm danh sách phần tử [ID] hoặc nội dung bài viết đã sanitize)
      │  (JSON Action chuẩn hóa theo Response Schema)
      ▼
Tầng 3: Thực thi & Phản hồi
      ├─► Background Service Worker (chrome.tabs / scripting / storage.session)
      ├─► Content Script (DOM interaction / SPA MutationObserver / Readability)
      └─► Safety Gate (Xác nhận hành động nhạy cảm) + Feedback (Side Panel UI / chrome.tts)
```

---

## 2. Chi tiết từng tầng kiến trúc

### Tầng 1: Thu âm & Chuyển giọng nói thành chữ (Speech-to-Text)

Bạn có hai lựa chọn tùy theo mức độ ưu tiên về tốc độ triển khai hay khả năng chạy offline hoàn toàn:

| Giải pháp | Cách hoạt động | Ưu điểm | Nhược điểm & Lưu ý triển khai |
| :--- | :--- | :--- | :--- |
| **Web Speech API** (`webkitSpeechRecognition`) | API có sẵn trong Chrome (gửi âm thanh lên máy chủ Google), không cần cài thư viện hay server ngoài. | 0 đồng, siêu nhẹ, nhận diện tiếng Việt pha từ khóa tiếng Anh (`YouTube`, `Google`) khá tốt. | Cần Internet; tự ngắt sau khoảng im lặng (cần logic auto-restart có giãn cách để tránh spam); **không chạy** trên các trình duyệt Chromium bỏ Google API key (như Brave, Ungoogled Chromium). |
| **Local Whisper** (`faster-whisper` / `Transformers.js`) | Extension gửi luồng âm thanh tới Python server trên `localhost` hoặc chạy trực tiếp qua WebGPU/WASM. | 100% offline, không giới hạn thời gian nghe, kiểm soát hoàn toàn độ nhạy micro và quyền riêng tư. | Với Python server: cần chạy tiến trình nền + giao tiếp **WebSocket + VAD** (như Silero VAD) để cắt đúng cuối câu. Với `Transformers.js` trong MV3: phải tải model vài trăm MB và khai báo `'wasm-unsafe-eval'` trong `content_security_policy`. |

**Các cơ chế bắt buộc ở Tầng 1 để chạy ổn định thực tế:**
* **Chống vòng lặp tự nghe loa (Audio Feedback Loop):** Nếu mở micro liên tục khi YouTube đang phát nhạc/video, hệ thống sẽ tự nhận giọng từ loa thành câu lệnh mới. Cần chọn ít nhất một trong các chế độ: **Push-to-Talk** (giữ phím tắt), **Wake Word**, hoặc tự động tạm ngưng STT khi tab đang phát âm thanh (`chrome.tabs` kiểm tra `audible: true`).
* **Gộp câu nói bị ngắt quãng (`isFinal` + Debounce):** Người dùng nói tiếng Việt thường ngắt nghỉ giữa chừng (*"Mở YouTube... ừm... tìm bài X"*). Cần chờ sự kiện `isFinal` kèm khoảng trễ debounce ngắn (khoảng `500–800ms`) trước khi gửi sang Tầng 2 để tránh bắn nhiều request LLM rời rạc.
* **Ngắt lệnh (Barge-in):** Khi người dùng nói từ khóa hủy (*"Dừng lại"*, *"Hủy"*), Tầng 1 gửi tín hiệu hủy ngay `AbortController` của request Gemini đang chạy và dừng `chrome.tts`.

---

### Tầng 2: Phân tích ý định, Rút gọn ngữ cảnh & Gemini Fallback Router

#### 2A. Tầng Fast Path (0ms, không tốn API)
Trước khi gọi Gemini API, một bộ đối chiếu Regex/Rule nhẹ sẽ xử lý tức thì các lệnh ngắn, lặp lại nhiều lần như:
* Điều hướng nhanh: *"cuộn xuống"*, *"cuộn lên"*, *"lên đầu trang"*, *"quay lại"*, *"tải lại trang"*.
* Quản lý tab & media: *"đóng tab này"*, *"tab tiếp theo"*, *"tạm dừng"*, *"phát tiếp"*, *"tắt tiếng"*.

#### 2B. Gemini API Router & Cơ chế Fallback đa tầng
Với các lệnh ngữ nghĩa phức tạp, điều hướng theo ý định hoặc tương tác DOM, Background Service Worker gọi trực tiếp **Gemini API** (`https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`, khai báo `https://generativelanguage.googleapis.com/*` trong `host_permissions` của `manifest.json`).

**Thứ tự ưu tiên Model & Chuỗi Fallback (từ cao nhất xuống thấp nhất):**
1. `gemini-4-hydrogen` *(Ưu tiên cao nhất — suy luận chính xác nhất cho DOM phức tạp, tóm tắt sâu)*
2. `gemini-3.8-flash` *(Fallback 1 — cân bằng tốc độ và chất lượng)*
3. `gemini-3.6-flash` *(Fallback 2)*
4. `gemini-3-flash-preview` *(Fallback 3)*
5. `gemini-3.5-flash-lite` *(Fallback 4 — nhẹ nhất, dự phòng cuối cùng)*

**Quy tắc vận hành cơ chế Fallback:**
* **Điều kiện kích hoạt chuyển model tiếp theo:**
  * HTTP `429` (`RESOURCE_EXHAUSTED` — hết quota / giới hạn tốc độ RPM/TPM).
  * HTTP `500`, `503`, `504` (`INTERNAL`, `UNAVAILABLE`, `DEADLINE_EXCEEDED` — máy chủ quá tải).
  * Hết thời gian chờ (`AbortController` timeout, khuyến nghị `6–10s` tùy model để trải nghiệm giọng nói không bị treo).
* **Điều kiện DỪNG NGAY (không fallback vô ích):**
  * HTTP `400` (`INVALID_ARGUMENT` — lỗi định dạng payload/schema).
  * HTTP `401` / `403` (`API_KEY_INVALID` / `PERMISSION_DENIED` — sai API key thì mọi model đều thất bại; cần báo ngay cho người dùng).
* **Circuit Breaker (Cooldown tạm thời trong `chrome.storage.session`):** Khi một model (ví dụ `gemini-4-hydrogen`) bị lỗi quá tải `429`/`503`, đánh dấu tạm nghỉ trong khoảng `30–60 giây` vào `chrome.storage.session`. Các câu lệnh kế tiếp trong thời gian này sẽ đi thẳng vào model khả dụng tiếp theo thay vì mất thời gian chờ lỗi lặp lại ở model đầu.
* **Ép chuẩn JSON bằng `responseSchema`:** Bắt buộc bật `responseMimeType: "application/json"` và định nghĩa `responseSchema` trên Gemini API. Điều này đảm bảo ngay cả khi rơi xuống tầng fallback cuối cùng (`gemini-3.5-flash-lite`), đầu ra vẫn đúng cấu trúc JSON và không bị thừa chữ giải thích.
* **Bảo mật API Key:** Người dùng nhập Gemini API Key qua trang Options/Side Panel và lưu trong `chrome.storage.local`. Tuyệt đối không hardcode vào mã nguồn và **chỉ gọi Gemini API từ Background Service Worker** (không gọi từ Content Script trên trang web).

#### 2C. Chuẩn hóa Action tổng quát (không hardcode theo từng trang)
Thay vì tạo các action riêng lẻ cho từng website (như `SEARCH_YOUTUBE`), chuẩn hóa về bộ action dùng chung:

```json
{
  "action": "SEARCH_ON_SITE",
  "site": "youtube",
  "query": "tên bài hát",
  "autoPlayFirst": true,
  "requiresConfirmation": false
}
```

Các nhóm action chuẩn gợi ý:
* `NAVIGATE`: Mở URL trực tiếp hoặc tìm kiếm trên một dịch vụ (`youtube`, `google`, ...).
* `CLICK_TARGET`: Bấm vào phần tử theo `targetId` (số thứ tự được gán tạm trên DOM).
* `TYPE_TEXT`: Nhập văn bản vào `targetId` và tùy chọn `submit: true`.
* `SCROLL` / `TAB_CONTROL` / `MEDIA_CONTROL`: Cuộn trang, quản lý tab, điều khiển phát video/nhạc.
* `SUMMARIZE`: Trả lời hoặc tóm tắt dựa trên nội dung văn bản bài viết đã trích xuất.
* `ASK_CONFIRMATION`: Yêu cầu người dùng xác nhận lại trước các thao tác rủi ro.

#### 2D. Rút gọn ngữ cảnh trang an toàn (DOM ID Tagging & Readability)
* **Không bắt AI tự viết CSS Selector:** Trên web hiện đại, class thường bị sinh ngẫu nhiên (Tailwind, CSS-in-JS) khiến AI rất dễ đoán sai selector. Thay vào đó:
  1. Content Script quét các phần tử tương tác **đang hiển thị (`visible`) trong hoặc gần vùng nhìn thấy (viewport)** — bao gồm `<a>`, `<button>`, `<input>`, `<textarea>`, `<select>`, `[role="button"]`, `[role="link"]`, `[tabindex]`, `[contenteditable="true"]` (hỗ trợ duyệt xuyên qua **Shadow DOM** mở và **iframe**).
  2. Gắn thuộc tính tạm `data-voice-id="1"`, `"2"`, ... theo thứ tự từ trên xuống dưới.
  3. Chỉ gửi danh sách rút gọn dạng `[12] button "Phát tất cả"` lên Gemini API để AI trả về `targetId: 12`.
* **Luồng riêng cho lệnh tóm tắt (*"Tóm tắt bài báo này"*):** Tách biệt khỏi danh sách nút bấm; sử dụng thuật toán lọc nội dung chính (như Readability / gom thẻ `<article>`, `<main>`, `<p>`) và loại bỏ thanh điều hướng, quảng cáo, script trước khi gửi qua Gemini.
* **Bảo vệ quyền riêng tư & Chống Prompt Injection:**
  * **Redaction:** Tuyệt đối không đọc hay gửi giá trị (`value`) của `<input type="password">`, các trường thông tin nhạy cảm, hoặc tự động chặn chạy trên trang ngân hàng/thanh toán nếu người dùng chưa cấp phép.
  * **Chống Prompt Injection:** Lọc bỏ toàn bộ phần tử ẩn (`display: none`, `visibility: hidden`, kích thước `0x0`), tách biệt rõ phần system instruction và phần dữ liệu DOM thô (coi dữ liệu từ trang web là dữ liệu không đáng tin cậy).

---

### Tầng 3: Thực thi hành động & Vòng phản hồi (Execution & Feedback)

* **Background Service Worker:**
  * Dùng `chrome.tabs` để mở tab mới, chuyển tab, tải lại, hoặc điều hướng thẳng URL tìm kiếm (ví dụ `https://www.youtube.com/results?search_query=...`) khi người dùng muốn mở trang tìm kiếm mới.
  * Dùng `chrome.scripting.executeScript` khi cần tiêm script động vào tab đang mở.
* **Content Script:**
  * Chạy bên trong trang web để nhập liệu tại chỗ (khi người dùng đang ở sẵn trên trang và muốn tìm/lọc không tải lại trang), cuộn trang, trích xuất nội dung bài viết hoặc click vào `targetId`.
  * **Xử lý trang SPA (như YouTube):** Vì YouTube tải danh sách video bất đồng bộ và chuyển trang không reload toàn bộ, cần dùng `MutationObserver` (kèm timeout) để chờ phần tử kết quả xuất hiện thật sự trước khi click.
  * **Lọc quảng cáo & chính sách Autoplay:** Khi tự động chọn video đầu tiên trên YouTube, phải loại bỏ các khối quảng cáo (`ytd-ad-slot-renderer`, `ytd-promoted-sparkles-web-renderer`) và Shorts để click đúng thẻ `ytd-video-renderer a#video-title`. Lưu ý chính sách Autoplay của trình duyệt có thể tự động tắt tiếng hoặc chặn phát nếu tab mới chưa từng có tương tác trực tiếp từ người dùng.
* **Vòng phản hồi cho người dùng (Feedback Loop):**
  * Cập nhật trạng thái trực quan trên **Side Panel**: *Đang nghe → Văn bản nhận diện → Model đang xử lý (kèm tên model nếu đang fallback) → Đã thực thi / Lỗi*.
  * Với lệnh tóm tắt hoặc hỏi đáp, hiển thị kết quả lên Side Panel và tùy chọn đọc lại bằng `chrome.tts`.

---

## 3. Các nút thắt kỹ thuật Manifest V3 & Ranh giới cần xử lý

1. **Vòng đời Service Worker bị ngắt (~30 giây nhàn rỗi):**
   * Trong Manifest V3, `background.js` tự động bị Chrome tạm dừng khi không hoạt động và **mất toàn bộ biến trong RAM**.
   * **Giải pháp:** Không giữ trạng thái đa bước (ví dụ *"mở trang → đợi load → tự phát video"*) hay trạng thái cooldown của các model fallback trong biến toàn cục; bắt buộc lưu vào `chrome.storage.session` và phối hợp qua `chrome.webNavigation` / Side Panel.
2. **Service Worker không truy cập được Micro:**
   * `background.js` không có DOM nên không gọi được `navigator.mediaDevices.getUserMedia()`.
   * **Giải pháp:** Đặt bộ thu âm ở **Side Panel** (ưu tiên chính — có giao diện trực quan và giữ context ổn định khi mở) hoặc dùng **Offscreen Document** (lưu ý MV3 chỉ cho phép tồn tại tối đa 1 Offscreen Document và cần trang cài đặt xin quyền micro trước; đồng thời `webkitSpeechRecognition` hoạt động ổn định nhất trên trang có UI như Side Panel).
3. **Trang web hiện đại (React / Polymer) chặn gán giá trị thô & sự kiện `isTrusted: false`:**
   * Gán thẳng `input.value = "..."` sẽ bị React/Polymer bỏ qua vì React theo dõi giá trị thông qua setter gốc của prototype.
   * **Giải pháp chuẩn:**
     1. `input.focus()`
     2. Gọi native setter: `Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, text)`
     3. Phát `new InputEvent('input', { bubbles: true })` và `new Event('change', { bubbles: true })`
     4. Gửi form bằng nút Submit thật (`submitBtn.click()`) hoặc `form.requestSubmit()` ưu tiên trước, vì `KeyboardEvent('keydown', { key: 'Enter' })` giả lập có `isTrusted: false` thường bị một số website từ chối. Với các trang chặn quá chặt, phương án dự phòng là dùng API `chrome.debugger` (CDP `Input.dispatchKeyEvent`).
4. **Chốt chặn an toàn cho hành động rủi ro (Safety Confirmation Gate):**
   * Vì giọng nói có thể nhận diện nhầm, mọi hành động liên quan đến xóa dữ liệu, gửi tin nhắn/email, đăng xuất, thanh toán hoặc đặt hàng (`requiresConfirmation: true`) **bắt buộc** phải dừng lại hỏi xác nhận bằng giọng nói (*"Xác nhận"* / *"Hủy"*) hoặc bấm nút trên Side Panel trước khi click thật.
5. **Ranh giới quyền hạn của trình duyệt:**
   * Extension chỉ can thiệp được trên các tab `http://` và `https://`.
   * Không hoạt động trên trang hệ thống (`chrome://settings`, `chrome://extensions`), Chrome Web Store, trình xem PDF tích hợp của Chrome, không tự mở trình duyệt từ trạng thái tắt hoàn toàn, và mặc định bị tắt trên tệp `file://` hoặc tab Ẩn danh (trừ khi người dùng bật thủ công trong phần quản lý Extension).
   * Khi phát hành lên Chrome Web Store, cần cân nhắc giữa quyền `activeTab` (chỉ chạy trên tab hiện tại sau khi người dùng tương tác, dễ duyệt) và `<all_urls>` (tiện cho điều khiển liên tục mọi tab nhưng bị kiểm duyệt chặt về bảo mật).

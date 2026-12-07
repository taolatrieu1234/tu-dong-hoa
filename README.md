# taolatrieu1234 — Chrome Extension Tự động hóa Trình duyệt Đa bước (MV3 + Gemini API)

Extension Chrome Manifest V3 điều khiển và tự động hóa tác vụ trình duyệt qua vòng lặp **Quan sát → Lập kế hoạch → Thực thi nhiều bước liên tiếp** bằng **Gemini API** (kèm cơ chế fallback ngầm qua chuỗi 5 model nếu quá tải).

---

## Cấu trúc thư mục

* `extension/` — Thư mục Extension Manifest V3 sạch (dùng để **Load unpacked** vào Chrome).
  * `manifest.json` — Quyền `sidePanel`, `storage`, `tabs`, `activeTab`, `scripting`, `webNavigation` và phím tắt `Alt+Shift+V`.
  * `src/shared/` — `constants.js`, `fast-path.js`, `action-schema.js`, `gemini-router.js`.
  * `src/background/service-worker.js` — Vòng lặp Agent đa bước (`runAgentLoop`), chờ tải trang & SPA, chống lặp vô hạn và Safety Gate.
  * `src/content/` — `dom-utils.js` & `content-script.js` (gắn `data-voice-id` ưu tiên ô tìm kiếm & nội dung chính, Shadow DOM, Readability, React native setter, `WAIT_FOR_PAGE_READY`).
  * `src/sidepanel/` — Giao diện Side Panel nhập yêu cầu đa bước, theo dõi tiến trình và xác nhận thao tác rủi ro.
  * `src/options/` — Trang cài đặt Gemini API Key, giới hạn số bước liên tiếp và Safety Gate.
* `tests/` — Bộ unit test chạy bằng `node --test`.

---

## Hướng dẫn cài đặt & chạy thử trên Chrome

1. Mở `chrome://extensions/`, bật **Developer mode**.
2. Chọn **Load unpacked** (hoặc nhấn **Reload ↻** nếu đã tải trước đó) trỏ tới `extension/`.
3. Mở biểu tượng **taolatrieu1234** trên thanh công cụ để mở Side Panel, vào **⚙ Cài đặt** để nhập **Gemini API Key**.
4. Nhập các lệnh đa bước để kiểm thử, ví dụ:
   * `Mở YouTube, tìm kênh MixiGaming, vào kênh, bấm tab Video rồi mở video mới nhất`
   * `Mở vnexpress.net, bấm vào bài viết đầu tiên rồi tóm tắt ngắn gọn`

---

## Chạy kiểm thử tự động

```bash
npm test
```

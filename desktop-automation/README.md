# taolatrieu1234 — AI Desktop Automation Studio

Ứng dụng Desktop Windows (Python 3.14 chuẩn, không cần cài thư viện ngoài) gồm **2 phân hệ Multi-Agent**:

## Tab 1: Trợ lý Đa năng (General Multi-Agent)

Tự động hóa đa tác vụ trên toàn hệ thống Windows & Trình duyệt từ yêu cầu ngôn ngữ tự nhiên của người dùng:

* **Agent 1 — Strategic Task Planner ([agents/task_planner.py](agents/task_planner.py)):** Phân rã yêu cầu tự do thành các cột mốc kiểm chứng được (*Milestones*) và chọn chiến lược **Tool-First + GUI-Second**.
* **Agent 2 — Desktop Observer & UI Memory Atlas ([core/desktop_adapter.py](core/desktop_adapter.py), [core/uia_helper.py](core/uia_helper.py), [core/ui_memory.py](core/ui_memory.py)):** Đọc cây **Windows UI Automation (`TreeWalker` BFS giới hạn thời gian chạy ngầm `CREATE_NO_WINDOW`)**, tự học giao diện từ **Ảnh mẫu** vào `ui_atlas.json` kết hợp so khớp **Template Matching** cục bộ (`[M1]`, `[M2]`...), xếp hạng phần tử theo **Priority Buckets** + gắn khung **Visual Grid & Set-of-Mark**, đồng thời ẩn tự động trường mật khẩu (`IsPassword`).
* **Agent 3 — ReAct Decision Agent ([agents/react_agent.py](agents/react_agent.py)):** Thực thi vòng lặp **Observe → Think → Act → Settle** có nhận thức đồng hồ thực (`<CURRENT_TIME>`), hỗ trợ cả **OS/Workspace Tools** (`OPEN_APP_OR_URL`, `LIST_DIR`, `READ_FILE`, `WRITE_FILE`, `RUN_COMMAND`, `HTTP_FETCH_TEXT`), hẹn giờ 0-token (`WAIT_UNTIL`) lẫn thao tác GUI (`SWITCH_WINDOW`, `TAP_OR_CLICK`, `INPUT_TEXT` qua Unicode/Clipboard, `PRESS_KEY_OR_SHORTCUT`, `SCROLL_OR_SWIPE`, `READ_SCREEN`).
* **Agent 4 — Orchestrator, Zero-Token Watch & Safety Gate ([agents/general_orchestrator.py](agents/general_orchestrator.py), [core/safety_guard.py](core/safety_guard.py)):** Theo dõi tiến trình màn hình/hẹn giờ không tốn token (`Zero-Token Idle Monitor`, `WAIT_UNTIL`), hiển thị bảng tiến độ nổi không cướp focus ([core/progress_hud.py](core/progress_hud.py)), phát hiện kẹt vòng lặp (`Stuck Detector`), phím **`Esc` dừng khẩn cấp**, và 3 chế độ an toàn (`safe_confirm`, `ide_copilot_auto`, `dry_run`).
* **Agent 5 — Completion Verifier ([agents/completion_verifier.py](agents/completion_verifier.py)):** Chụp ảnh tươi sau thao tác cuối cùng để kiểm chứng bằng chứng thực tế (ví dụ tin nhắn đã gửi, file đã ghi, ứng dụng đã chạy, đúng giờ hẹn) — từ chối nếu Agent báo `FINISH` ảo.

## Tab 2: Paint Studio (Vẽ tự động theo ảnh mẫu)

Giữ nguyên toàn bộ kiến trúc **5 AI Agent** vẽ tranh trên **Microsoft Paint (`mspaint.exe`)** ([agents/orchestrator.py](agents/orchestrator.py), [core/cv_vectorizer.py](core/cv_vectorizer.py), [agents/tool_specialist.py](agents/tool_specialist.py), [agents/stroke_executor.py](agents/stroke_executor.py), [agents/visual_critic.py](agents/visual_critic.py)).

## Định tuyến AI 0đ Đa nhà cung cấp (Groq + Gemini) & Tiết kiệm Vision

Ứng dụng tự động phân luồng **Smart Free-Tier Router** trong [core/gemini_client.py](core/gemini_client.py) (không cần chọn model thủ công):

* **Bước Text-Only / Planner / App đọc được UIA hoặc thuộc UI Atlas:** ưu tiên **Groq (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `qwen/qwen3.8-27b`, 1.000 RPD / 30 RPM)**, dự phòng về Gemini Flash Lite nếu Groq hết hạn mức. Không chụp/gửi ảnh khi `Tiết kiệm Vision (Groq Text + JPEG)` được bật (`READ_SCREEN` tự bật Vision nếu cần nhìn màn hình).
* **Bước cần nhìn màn hình (`UIA=0`, Verifier, sửa lỗi kẹt, Paint & Học UI Atlas):** nén ảnh **JPEG ~78%** ([core/image_utils.py](core/image_utils.py)) và ưu tiên **Gemini `gemini-3.5-flash-lite` (500 RPD / 250K TPM, tự giãn nhịp < 15 RPM + Auto-Wait khi gặp 429/503)**, tự động dự phòng chéo sang **Groq Vision (`qwen/qwen3.8-27b`)** và các bản Gemini mạnh hơn.

## Cách chạy nhanh

1. Bấm đúp biểu tượng **taolatrieu1234 Studio** ngoài màn hình Desktop (hoặc chạy `pythonw app.py`).
2. Nhập **Gemini Key** (Vision 500 RPD) và/hoặc **Groq Key** (Text 1.000 RPD + Vision fallback) ở thanh cấu hình phía trên, rồi bấm **Lưu**.
3. Chọn Tab **Trợ lý Đa năng** để nhập yêu cầu bất kỳ (giữ bật **Tiết kiệm Vision** để tối ưu tốc độ & quota 0đ) hoặc Tab **Paint Studio** để vẽ tranh. Có thể nhấn phím **`Esc`** mọi lúc để dừng khẩn cấp.

## Chạy kiểm thử tự động

```powershell
python -m unittest discover -s tests -v
```

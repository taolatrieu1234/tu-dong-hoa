# Ý tưởng Nâng cấp: Hệ thống Multi-Agent Tự động hóa Desktop — Vẽ lại Ảnh mẫu trên Windows Paint

> **Mục tiêu lớn nhất:** Xây dựng kiến trúc nhiều AI Agent phối hợp với nhau trên môi trường Windows Desktop để quan sát **một bức ảnh mẫu cho sẵn** (`reference.png`) và tự động điều khiển ứng dụng **Microsoft Paint (`mspaint.exe`)** vẽ lại bức ảnh đó một cách chính xác, có khả năng tự kiểm tra và sửa lỗi (`Ctrl+Z`).

---

## 1. Tại sao chọn bài toán "Multi-Agent vẽ trên MS Paint" và có làm được không?

**Hoàn toàn khả thi** và đây là bài toán chuẩn để kiểm chứng năng lực tự động hóa Desktop toàn diện vì nó kết hợp cả **2 thế giới khó nhất**:
1. **Điều khiển UI có cấu trúc (Ribbon / Dialog của Paint):** Chọn cọ (`Brush`, `Pencil`), hình khối (`Line`, `Rectangle`, `Oval`, `Polygon`), kích thước nét, hộp thoại `Edit Colors` — có thể điều khiển qua **Windows UI Automation (UIA)** kết hợp **Visual Set-of-Mark**.
2. **Điều khiển bề mặt đồ họa thuần (Canvas bitmap):** Vùng vẽ của Paint không có DOM hay cây Accessibility bên trong. AI phải hiểu không gian 2D, quy đổi tọa độ, kéo chuột vẽ nét/hình khối, tô màu, rồi nhìn lại kết quả bằng thị giác máy tính (**Multimodal Vision**).

**Vì sao phải dùng Multi-Agent thay vì 1 Agent đơn lẻ?**
* Nếu chỉ dùng 1 LLM vừa phân tích ảnh mẫu, vừa bấm nút chọn màu, vừa tính hàng trăm tọa độ vẽ, vừa tự soi lỗi → context sẽ phình to, tọa độ bị trôi và không thể sửa sai kịp thời.
* Chia nhỏ thành các Agent chuyên môn hóa (mỗi Agent một prompt gọn + schema riêng) sẽ cho độ chính xác, tốc độ và khả năng phục hồi lỗi vượt trội.

---

## 2. Kiến trúc 5 Agent phối hợp qua Shared Blackboard

Thay vì để các Agent nói chuyện tự do khó kiểm soát, toàn bộ hệ thống giao tiếp qua một **Shared Blackboard** (trạng thái JSON dùng chung + kho ảnh chụp màn hình theo từng bước):

```text
                       [Ảnh mẫu: reference.png]
                                  │
                                  ▼
              ┌───────────────────────────────────────┐
              │ 1. Art Director Agent (Vision Planner) │
              │ Phân rã ảnh thành Palette + Layers     │
              └───────────────────┬───────────────────┘
                                  │ Painting Plan (Layer 0 -> Layer N)
                                  ▼
              ┌───────────────────────────────────────┐
              │ 2. Orchestrator & Calibration Agent    │
              │ Mở Paint, đo Canvas Box, giữ State     │
              └──────────┬──────────────────┬─────────┘
                         │                  │
         Cần đổi Tool/Màu│                  │Gửi batch nét vẽ/hình khối
                         ▼                  ▼
     ┌─────────────────────────┐  ┌─────────────────────────────┐
     │ 3. UI Tool & Palette    │  │ 4. Stroke & Geometry         │
     │    Specialist (UIA)     │  │    Executor (Mouse/Input)   │
     │ Chọn Brush/Shape/Size   │  │ Nội suy nét vẽ, Drag, Fill  │
     │ Nhập chuẩn R,G,B        │  │ Chạy batch cực nhanh        │
     └─────────────────────────┘  └──────────────┬──────────────┘
                                                 │ Vẽ xong 1 Layer
                                                 ▼
                                  ┌─────────────────────────────┐
                                  │ 5. Visual Critic Agent       │
                                  │ So sánh Canvas vs Ảnh mẫu    │
                                  │ Đạt -> Layer tiếp theo       │
                                  │ Lệch/Tràn -> Ctrl+Z & Sửa   │
                                  └─────────────────────────────┘
```

### Vai trò chi tiết của từng Agent

1. **Agent 1 — Art Director (Kiến trúc sư phân rã ảnh mẫu):**
   * **Đầu vào:** Ảnh mẫu `reference.png` (kèm lưới tọa độ chuẩn hóa `0..1000` phủ nhẹ để định vị).
   * **Nhiệm vụ:**
     * Trích xuất bảng màu chính (**Color Palette** gồm mã `R, G, B`).
     * Phân rã bức tranh theo **Thuật toán họa sĩ (Painter's Algorithm / Coarse-to-Fine)** thành các **Layer từ sau ra trước**:
       * *Layer 0 (Background):* Nền trời, mặt đất, mảng lớn (dùng `Fill` hoặc `Rectangle` lớn).
       * *Layer 1 (Macro Shapes):* Các khối hình học chính (mặt trời = `Oval`, thân nhà = `Rectangle`, mái = `Triangle/Line`).
       * *Layer 2 (Mid-ground Objects):* Cửa sổ, mây, tán cây, vật thể vừa.
       * *Layer 3 (Fine Details):* Đường viền mảnh, họa tiết, điểm nhấn bằng `Brush` hoặc `Pencil`.
     * Xuất kế hoạch dạng JSON với tọa độ chuẩn hóa `[0..1000, 0..1000]` theo kích thước Canvas.

2. **Agent 2 — Orchestrator & Calibrator (Nhạc trưởng & Hiệu chuẩn màn hình):**
   * **Nhiệm vụ:**
     * Khởi chạy `mspaint.exe`, phóng to/cố định cửa sổ, bật `DPI Awareness` (`SetProcessDpiAwareness(2)`) để tọa độ chuột không bị lệch khi Windows bật scale `125%` / `150%`.
     * Tự động xác định vùng **Canvas Bounding Box `(cx, cy, cw, ch)`** qua Windows UIA để làm phép chiếu:
       * `screenX = cx + (normX / 1000) * cw`
       * `screenY = cy + (normY / 1000) * ch`
     * Theo dõi trạng thái hiện tại (`activeTool`, `activeSize`, `activeColorRGB`) để bỏ qua các bước bấm lại công cụ/màu trùng lặp.

3. **Agent 3 — UI Tool & Palette Specialist (Chuyên gia điều khiển Ribbon Paint):**
   * **Nhiệm vụ:** Chỉ tương tác với phần menu/thanh công cụ của MS Paint (không chạm vào Canvas):
     * Đọc cây **Windows UI Automation** (kèm **Visual Set-of-Mark** dự phòng cho Windows 11 Paint dùng WinUI3 nếu có nút thiếu nhãn UIA).
     * Chọn đúng công cụ (`Brush`, `Pencil`, `Line`, `Oval`, `Rectangle`, `Fill`, `Eraser`) và độ dày nét (`Size`).
     * **Mẹo chọn màu chuẩn 100%:** Thay vì đoán tọa độ ô màu trên dải màu, bấm nút **`Edit colors`** trên Paint rồi nhập thẳng 3 thông số `Red`, `Green`, `Blue` bằng bàn phím!

4. **Agent 4 — Stroke & Geometry Executor (Kỹ sư thực thi nét vẽ vật lý):**
   * **Nhiệm vụ:** Chuyển danh sách chỉ thị hình học của cùng một màu/cọ thành **batch chuyển động chuột liên tục** (không cần gọi LLM giữa từng nét nhỏ):
     * *Hình khối (`Line`, `Rectangle`, `Oval`):* Kéo chuột mượt từ `(x1, y1)` → `(x2, y2)`.
     * *Đường cong / Nét tự do (`Brush`, `Pencil`):* Nội suy chuỗi điểm (`Polyline` / `Bezier`) thành chuỗi `mouseDown → moveTo(...) → mouseUp` với độ trễ nhỏ (`~2–5ms/điểm`) để engine vẽ của Paint không bị rớt điểm.
     * *Tô màu (`Fill`):* Click chính xác vào tâm vùng kín.

5. **Agent 5 — Visual Critic & Recovery Agent (Giám khảo thị giác & Tự sửa lỗi):**
   * **Nhiệm vụ:** Chạy kiểm tra **sau mỗi Layer** (không đợi vẽ xong hết mới phát hiện hỏng):
     * Chụp riêng vùng **Canvas hiện tại (`current_canvas.png`)**, phủ lưới tọa độ giống ảnh mẫu và gửi cặp ảnh `(reference, current_canvas)` cho Vision LLM (kèm chỉ số sai khác nhẹ như Edge/Color Diff theo từng vùng).
     * Đánh giá 2 việc:
       1. Có lỗi nghiêm trọng không (như `Fill` bị tràn ra toàn màn hình do viền hở, hoặc khối hình bị lệch vị trí)? → Nếu có, ra lệnh **`Ctrl+Z` (Undo)** quay lại trạng thái sạch trước đó và điều chỉnh tọa độ/vẽ khép viền lại.
       2. Nếu đạt ngưỡng → duyệt sang Layer tiếp theo hoặc đề xuất thêm nét tinh chỉnh cuối (`Refinement Pass`).

---

## 3. Các thuật toán cốt lõi giúp vẽ giống ảnh mẫu thay vì "vẽ đại"

1. **Canvas Calibration & DPI-Aware Projection:** Chuẩn hóa toàn bộ tọa độ về `[0..1000]` trên riêng vùng Canvas (tách biệt khỏi tọa độ màn hình), tránh lệch 100% khi thay đổi kích thước cửa sổ Paint hoặc độ phân giải màn hình.
2. **Coarse-to-Fine Layer Decomposition:** Bắt buộc vẽ từ mảng lớn đến chi tiết nhỏ, tận dụng tối đa các công cụ có sẵn của Paint (`Fill`, `Oval`, `Rectangle`, `Line`) cho khối lớn trước khi dùng `Brush` vẽ tay.
3. **Hybrid Computer Vision + Vision LLM (Khuyến nghị mạnh cho ảnh phức tạp):**
   * Với ảnh mẫu đơn giản (icon, ngôi nhà, phong cảnh hoạt hình): Vision LLM tự phân tích hình khối + tọa độ là đủ.
   * Với ảnh mẫu nhiều chi tiết/đường cong phức tạp: kết hợp thuật toán xử lý ảnh nhẹ (**Pillow / OpenCV**: lọc bảng màu K-Means + trích xuất đường bao `Contours` / `Douglas-Peucker simplification`) để sinh bộ nét vector chính xác, còn AI Agent đóng vai trò **điều phối, chọn công cụ, kiểm tra và quyết định sửa lỗi**.
4. **RGB Exact Color Injection (`Edit colors`):** Dùng hộp thoại nhập mã RGB thay vì ước lượng màu bằng mắt trên bảng màu.
5. **Vector Stroke Batching:** Gộp tất cả nét vẽ dùng chung `(tool, size, color)` chạy liền một mạch bằng Executor, giảm tới ~80–90% số lần gọi LLM.
6. **Layer-level Visual Critic + Undo Checkpoint (`Ctrl+Z`):** Xem mỗi Layer là một transaction; nếu Critic đánh dấu lỗi (đặc biệt lỗi tràn màu `Fill`), nhấn `Ctrl+Z` hoàn tác tức thì để vẽ lại sạch sẽ.

---

## 4. Lộ trình triển khai dự kiến trong `desktop-automation/`

* **Giai đoạn 1 — Desktop Adapter & Calibration (`core/desktop_adapter.py`):**
  * Mở `mspaint.exe`, bật DPI Awareness, đo chính xác vùng Canvas, test thao tác chuột mượt + đọc UIA Ribbon + chọn màu RGB qua `Edit colors`.
* **Giai đoạn 2 — Art Director & Hybrid Analyzer (`agents/art_director.py`):**
  * Nhận `reference.png`, phủ lưới `0..1000`, sinh `PaintingPlan` nhiều Layer (hỗ trợ cả chế độ thuần Vision LLM và chế độ kết hợp trích xuất đường nét/màu sắc).
* **Giai đoạn 3 — Executor & UI Specialist (`agents/tool_specialist.py`, `agents/stroke_executor.py`):**
  * Chạy batch lệnh vẽ và chuyển đổi công cụ/màu tối ưu (bỏ qua đổi tool nếu đã khớp trạng thái trước).
* **Giai đoạn 4 — Visual Critic Loop & Undo Recovery (`agents/visual_critic.py`):**
  * Chụp lại Canvas sau mỗi Layer, chấm điểm khớp với ảnh mẫu, tự `Ctrl+Z` và tinh chỉnh lại nếu sai lệch.
* **Giai đoạn 5 — Kết hợp với bộ Prompt chuẩn:**
  * Đưa các thuật toán mới kiểm chứng được từ hệ thống Desktop Multi-Agent này bổ sung vào [../prompt.md](../prompt.md).

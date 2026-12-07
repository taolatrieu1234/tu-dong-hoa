from dataclasses import dataclass
import math
import subprocess
import time

from core import win32_input


@dataclass(frozen=True)
class CanvasBox:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def to_screen(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        """Chieu toa do chuan hoa [0..1000] thanh pixel man hinh vat ly."""
        cx = max(0.0, min(1000.0, float(norm_x)))
        cy = max(0.0, min(1000.0, float(norm_y)))
        sx = int(round(self.left + (cx / 1000.0) * max(1, self.width - 1)))
        sy = int(round(self.top + (cy / 1000.0) * max(1, self.height - 1)))
        return sx, sy

    def to_normalized(self, screen_x: int, screen_y: int) -> tuple[float, float]:
        nx = ((screen_x - self.left) / max(1, self.width - 1)) * 1000.0
        ny = ((screen_y - self.top) / max(1, self.height - 1)) * 1000.0
        return max(0.0, min(1000.0, nx)), max(0.0, min(1000.0, ny))


def interpolate_line(
    p1: tuple[int, int],
    p2: tuple[int, int],
    step_px: float = 8.0,
) -> list[tuple[int, int]]:
    """Noi suy doan thang thanh chuoi diem deu nhau de MS Paint khong bi dut net."""
    x1, y1 = p1
    x2, y2 = p2
    dist = math.hypot(x2 - x1, y2 - y1)
    steps = max(2, int(math.ceil(dist / max(1.0, step_px))))
    points = []
    for i in range(steps + 1):
        t = i / steps
        points.append((int(round(x1 + (x2 - x1) * t)), int(round(y1 + (y2 - y1) * t))))
    return points


def build_polyline_screen_points(
    canvas: CanvasBox,
    norm_points: list[tuple[float, float]],
    step_px: float = 8.0,
) -> list[tuple[int, int]]:
    if not norm_points:
        return []
    screen_pts = [canvas.to_screen(x, y) for x, y in norm_points]
    if len(screen_pts) == 1:
        return screen_pts

    dense = []
    for idx in range(len(screen_pts) - 1):
        seg = interpolate_line(screen_pts[idx], screen_pts[idx + 1], step_px=step_px)
        if idx > 0 and seg:
            seg = seg[1:]
        dense.extend(seg)
    return dense


def build_circle_norm_points(
    cx: float, cy: float, radius: float, segments: int = 36
) -> list[tuple[float, float]]:
    pts = []
    for i in range(segments + 1):
        angle = (2.0 * math.pi * i) / segments
        pts.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return pts


def detect_white_canvas_box(
    rgb_bytes: bytes,
    width: int,
    height: int,
    origin_x: int = 0,
    origin_y: int = 0,
    search_top_offset: int = 130,
    search_bottom_margin: int = 36,
    white_threshold: int = 248,
) -> CanvasBox | None:
    """
    Quet buffer RGB cua cua so Paint de tim hinh chu nhat giay ve mau trang lon nhat.
    Tra ve CanvasBox theo toa do man hinh, hoac None neu khong tim thay.
    """
    if not rgb_bytes or width < 100 or height < 200:
        return None

    y_start = min(height - 1, max(0, search_top_offset))
    y_end = max(y_start + 1, height - max(0, search_bottom_margin))
    row_stride = width * 3

    def is_white(idx: int) -> bool:
        return (
            rgb_bytes[idx] >= white_threshold
            and rgb_bytes[idx + 1] >= white_threshold
            and rgb_bytes[idx + 2] >= white_threshold
        )

    # Tim dong co doan mau trang dai nhat nam trong vung ve
    best_row_run = (0, 0, 0)  # (len, left_x, right_x)
    best_y = -1
    step_y = max(1, (y_end - y_start) // 40)

    for y in range(y_start, y_end, step_y):
        row_off = y * row_stride
        run_start = -1
        for x in range(10, width - 10, 2):
            if is_white(row_off + x * 3):
                if run_start == -1:
                    run_start = x
            else:
                if run_start != -1:
                    run_len = x - run_start
                    if run_len > best_row_run[0]:
                        best_row_run = (run_len, run_start, x - 1)
                        best_y = y
                    run_start = -1
        if run_start != -1:
            run_len = (width - 10) - run_start
            if run_len > best_row_run[0]:
                best_row_run = (run_len, run_start, width - 11)
                best_y = y

    run_len, left_x, right_x = best_row_run
    if run_len < 80 or best_y < 0:
        return None

    # Tinh chinh bien trai/phai tai best_y theo tung pixel
    row_off = best_y * row_stride
    while left_x > 0 and is_white(row_off + (left_x - 1) * 3):
        left_x -= 1
    while right_x < width - 1 and is_white(row_off + (right_x + 1) * 3):
        right_x += 1

    # Tim bien tren va bien duoi bang 3 diem ngang de tranh bi cat som boi net ve giua giay
    sample_xs = [
        min(width - 1, left_x + 12),
        (left_x + right_x) // 2,
        max(0, right_x - 12),
    ]

    def row_has_canvas_white(y_idx: int) -> bool:
        off = y_idx * row_stride
        return any(is_white(off + sx * 3) for sx in sample_xs)

    top_y = best_y
    while top_y > y_start and row_has_canvas_white(top_y - 1):
        top_y -= 1

    bottom_y = best_y
    while bottom_y < y_end - 1 and row_has_canvas_white(bottom_y + 1):
        bottom_y += 1

    canvas_w = right_x - left_x + 1
    canvas_h = bottom_y - top_y + 1
    if canvas_w < 80 or canvas_h < 80:
        return None

    # Thu hep nhe 2px tranh cham vien cua khung Paint
    return CanvasBox(
        left=origin_x + left_x + 2,
        top=origin_y + top_y + 2,
        width=max(20, canvas_w - 4),
        height=max(20, canvas_h - 4),
    )


class PaintController:
    """Bo dieu khien mo Microsoft Paint, hieu chuan vung Canvas va ve thu nghiem."""

    def find_paint_window(self) -> dict | None:
        by_class = win32_input.find_windows(class_name="MSPaintApp")
        if by_class:
            return by_class[0]
        by_title = win32_input.find_windows(title_contains="Paint")
        for w in by_title:
            # Tranh nham cua so VS Code hoac trinh duyet co chu Paint
            if w["title"].strip().lower().endswith("paint"):
                return w
        return None

    def open_and_calibrate(self, launch_wait_s: float = 2.0) -> tuple[int, CanvasBox, str]:
        win32_input.enable_dpi_awareness()

        win = self.find_paint_window()
        if not win:
            subprocess.Popen(["mspaint.exe"])
            deadline = time.time() + max(4.0, launch_wait_s * 2)
            while time.time() < deadline:
                time.sleep(0.35)
                win = self.find_paint_window()
                if win:
                    break
            if not win:
                raise RuntimeError("Khong tim thay cua so Microsoft Paint sau khi khoi chay.")
            time.sleep(0.7)

        hwnd = win["hwnd"]
        win32_input.focus_and_maximize_window(hwnd)

        # Kiem tra child MSPaintView neu co
        children = win32_input.find_child_windows(hwnd)
        view_rect = None
        for child in children:
            if "mspaintview" in child["class"].lower():
                view_rect = child["rect"]
                break

        w_left, w_top, w_right, w_bottom = win32_input.get_window_rect(hwnd)
        if view_rect:
            cap_left, cap_top, cap_right, cap_bottom = view_rect
            top_offset = 4
            bottom_margin = 4
        else:
            cap_left, cap_top, cap_right, cap_bottom = w_left, w_top, w_right, w_bottom
            top_offset = 155
            bottom_margin = 42

        cap_w = max(1, cap_right - cap_left)
        cap_h = max(1, cap_bottom - cap_top)

        rgb = win32_input.capture_rect_rgb(cap_left, cap_top, cap_w, cap_h)
        detected = detect_white_canvas_box(
            rgb,
            cap_w,
            cap_h,
            origin_x=cap_left,
            origin_y=cap_top,
            search_top_offset=top_offset,
            search_bottom_margin=bottom_margin,
        )

        if detected:
            return hwnd, detected, "pixel_white_scan"

        # Fallback an toan neu chua quet duoc giay trang
        fallback_box = CanvasBox(
            left=cap_left + 40,
            top=cap_top + top_offset + 20,
            width=max(200, cap_w - 80),
            height=max(200, cap_h - top_offset - bottom_margin - 40),
        )
        return hwnd, fallback_box, "geometric_fallback"

    def draw_calibration_pattern(self, hwnd: int, canvas: CanvasBox, log_fn=None):
        """Ve khung kiem tra + ngoi nha & mat troi co ban de xac minh toa do Canvas."""
        win32_input.focus_and_maximize_window(hwnd)

        strokes = [
            # 1. Khung vien kiem tra bien canvas [40..960]
            ("Khung bien canvas", [(40, 40), (960, 40), (960, 960), (40, 960), (40, 40)]),
            # 2. Than ngoi nha
            ("Than ngoi nha", [(320, 520), (680, 520), (680, 820), (320, 820), (320, 520)]),
            # 3. Mai nha tam giac
            ("Mai nha", [(290, 520), (500, 320), (710, 520)]),
            # 4. Cua chinh
            ("Cua chinh", [(455, 820), (455, 650), (545, 650), (545, 820)]),
            # 5. Mat troi goc tren phai
            ("Mat troi", build_circle_norm_points(800, 210, 65, segments=32)),
        ]

        for name, norm_pts in strokes:
            if log_fn:
                log_fn(f"Dang ve: {name}...")
            pts = build_polyline_screen_points(canvas, norm_pts, step_px=10.0)
            win32_input.drag_path(pts, step_delay_s=0.003)
            time.sleep(0.12)

    def undo(self, hwnd: int):
        win32_input.focus_and_maximize_window(hwnd)
        win32_input.send_hotkey(win32_input.VK_CONTROL, win32_input.VK_Z)

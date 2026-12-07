import math
import time

from agents.tool_specialist import ToolSpecialistAgent
from core import win32_input
from core.paint_adapter import CanvasBox, build_polyline_screen_points


def _rect_norm_points(x1: float, y1: float, x2: float, y2: float) -> list[tuple[float, float]]:
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]


def _ellipse_norm_points(x1: float, y1: float, x2: float, y2: float) -> list[tuple[float, float]]:
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    rx = abs(x2 - x1) / 2.0
    ry = abs(y2 - y1) / 2.0
    pts = []
    segs = 32
    for i in range(segs + 1):
        ang = (2.0 * math.pi * i) / segs
        pts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return pts


def compute_changed_area_pct(
    before_rgb: bytes, after_rgb: bytes, width: int, height: int
) -> float:
    """Tinh % dien tich pixel thay doi mau giua 2 anh chup Canvas (phat hien tran mau Fill)."""
    if not before_rgb or not after_rgb or len(before_rgb) != len(after_rgb):
        return 0.0
    sample_n = 64
    changed = 0
    total = sample_n * sample_n
    for ty in range(sample_n):
        sy = min(height - 1, int((ty + 0.5) * height / sample_n))
        row_off = sy * width * 3
        for tx in range(sample_n):
            sx = min(width - 1, int((tx + 0.5) * width / sample_n))
            idx = row_off + sx * 3
            diff = (
                abs(before_rgb[idx] - after_rgb[idx])
                + abs(before_rgb[idx + 1] - after_rgb[idx + 1])
                + abs(before_rgb[idx + 2] - after_rgb[idx + 2])
            )
            if diff > 45:
                changed += 1
    return (changed / total) * 100.0


class StrokeExecutorAgent:
    """Agent 4: Thuc thi batch net ve, hinh hoc va to mau kem Per-Fill Leak Guard."""

    def __init__(self, tool_specialist: ToolSpecialistAgent):
        self.tools = tool_specialist

    def _draw_scanline_strips(
        self,
        hwnd: int,
        canvas: CanvasBox,
        strips: list,
        rgb: list[int],
        api_key: str,
        stop_event=None,
    ) -> int:
        self.tools.set_color_rgb(hwnd, rgb, api_key=api_key)
        self.tools.select_tool("brush")
        count = 0
        for seg in strips:
            if (stop_event and stop_event.is_set()) or win32_input.is_key_pressed(
                win32_input.VK_ESCAPE
            ):
                if stop_event:
                    stop_event.set()
                break
            norm_pts = [(p[0], p[1]) for p in seg]
            screen_pts = build_polyline_screen_points(canvas, norm_pts, step_px=6.0)
            win32_input.drag_path(screen_pts, step_delay_s=0.001)
            count += 1
            time.sleep(0.01)
        return count

    def execute_operations(
        self,
        hwnd: int,
        canvas: CanvasBox,
        operations: list[dict],
        api_key: str = "",
        stop_event=None,
        log_fn=None,
    ) -> int:
        executed_count = 0
        for op in operations:
            if (stop_event and stop_event.is_set()) or win32_input.is_key_pressed(
                win32_input.VK_ESCAPE
            ):
                if stop_event:
                    stop_event.set()
                break

            ready, guard_reason = win32_input.ensure_window_ready_for_drawing(hwnd)
            if not ready:
                raise RuntimeError(f"Pre-Draw Guard: {guard_reason}")

            tool = op.get("tool", "brush")
            rgb = op.get("colorRgb", [0, 0, 0])
            pts = op.get("points", [])
            if not pts:
                continue

            if tool != "eraser":
                self.tools.set_color_rgb(hwnd, rgb, api_key=api_key)

            self.tools.select_tool(tool)

            if tool == "fill":
                expected_pct = float(op.get("expectedPct", 100.0))
                fallback_strips = op.get("fallbackStrips")
                use_leak_guard = bool(fallback_strips) and expected_pct < 65.0

                before_rgb = None
                if use_leak_guard:
                    try:
                        before_rgb = win32_input.capture_rect_rgb(
                            canvas.left, canvas.top, canvas.width, canvas.height
                        )
                    except Exception:
                        before_rgb = None

                sx, sy = canvas.to_screen(pts[0][0], pts[0][1])
                win32_input.click_at(sx, sy)
                time.sleep(0.14)

                if use_leak_guard and before_rgb is not None:
                    try:
                        after_rgb = win32_input.capture_rect_rgb(
                            canvas.left, canvas.top, canvas.width, canvas.height
                        )
                        changed_pct = compute_changed_area_pct(
                            before_rgb, after_rgb, canvas.width, canvas.height
                        )
                        if changed_pct > max(expected_pct * 2.0, expected_pct + 25.0):
                            if log_fn:
                                log_fn(
                                    f"Leak Guard: Fill tràn ({changed_pct:.1f}% > kỳ vọng {expected_pct:.1f}%) → Ctrl+Z & tô Scanline an toàn..."
                                )
                            win32_input.send_hotkey(
                                win32_input.VK_CONTROL, win32_input.VK_Z
                            )
                            time.sleep(0.12)
                            self.tools.active_tool = None
                            executed_count += self._draw_scanline_strips(
                                hwnd,
                                canvas,
                                fallback_strips,
                                rgb,
                                api_key,
                                stop_event=stop_event,
                            )
                            continue
                    except Exception:
                        pass

                executed_count += 1
                continue

            if tool in ("rectangle", "oval", "line") and len(pts) >= 2:
                x1, y1 = pts[0][0], pts[0][1]
                x2, y2 = pts[-1][0], pts[-1][1]

                if self.tools.has_tool(tool):
                    p1 = canvas.to_screen(x1, y1)
                    p2 = canvas.to_screen(x2, y2)
                    screen_pts = build_polyline_screen_points(
                        canvas, [(x1, y1), (x2, y2)], step_px=10.0
                    )
                    win32_input.drag_path([p1, *screen_pts, p2], step_delay_s=0.0015)
                    self.tools.commit_active_shape(tool)
                else:
                    if tool == "rectangle":
                        norm_poly = _rect_norm_points(x1, y1, x2, y2)
                    elif tool == "oval":
                        norm_poly = _ellipse_norm_points(x1, y1, x2, y2)
                    else:
                        norm_poly = [(x1, y1), (x2, y2)]
                    screen_pts = build_polyline_screen_points(
                        canvas, norm_poly, step_px=5.0
                    )
                    win32_input.drag_path(screen_pts, step_delay_s=0.0015)

                executed_count += 1
                time.sleep(0.025)
                continue

            # brush / pencil / eraser: noi suy day (4px) va toc do muot
            norm_pts = [(p[0], p[1]) for p in pts]
            screen_pts = build_polyline_screen_points(canvas, norm_pts, step_px=4.0)
            win32_input.drag_path(screen_pts, step_delay_s=0.001)
            executed_count += 1
            time.sleep(0.01)

        if log_fn and executed_count:
            log_fn(f"Executor: Đã vẽ xong {executed_count} thao tác.")
        return executed_count

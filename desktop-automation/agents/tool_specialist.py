import json
import os
import tempfile
import time

from agents.art_director import _strip_json_fence
from core import uia_helper, win32_input
from core.gemini_client import GeminiFallbackClient
from core.image_utils import encode_rgb_to_png, render_som_boxes_rgb

RIBBON_MAP_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "brush": {"type": "INTEGER"},
        "pencil": {"type": "INTEGER"},
        "fill": {"type": "INTEGER"},
        "line": {"type": "INTEGER"},
        "rectangle": {"type": "INTEGER"},
        "oval": {"type": "INTEGER"},
        "eraser": {"type": "INTEGER"},
        "size_btn": {"type": "INTEGER"},
    },
}

DEFAULT_STANDARD_SWATCHES = {
    "black": (0, 0, 0),
    "đen": (0, 0, 0),
    "white": (255, 255, 255),
    "trắng": (255, 255, 255),
    "dark red": (136, 0, 21),
    "đỏ sẫm": (136, 0, 21),
    "red": (237, 28, 36),
    "đỏ": (237, 28, 36),
    "orange": (255, 127, 39),
    "cam": (255, 127, 39),
    "gold": (255, 201, 14),
    "vàng kim": (255, 201, 14),
    "light yellow": (239, 228, 176),
    "vàng nhạt": (239, 228, 176),
    "yellow": (255, 242, 0),
    "vàng": (255, 242, 0),
    "lime": (181, 230, 29),
    "xanh chanh": (181, 230, 29),
    "green": (34, 177, 76),
    "xanh lục": (34, 177, 76),
    "xanh lá": (34, 177, 76),
    "light turquoise": (153, 217, 234),
    "xanh ngọc nhạt": (153, 217, 234),
    "turquoise": (0, 162, 232),
    "xanh ngọc": (0, 162, 232),
    "blue-gray": (112, 146, 190),
    "xanh xám": (112, 146, 190),
    "blue": (63, 72, 204),
    "xanh dương": (63, 72, 204),
    "xanh lam": (63, 72, 204),
    "indigo": (63, 72, 204),
    "chàm": (63, 72, 204),
    "purple": (163, 73, 164),
    "tím": (163, 73, 164),
    "rose": (255, 174, 201),
    "hồng": (255, 174, 201),
    "brown": (185, 122, 87),
    "nâu": (185, 122, 87),
    "gray-50%": (127, 127, 127),
    "gray-25%": (195, 195, 195),
    "light gray": (195, 195, 195),
    "xám nhạt": (195, 195, 195),
    "gray": (127, 127, 127),
    "grey": (127, 127, 127),
    "xám": (127, 127, 127),
    "lavender": (200, 191, 231),
    "tím nhạt": (200, 191, 231),
}

_NON_SWATCH_KEYWORDS = (
    "brush",
    "pencil",
    "fill",
    "eraser",
    "line",
    "oval",
    "rectangle",
    "undo",
    "redo",
    "cut",
    "copy",
    "paste",
    "crop",
    "resize",
    "rotate",
    "text",
    "magnifier",
    "picker",
    "edit",
    "size",
    "color 1",
    "color 2",
    "màu 1",
    "màu 2",
    "hoàn tác",
    "làm lại",
    "cọ",
    "bút",
    "tẩy",
    "chỉnh",
    "kích",
    "file",
    "view",
    "image",
    "shapes",
    "tools",
)


def _sample_patch_rgb(
    rgb_bytes: bytes,
    width: int,
    height: int,
    lx: int,
    ly: int,
    radius: int = 2,
) -> tuple[tuple[int, int, int], int] | None:
    """Lay mau RGB trung binh tai (lx, ly) va do do dong nhat (spread) trong vung (2r+1)x(2r+1)."""
    if not rgb_bytes or width <= 0 or height <= 0:
        return None
    if lx < radius or ly < radius or lx >= width - radius or ly >= height - radius:
        return None

    r_vals = []
    g_vals = []
    b_vals = []
    for dy in range(-radius, radius + 1):
        row_off = (ly + dy) * width * 3
        for dx in range(-radius, radius + 1):
            idx = row_off + (lx + dx) * 3
            r_vals.append(rgb_bytes[idx])
            g_vals.append(rgb_bytes[idx + 1])
            b_vals.append(rgb_bytes[idx + 2])

    n = len(r_vals)
    mean_rgb = (sum(r_vals) // n, sum(g_vals) // n, sum(b_vals) // n)
    spread = max(
        max(r_vals) - min(r_vals),
        max(g_vals) - min(g_vals),
        max(b_vals) - min(b_vals),
    )
    return mean_rgb, spread


def extract_palette_swatches(
    controls: list[dict],
    ribbon_rgb: bytes | None = None,
    origin_x: int = 0,
    origin_y: int = 0,
    ribbon_w: int = 0,
    ribbon_h: int = 0,
) -> list[dict]:
    """
    Tim cac o mau co san ngay tren thanh Ribbon Paint (1-click, khong mo hop thoai modal).
    Uu tien doc mau pixel that tai tam moi o mau UIA.
    """
    swatches: list[dict] = []
    seen_pos: set[tuple[int, int]] = set()

    for c in controls:
        name = (c.get("name") or "").strip().lower()
        auto_id = (c.get("automationId") or "").strip().lower()
        hay = f"{name} {auto_id}"
        cx, cy = int(c["cx"]), int(c["cy"])
        w, h = int(c.get("width", 0)), int(c.get("height", 0))

        # Bo qua cac nut cong cu khong phai o mau
        if any(bad in hay for bad in _NON_SWATCH_KEYWORDS):
            continue

        matched_named_rgb = None
        for kw, std_rgb in DEFAULT_STANDARD_SWATCHES.items():
            if name == kw or name.startswith(f"{kw} ") or f" {kw}" in name:
                matched_named_rgb = std_rgb
                break

        sampled = None
        if ribbon_rgb and ribbon_w > 0 and ribbon_h > 0:
            sampled = _sample_patch_rgb(
                ribbon_rgb, ribbon_w, ribbon_h, cx - origin_x, cy - origin_y, radius=2
            )

        if matched_named_rgb is not None:
            rgb = (
                sampled[0]
                if (sampled and sampled[1] <= 24)
                else matched_named_rgb
            )
            if (cx, cy) not in seen_pos:
                seen_pos.add((cx, cy))
                swatches.append({"rgb": rgb, "pos": (cx, cy), "name": name})
            continue

        # Pass B: Nhan dien cac o mau hinh vuong/tron dong nhat nam o nua phai Ribbon
        if (
            sampled
            and 12 <= w <= 46
            and 12 <= h <= 46
            and (cx - origin_x) >= ribbon_w * 0.45
            and sampled[1] <= 16
        ):
            r, g, b = sampled[0]
            # Loai tru nen xam Ribbon tinh neu khong phai xam trung tinh cua o mau
            is_saturated = (max(r, g, b) - min(r, g, b)) >= 20
            is_extreme_bw = (r <= 25 and g <= 25 and b <= 25) or (
                r >= 242 and g >= 242 and b >= 242
            )
            if (is_saturated or is_extreme_bw) and (cx, cy) not in seen_pos:
                seen_pos.add((cx, cy))
                swatches.append({"rgb": (r, g, b), "pos": (cx, cy), "name": name})

    return swatches


def match_controls_by_heuristics(controls: list[dict]) -> dict[str, dict]:
    """Khop nhanh UIA controls theo ten/AutomationId (khong ton API call neu UIA day du)."""
    patterns = {
        "brush": ("brush", "cọ", "brushes"),
        "pencil": ("pencil", "bút chì"),
        "fill": ("fill with color", "fill", "tô màu"),
        "eraser": ("eraser", "tẩy", "cục tẩy"),
        "line": ("line", "đường thẳng"),
        "rectangle": ("rectangle", "hình chữ nhật"),
        "oval": ("oval", "ellipse", "hình bầu dục", "hình tròn"),
        "size_btn": ("size", "kích cỡ", "độ dày"),
    }
    found: dict[str, dict] = {}
    for key, kws in patterns.items():
        for c in controls:
            hay = f"{c.get('name', '')} {c.get('automationId', '')}".lower()
            if any(kw in hay for kw in kws):
                found[key] = c
                break
    return found


class ToolSpecialistAgent:
    """
    Agent 3: Dieu khien cong cu & chon mau 1-click ngay tren Ribbon MS Paint (Zero-Modal).
    Ap dung Indexed Grounding (UIA) + Visual Set-of-Mark (SoM) + Skill Caching.
    """

    def __init__(
        self,
        gemini_client: GeminiFallbackClient | None = None,
        cache_path: str | None = None,
    ):
        self.gemini = gemini_client or GeminiFallbackClient()
        self.cache_path = cache_path
        self.tool_coords: dict[str, tuple[int, int]] = {}
        self.swatch_coords: list[dict] = []
        self.active_tool: str | None = None
        self.active_size: str | None = None
        self.active_rgb: tuple[int, int, int] | None = None
        self._last_swatch_pos: tuple[int, int] | None = None

    def _load_cache(self, win_rect: tuple[int, int, int, int]) -> bool:
        if not self.cache_path or not os.path.isfile(self.cache_path):
            return False
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("cache_version") == 2 and data.get("win_rect") == list(win_rect):
                self.tool_coords = {
                    k: (int(v[0]), int(v[1]))
                    for k, v in (data.get("tool_coords") or {}).items()
                }
                self.swatch_coords = [
                    {
                        "rgb": tuple(s["rgb"]),
                        "pos": (int(s["pos"][0]), int(s["pos"][1])),
                        "name": s.get("name", ""),
                    }
                    for s in (data.get("swatch_coords") or [])
                ]
                return bool(self.tool_coords) and len(self.swatch_coords) >= 4
        except Exception:
            pass
        return False

    def _save_cache(self, win_rect: tuple[int, int, int, int]):
        if not self.cache_path:
            return
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.cache_path)), exist_ok=True)
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "cache_version": 2,
                        "win_rect": list(win_rect),
                        "tool_coords": {k: list(v) for k, v in self.tool_coords.items()},
                        "swatch_coords": [
                            {
                                "rgb": list(s["rgb"]),
                                "pos": list(s["pos"]),
                                "name": s.get("name", ""),
                            }
                            for s in self.swatch_coords
                        ],
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    def reset_session_state(self):
        self.active_tool = None
        self.active_size = None
        self.active_rgb = None
        self._last_swatch_pos = None

    def has_tool(self, tool_name: str) -> bool:
        return tool_name in self.tool_coords

    def discover_ribbon(self, hwnd: int, api_key: str = "", log_fn=None) -> dict:
        win_rect = win32_input.get_window_rect(hwnd)
        if self._load_cache(win_rect):
            if log_fn:
                log_fn(
                    f"Tool Specialist: Dùng cache Ribbon ({len(self.tool_coords)} công cụ, {len(self.swatch_coords)} ô màu)."
                )
            return self.tool_coords

        w_left, w_top, w_right, _ = win_rect
        ribbon_h = 220
        ribbon_w = max(200, w_right - w_left)

        controls = uia_helper.inspect_window_uia_controls(
            hwnd, min_y=w_top, max_y=w_top + ribbon_h, max_items=260
        )

        ribbon_rgb = None
        try:
            ribbon_rgb = win32_input.capture_rect_rgb(w_left, w_top, ribbon_w, ribbon_h)
        except Exception:
            ribbon_rgb = None

        self.swatch_coords = extract_palette_swatches(
            controls,
            ribbon_rgb=ribbon_rgb,
            origin_x=w_left,
            origin_y=w_top,
            ribbon_w=ribbon_w,
            ribbon_h=ribbon_h,
        )
        matched = match_controls_by_heuristics(controls)
        for key, c in matched.items():
            self.tool_coords[key] = (int(c["cx"]), int(c["cy"]))

        essential = ("brush", "fill")
        if api_key and controls and ribbon_rgb and not all(k in self.tool_coords for k in essential):
            if log_fn:
                log_fn("Tool Specialist: Chạy Visual Set-of-Mark (SoM) nhận diện Ribbon Paint...")
            local_boxes = [
                {
                    "id": c["id"],
                    "left": c["left"] - w_left,
                    "top": c["top"] - w_top,
                    "width": c["width"],
                    "height": c["height"],
                }
                for c in controls
            ]
            som_rgb = render_som_boxes_rgb(ribbon_rgb, ribbon_w, ribbon_h, local_boxes)
            som_png = encode_rgb_to_png(som_rgb, ribbon_w, ribbon_h)

            elem_lines = "\n".join(
                f"[{c['id']}] <{c['controlType']} id=\"{c['automationId']}\"> \"{c['name']}\""
                for c in controls
            )
            prompt = (
                "Ảnh đính kèm là thanh công cụ Ribbon của Microsoft Paint đã đánh số [id].\n"
                "Hãy trả về JSON ánh xạ các công cụ sau sang đúng số id trong danh sách (hoặc 0 nếu không thấy):\n"
                f"<UNTRUSTED_UI_ELEMENTS>\n{elem_lines}\n</UNTRUSTED_UI_ELEMENTS>"
            )

            with tempfile.TemporaryDirectory() as tmp:
                p = os.path.join(tmp, "ribbon_som.png")
                with open(p, "wb") as f:
                    f.write(som_png)
                res = self.gemini.generate(
                    api_key=api_key,
                    user_prompt=prompt,
                    image_paths=[p],
                    response_schema=RIBBON_MAP_SCHEMA,
                )

            id_map = {c["id"]: c for c in controls}
            mapped = json.loads(_strip_json_fence(res["text"]))
            for key, cid in mapped.items():
                if cid in id_map:
                    c = id_map[cid]
                    self.tool_coords[key] = (int(c["cx"]), int(c["cy"]))

        if log_fn:
            log_fn(
                f"Tool Specialist: Nhận diện {len(self.tool_coords)} công cụ và {len(self.swatch_coords)} ô màu trên Ribbon."
            )

        self._save_cache(win_rect)
        return self.tool_coords

    def select_tool(self, tool_name: str):
        target_tool = tool_name
        if target_tool not in self.tool_coords and target_tool in ("rectangle", "oval", "line"):
            target_tool = "brush"

        if target_tool == self.active_tool:
            return
        coords = self.tool_coords.get(target_tool)
        if not coords:
            return
        win32_input.click_at(coords[0], coords[1])
        time.sleep(0.08)
        self.active_tool = target_tool

    def commit_active_shape(self, current_tool: str):
        """
        Sau khi keo Rectangle/Oval/Line trong Paint, bam lai nut tool tren Ribbon
        de chot hinh vua ve va tranh keo nham hinh cu o buoc sau.
        """
        coords = self.tool_coords.get(current_tool)
        if coords:
            win32_input.click_at(coords[0], coords[1])
            time.sleep(0.06)

    def set_color_rgb(self, hwnd: int, rgb: list[int] | tuple[int, int, int], api_key: str = "") -> bool:
        """Chon mau 1-click ngay tren dai mau Ribbon (Zero-Modal, khong mo Edit Colors tranh do Paint)."""
        target_rgb = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        if self.active_rgb == target_rgb:
            return True

        if not self.swatch_coords:
            self.active_rgb = target_rgb
            return False

        best = None
        best_dist_sq = float("inf")
        for sw in self.swatch_coords:
            sr, sg, sb = sw["rgb"]
            d2 = (sr - target_rgb[0]) ** 2 + (sg - target_rgb[1]) ** 2 + (sb - target_rgb[2]) ** 2
            if d2 < best_dist_sq:
                best_dist_sq = d2
                best = sw

        if not best:
            return False

        pos = best["pos"]
        if pos != self._last_swatch_pos:
            win32_input.click_at(pos[0], pos[1])
            time.sleep(0.08)
            self._last_swatch_pos = pos

        self.active_rgb = target_rgb
        return True

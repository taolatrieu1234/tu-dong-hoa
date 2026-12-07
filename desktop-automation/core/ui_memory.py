import json
import os
import re
import tempfile
import time

from agents.art_director import _clamp_int, _strip_json_fence
from core.gemini_client import GeminiFallbackClient
from core.image_utils import (
    decode_png_to_rgb,
    encode_rgb_to_png,
    load_image_as_rgb,
    render_grid_overlay_rgb,
    save_rgb_image,
)

LEARN_UI_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "appName": {"type": "STRING"},
        "layoutSummary": {"type": "STRING"},
        "elements": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "key": {"type": "STRING"},
                    "label": {"type": "STRING"},
                    "role": {
                        "type": "STRING",
                        "enum": ["input", "button", "list", "area", "avoid_warning"],
                    },
                    "bbox": {
                        "type": "ARRAY",
                        "items": {"type": "INTEGER"},
                    },
                    "hint": {"type": "STRING"},
                },
                "required": ["key", "label", "role", "bbox"],
            },
        },
    },
    "required": ["appName", "layoutSummary", "elements"],
}

LEARN_UI_SYSTEM_PROMPT = """Bạn là Chuyên gia lập Bản đồ Giao diện (Visual UI Atlas Mapper).
Bạn được xem MỘT ẢNH CHỤP MÀN HÌNH GIAO DIỆN MẪU của ứng dụng có phủ lưới tọa độ chuẩn hóa [0..1000] (trục X trái->phải 0..1000, trục Y trên->dưới 0..1000).

NHIỆM VỤ: Trích xuất tối đa 22 vùng/nút chức năng quan trọng nhất trên ảnh để làm "Bộ nhớ giao diện" giúp AI click chính xác tuyệt đối về sau:
1. Các ô nhập liệu (role="input"): ô tìm kiếm, ô nhập chat/soạn tin, ô nhập địa chỉ...
2. Các nút bấm chính (role="button"): nút gửi, thả like, đính kèm, soạn mới, đóng/xác nhận, Play/Save...
3. Các vùng danh sách/nội dung chính (role="list" hoặc role="area"): danh sách hội thoại bên trái, khung lịch sử tin nhắn đã gửi bên phải...
4. QUAN TRỌNG — Các nút/vùng DỄ BẤM NHẦM nằm sát ô nhập (role="avoid_warning"): ví dụ hàng icon phía trên ô chat Zalo (nút chụp kèm cửa sổ Zalo [Z], sticker...) để AI biết mà tránh nhầm!

Quy tắc tọa độ:
- bbox = [x1, y1, x2, y2] trong khoảng 0..1000 tính theo toàn ảnh mẫu đã gửi.
- Đo thật chính xác tâm và viền của từng nút theo lưới số màu xanh trên ảnh."""


def _slugify(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip().lower()).strip("_")
    return clean or "app_ui"


def _crop_rgb_patch(
    rgb: bytes, w: int, h: int, cx_px: int, cy_px: int, box_w_px: int, box_h_px: int
) -> tuple[bytes, int, int]:
    """Cat template patch nho (toi da 32x24) quanh tam phan tu de so khop anh cuc bo."""
    pw = max(14, min(32, box_w_px))
    ph = max(12, min(24, box_h_px))
    # Giu chieu chan cho gon
    pw = min(w, pw)
    ph = min(h, ph)
    x0 = max(0, min(w - pw, cx_px - pw // 2))
    y0 = max(0, min(h - ph, cy_px - ph // 2))
    out = bytearray(pw * ph * 3)
    src_stride = w * 3
    dst_row = pw * 3
    mv = memoryview(rgb)
    for r in range(ph):
        s_off = (y0 + r) * src_stride + x0 * 3
        out[r * dst_row : (r + 1) * dst_row] = mv[s_off : s_off + dst_row]
    return bytes(out), pw, ph


def _find_best_patch_match(
    screen_rgb: bytes,
    screen_w: int,
    screen_h: int,
    patch_rgb: bytes,
    patch_w: int,
    patch_h: int,
    exp_cx: int,
    exp_cy: int,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    search_radius: int = 64,
) -> tuple[int, int, float]:
    """
    Coarse-to-Fine SAD Template Matching theo ty le (scale-aware):
    Tim vi tri khop nhat quanh (exp_cx, exp_cy) trong ban kinh +-search_radius.
    Tra ve (matched_cx, matched_cy, confidence_pct).
    """
    scaled_pw = max(6, int(round(patch_w * scale_x)))
    scaled_ph = max(6, int(round(patch_h * scale_y)))
    exp_x0 = exp_cx - scaled_pw // 2
    exp_y0 = exp_cy - scaled_ph // 2

    max_x0 = screen_w - scaled_pw
    max_y0 = screen_h - scaled_ph
    if max_x0 <= 0 or max_y0 <= 0:
        return exp_cx, exp_cy, 0.0

    # Tap diem mau tho (8x6) trong patch de quet cuc nhanh
    coarse_pts = []
    step_px_x = max(1, patch_w // 6)
    step_px_y = max(1, patch_h // 5)
    for py in range(1, patch_h, step_px_y):
        for px in range(1, patch_w, step_px_x):
            pidx = (py * patch_w + px) * 3
            coarse_pts.append(
                (
                    min(scaled_pw - 1, max(0, int(round(px * scale_x)))),
                    min(scaled_ph - 1, max(0, int(round(py * scale_y)))),
                    patch_rgb[pidx],
                    patch_rgb[pidx + 1],
                    patch_rgb[pidx + 2],
                )
            )
    if not coarse_pts:
        return exp_cx, exp_cy, 0.0

    # Kiem tra do tuong phan patch: tranh truot ngau nhien tren nen don sac phang
    n_pts = float(len(coarse_pts))
    mean_r = sum(p[2] for p in coarse_pts) / n_pts
    mean_g = sum(p[3] for p in coarse_pts) / n_pts
    mean_b = sum(p[4] for p in coarse_pts) / n_pts
    patch_dev = sum(
        abs(p[2] - mean_r) + abs(p[3] - mean_g) + abs(p[4] - mean_b)
        for p in coarse_pts
    ) / (n_pts * 3.0)
    if patch_dev < 4.5:
        return exp_cx, exp_cy, 0.0

    x_min = max(0, exp_x0 - search_radius)
    x_max = min(max_x0, exp_x0 + search_radius)
    y_min = max(0, exp_y0 - search_radius)
    y_max = min(max_y0, exp_y0 + search_radius)

    best_err = float("inf")
    best_x0, best_y0 = max(0, min(max_x0, exp_x0)), max(0, min(max_y0, exp_y0))
    row_stride = screen_w * 3

    for cy0 in range(y_min, y_max + 1, 4):
        for cx0 in range(x_min, x_max + 1, 4):
            err = (abs(cx0 - exp_x0) + abs(cy0 - exp_y0)) // 2
            for dx, dy, pr, pg, pb in coarse_pts:
                sidx = (cy0 + dy) * row_stride + (cx0 + dx) * 3
                err += (
                    abs(screen_rgb[sidx] - pr)
                    + abs(screen_rgb[sidx + 1] - pg)
                    + abs(screen_rgb[sidx + 2] - pb)
                )
                if err >= best_err:
                    break
            if err < best_err:
                best_err = err
                best_x0, best_y0 = cx0, cy0

    # Tinh chinh (step=1, +/-4px) voi mat do mau day hon
    fine_pts = []
    fstep_x = max(1, patch_w // 10)
    fstep_y = max(1, patch_h // 8)
    for py in range(0, patch_h, fstep_y):
        for px in range(0, patch_w, fstep_x):
            pidx = (py * patch_w + px) * 3
            fine_pts.append(
                (
                    min(scaled_pw - 1, max(0, int(round(px * scale_x)))),
                    min(scaled_ph - 1, max(0, int(round(py * scale_y)))),
                    patch_rgb[pidx],
                    patch_rgb[pidx + 1],
                    patch_rgb[pidx + 2],
                )
            )

    best_fine_err = float("inf")
    fx_best, fy_best = best_x0, best_y0
    for cy0 in range(max(0, best_y0 - 4), min(max_y0, best_y0 + 4) + 1):
        for cx0 in range(max(0, best_x0 - 4), min(max_x0, best_x0 + 4) + 1):
            err = 0
            for dx, dy, pr, pg, pb in fine_pts:
                sidx = (cy0 + dy) * row_stride + (cx0 + dx) * 3
                err += (
                    abs(screen_rgb[sidx] - pr)
                    + abs(screen_rgb[sidx + 1] - pg)
                    + abs(screen_rgb[sidx + 2] - pb)
                )
                if err >= best_fine_err:
                    break
            if err < best_fine_err:
                best_fine_err = err
                fx_best, fy_best = cx0, cy0

    mae = best_fine_err / float(max(1, len(fine_pts) * 3))
    confidence = max(0.0, min(100.0, round(100.0 * (1.0 - mae / 90.0), 1)))
    return fx_best + scaled_pw // 2, fy_best + scaled_ph // 2, confidence


def parse_learned_ui_map(raw_text: str) -> dict:
    clean = _strip_json_fence(raw_text)
    parsed = json.loads(clean)
    if not isinstance(parsed, dict):
        raise ValueError("Phản hồi học giao diện không phải JSON object.")

    elements = []
    for raw_el in (parsed.get("elements") or [])[:25]:
        if not isinstance(raw_el, dict):
            continue
        bbox = raw_el.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
            continue
        x1 = _clamp_int(bbox[0], 0, 990, 0)
        y1 = _clamp_int(bbox[1], 0, 990, 0)
        x2 = _clamp_int(bbox[2], x1 + 4, 1000, x1 + 20)
        y2 = _clamp_int(bbox[3], y1 + 4, 1000, y1 + 20)
        role = str(raw_el.get("role") or "button").lower()
        if role not in ("input", "button", "list", "area", "avoid_warning"):
            role = "button"
        label = str(raw_el.get("label") or raw_el.get("key") or "").strip()
        if not label:
            continue
        elements.append(
            {
                "key": _slugify(str(raw_el.get("key") or label)),
                "label": label,
                "role": role,
                "bbox": [x1, y1, x2, y2],
                "nx": (x1 + x2) // 2,
                "ny": (y1 + y2) // 2,
                "hint": str(raw_el.get("hint") or "").strip(),
            }
        )

    return {
        "appName": str(parsed.get("appName") or "Ứng dụng mẫu").strip(),
        "layoutSummary": str(parsed.get("layoutSummary") or "").strip(),
        "elements": elements,
    }


def format_ui_memory_prompt(profile_name: str, matched_elements: list[dict]) -> str:
    if not matched_elements:
        return ""
    lines = []
    for el in matched_elements:
        role = el.get("role", "button")
        prefix = "TRÁNH BẤM NHẦM" if role == "avoid_warning" else role
        hint_s = f" | {el['hint']}" if el.get("hint") else ""
        method = el.get("match_method", "norm")
        conf = el.get("confidence", 0)
        lines.append(
            f"[{el['id']}] <{prefix} ({method} {conf}%) xy=\"{el['nx']},{el['ny']}\"> "
            f"\"{el['label']}\"{hint_s}"
        )
    return "\n".join(lines)


class UIMemoryStore:
    """Kho luu tru va so khop Bo nho Giao dien theo Anh mau (Visual UI Atlas)."""

    def __init__(
        self,
        atlas_path: str | None = None,
        patches_dir: str | None = None,
        gemini_client: GeminiFallbackClient | None = None,
    ):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.atlas_path = atlas_path or os.path.join(base_dir, "ui_atlas.json")
        self.patches_dir = patches_dir or os.path.join(base_dir, "assets", "ui_atlas_patches")
        self.gemini = gemini_client or GeminiFallbackClient()
        self._profiles: dict[str, dict] = {}
        self._patch_cache: dict[str, tuple[bytes, int, int]] = {}
        self._load()

    def _load(self):
        if os.path.isfile(self.atlas_path):
            try:
                with open(self.atlas_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
                    self._profiles = data["profiles"]
            except Exception:
                self._profiles = {}

    def _save(self):
        parent = os.path.dirname(self.atlas_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.atlas_path, "w", encoding="utf-8") as f:
            json.dump({"profiles": self._profiles}, f, ensure_ascii=False, indent=2)

    def list_profiles(self) -> list[dict]:
        return [
            {
                "id": pid,
                "appName": p.get("appName", pid),
                "windowKeyword": p.get("windowKeyword", ""),
                "elementsCount": len(p.get("elements") or []),
                "layoutSummary": p.get("layoutSummary", ""),
            }
            for pid, p in self._profiles.items()
        ]

    def delete_profile(self, profile_id: str) -> bool:
        if profile_id in self._profiles:
            del self._profiles[profile_id]
            self._save()
            return True
        return False

    def learn_from_reference_image(
        self,
        api_key: str,
        image_path: str,
        window_keyword: str,
        app_name: str | None = None,
    ) -> dict:
        clean_kw = (window_keyword or "").strip()
        if not clean_kw:
            raise ValueError("Vui lòng nhập từ khóa tiêu đề cửa sổ ứng dụng (VD: Zalo, Messenger).")
        if not image_path or not os.path.isfile(image_path):
            raise FileNotFoundError(f"Không tìm thấy ảnh giao diện mẫu: {image_path}")

        rgb, rw, rh = load_image_as_rgb(image_path, max_dim=1360)
        gridded = render_grid_overlay_rgb(rgb, rw, rh, step_norm=100)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_img = save_rgb_image(
                gridded, rw, rh, os.path.join(tmp, "ui_grid.jpg"), quality=80
            )
            res = self.gemini.generate(
                api_key=api_key,
                user_prompt=(
                    f"Đây là ảnh giao diện mẫu của ứng dụng '{app_name or clean_kw}' "
                    f"(từ khóa cửa sổ: '{clean_kw}', kích thước {rw}x{rh}). "
                    "Hãy phân tích và trả về JSON bản đồ tất cả nút, ô nhập liệu, vùng nội dung và vùng dễ bấm nhầm."
                ),
                system_prompt=LEARN_UI_SYSTEM_PROMPT,
                image_paths=[tmp_img],
                response_schema=LEARN_UI_SCHEMA,
                task_tier="vision_hard",
            )

        learned = parse_learned_ui_map(res["text"])
        if not learned["elements"]:
            raise ValueError("AI không trích xuất được phần tử giao diện nào từ ảnh mẫu.")

        profile_id = _slugify(app_name or clean_kw)
        patch_folder = os.path.join(self.patches_dir, profile_id)
        os.makedirs(patch_folder, exist_ok=True)

        stored_elements = []
        for idx, el in enumerate(learned["elements"], start=1):
            x1, y1, x2, y2 = el["bbox"]
            cx_px = int(round((el["nx"] / 1000.0) * max(1, rw - 1)))
            cy_px = int(round((el["ny"] / 1000.0) * max(1, rh - 1)))
            bw_px = max(12, int(round(((x2 - x1) / 1000.0) * rw)))
            bh_px = max(12, int(round(((y2 - y1) / 1000.0) * rh)))

            patch_file = ""
            if el["role"] in ("input", "button", "avoid_warning") and bw_px <= rw * 0.6:
                patch_rgb, pw, ph = _crop_rgb_patch(rgb, rw, rh, cx_px, cy_px, bw_px, bh_px)
                patch_file = os.path.join(patch_folder, f"{idx}_{el['key']}.png")
                with open(patch_file, "wb") as pf:
                    pf.write(encode_rgb_to_png(patch_rgb, pw, ph))
                self._patch_cache[patch_file] = (patch_rgb, pw, ph)

            stored = dict(el)
            stored["patchPath"] = patch_file
            stored_elements.append(stored)

        profile = {
            "id": profile_id,
            "appName": app_name or learned["appName"] or clean_kw,
            "windowKeyword": clean_kw,
            "layoutSummary": learned["layoutSummary"],
            "refSize": [rw, rh],
            "updatedAt": int(time.time()),
            "elements": stored_elements,
        }
        self._profiles[profile_id] = profile
        self._save()
        return {
            "profile": profile,
            "model_used": res["model_used"],
            "elements_count": len(stored_elements),
        }

    def _get_patch(self, path: str) -> tuple[bytes, int, int] | None:
        if not path or not os.path.isfile(path):
            return None
        if path in self._patch_cache:
            return self._patch_cache[path]
        try:
            with open(path, "rb") as f:
                rgb, w, h = decode_png_to_rgb(f.read())
            self._patch_cache[path] = (rgb, w, h)
            return rgb, w, h
        except Exception:
            return None

    def match_window(
        self,
        active_title: str,
        window_rect: tuple[int, int, int, int],
        monitor_rgb: bytes,
        monitor_bounds: tuple[int, int, int, int],
    ) -> dict | None:
        """
        Tim profile trong Atlas khop voi tieu de cua so dang active,
        roi khop tung nut bang Template Matching + quy doi toa do cua so thuc.
        """
        low_title = (active_title or "").lower()
        if not low_title or not self._profiles:
            return None

        matched_profile = None
        for prof in self._profiles.values():
            kw = (prof.get("windowKeyword") or "").strip().lower()
            if kw and kw in low_title:
                matched_profile = prof
                break
        if not matched_profile:
            return None

        w_left, w_top, w_right, w_bottom = window_rect
        win_w = max(1, w_right - w_left)
        win_h = max(1, w_bottom - w_top)
        mon_l, mon_t, mon_w, mon_h = monitor_bounds
        ref_w, ref_h = matched_profile.get("refSize") or [win_w, win_h]
        scale_x = win_w / float(max(1, ref_w))
        scale_y = win_h / float(max(1, ref_h))

        results = []
        for idx, el in enumerate(matched_profile.get("elements") or [], start=1):
            exp_screen_x = w_left + int(round((el["nx"] / 1000.0) * max(1, win_w - 1)))
            exp_screen_y = w_top + int(round((el["ny"] / 1000.0) * max(1, win_h - 1)))

            best_sx, best_sy = exp_screen_x, exp_screen_y
            method = "window_norm"
            conf = 72.0

            patch_data = self._get_patch(el.get("patchPath") or "")
            if (
                patch_data
                and monitor_rgb
                and 0.45 <= scale_x <= 2.4
                and 0.45 <= scale_y <= 2.4
            ):
                p_rgb, pw, ph = patch_data
                rel_cx = exp_screen_x - mon_l
                rel_cy = exp_screen_y - mon_t
                if 0 <= rel_cx < mon_w and 0 <= rel_cy < mon_h:
                    mx, my, m_conf = _find_best_patch_match(
                        monitor_rgb,
                        mon_w,
                        mon_h,
                        p_rgb,
                        pw,
                        ph,
                        rel_cx,
                        rel_cy,
                        scale_x=scale_x,
                        scale_y=scale_y,
                        search_radius=68,
                    )
                    if m_conf >= 68.0:
                        best_sx = mon_l + mx
                        best_sy = mon_t + my
                        conf = m_conf
                        method = "template"

            nx = max(0, min(1000, int(round(((best_sx - mon_l) / float(max(1, mon_w - 1))) * 1000.0))))
            ny = max(0, min(1000, int(round(((best_sy - mon_t) / float(max(1, mon_h - 1))) * 1000.0))))
            x1, y1, x2, y2 = el["bbox"]
            bw = max(8, int(round(((x2 - x1) / 1000.0) * win_w)))
            bh = max(8, int(round(((y2 - y1) / 1000.0) * win_h)))
            results.append(
                {
                    "id": f"M{idx}",
                    "key": el["key"],
                    "label": el["label"],
                    "role": el["role"],
                    "hint": el.get("hint", ""),
                    "cx": best_sx,
                    "cy": best_sy,
                    "nx": nx,
                    "ny": ny,
                    "left": best_sx - bw // 2,
                    "top": best_sy - bh // 2,
                    "width": bw,
                    "height": bh,
                    "confidence": conf,
                    "match_method": method,
                }
            )

        return {
            "profile_id": matched_profile["id"],
            "appName": matched_profile["appName"],
            "layoutSummary": matched_profile.get("layoutSummary", ""),
            "elements": results,
        }

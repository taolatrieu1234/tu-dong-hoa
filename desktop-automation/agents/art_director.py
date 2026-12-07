import json
import os
import tempfile

from core.cv_vectorizer import crop_rgb_normalized, vectorize_image_to_layers
from core.gemini_client import GeminiFallbackClient
from core.image_utils import (
    encode_rgb_to_png,
    extract_dominant_palette,
    load_image_as_rgb,
    render_grid_overlay_rgb,
)

VALID_TOOLS = ("brush", "pencil", "line", "rectangle", "oval", "fill", "eraser")
VALID_SIZES = ("thin", "medium", "thick")

ROI_CROP_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "isScreenshotWithMargins": {"type": "BOOLEAN"},
        "cropBox": {
            "type": "ARRAY",
            "items": {"type": "INTEGER"},
        },
    },
    "required": ["summary", "isScreenshotWithMargins", "cropBox"],
}

PAINTING_PLAN_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "layers": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "purpose": {"type": "STRING"},
                    "operations": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "tool": {"type": "STRING", "enum": list(VALID_TOOLS)},
                                "size": {"type": "STRING", "enum": list(VALID_SIZES)},
                                "colorRgb": {
                                    "type": "ARRAY",
                                    "items": {"type": "INTEGER"},
                                },
                                "points": {
                                    "type": "ARRAY",
                                    "items": {
                                        "type": "ARRAY",
                                        "items": {"type": "INTEGER"},
                                    },
                                },
                                "note": {"type": "STRING"},
                            },
                            "required": ["tool", "size", "colorRgb", "points"],
                        },
                    },
                },
                "required": ["name", "operations"],
            },
        },
    },
    "required": ["summary", "layers"],
}


def build_art_director_system_prompt() -> str:
    return "\n".join(
        [
            "Bạn là Art Director Agent chuyên phân rã bức ảnh mẫu thành kế hoạch vẽ nhiều lớp (Coarse-to-Fine / Painter's Algorithm) trong Microsoft Paint.",
            "Ảnh mẫu đã được phủ sẵn lưới tọa độ chuẩn hóa [0..1000] theo chiều ngang X (trái=0, phải=1000) và chiều dọc Y (trên=0, dưới=1000).",
            "",
            "Quy tắc thiết kế kế hoạch vẽ:",
            "1. Chia thành 2 đến 5 Layer từ sau ra trước (Layer 0: nền/mảng lớn -> Layer 1: khối hình học chính -> Layer 2: vật thể phụ -> Layer 3: chi tiết nhỏ).",
            "2. Chọn công cụ phù hợp cho từng nét (tool):",
            "   - 'rectangle': Kéo hình chữ nhật với đúng 2 điểm [[x1, y1], [x2, y2]].",
            "   - 'oval': Kéo hình tròn/elip với đúng 2 điểm [[x1, y1], [x2, y2]].",
            "   - 'line': Kéo đoạn thẳng với đúng 2 điểm [[x1, y1], [x2, y2]].",
            "   - 'brush' hoặc 'pencil': Vẽ đường gấp khúc / đường cong tự do qua danh sách điểm [[x1, y1], [x2, y2], [x3, y3], ...].",
            "   - 'fill': Đổ màu vùng kín với đúng 1 điểm [[cx, cy]].",
            "   - 'eraser': Tẩy sửa với chuỗi điểm [[x1, y1], ...].",
            "3. Gom nhóm các nét cùng màu/cùng công cụ liên tiếp (Hybrid Batching).",
            "4. Toàn bộ colorRgb là mảng 3 số nguyên [R, G, B] trong khoảng 0..255.",
            "5. Toàn bộ tọa độ x, y là số nguyên nằm gọn trong [10..990].",
        ]
    )


def _strip_json_fence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2:
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            s = "\n".join(lines).strip()
    return s


def _clamp_int(val, lo: int, hi: int, default: int = 0) -> int:
    try:
        return max(lo, min(hi, int(round(float(val)))))
    except Exception:
        return default


def normalize_painting_operations(raw_ops: list) -> list[dict]:
    ops = []
    for raw in raw_ops or []:
        if not isinstance(raw, dict):
            continue
        tool = str(raw.get("tool", "brush")).strip().lower()
        if tool not in VALID_TOOLS:
            tool = "brush"

        size = str(raw.get("size", "medium")).strip().lower()
        if size not in VALID_SIZES:
            size = "medium"

        raw_rgb = raw.get("colorRgb") or [0, 0, 0]
        if not isinstance(raw_rgb, (list, tuple)) or len(raw_rgb) < 3:
            rgb = [0, 0, 0]
        else:
            rgb = [_clamp_int(raw_rgb[i], 0, 255, 0) for i in range(3)]

        pts = []
        for p in raw.get("points") or []:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                pts.append([_clamp_int(p[0], 5, 995, 500), _clamp_int(p[1], 5, 995, 500)])

        if not pts:
            continue
        if tool in ("line", "rectangle", "oval") and len(pts) < 2:
            continue
        if tool == "fill":
            pts = [pts[0]]

        op = {
            "tool": tool,
            "size": size,
            "colorRgb": rgb,
            "points": pts,
            "note": str(raw.get("note", "")).strip(),
        }
        if "expectedPct" in raw:
            op["expectedPct"] = float(raw["expectedPct"])
        if isinstance(raw.get("fallbackStrips"), list):
            op["fallbackStrips"] = raw["fallbackStrips"]
        ops.append(op)
    return ops


def parse_painting_plan(raw_text: str) -> dict:
    clean = _strip_json_fence(raw_text)
    parsed = json.loads(clean)
    if not isinstance(parsed, dict):
        raise ValueError("Kế hoạch vẽ không phải JSON object.")

    layers = []
    for idx, raw_layer in enumerate((parsed.get("layers") or [])[:6]):
        if not isinstance(raw_layer, dict):
            continue
        ops = normalize_painting_operations(raw_layer.get("operations") or [])
        if not ops:
            continue
        layers.append(
            {
                "index": idx,
                "name": str(raw_layer.get("name") or f"Layer {idx}").strip(),
                "purpose": str(raw_layer.get("purpose") or "").strip(),
                "operations": ops,
            }
        )

    if not layers:
        raise ValueError("Art Director không tạo được Layer vẽ hợp lệ nào.")

    return {
        "summary": str(parsed.get("summary") or "Kế hoạch vẽ theo ảnh mẫu").strip(),
        "layers": layers,
    }


def parse_roi_crop_box(raw_text: str) -> tuple[str, list[int]]:
    parsed = json.loads(_strip_json_fence(raw_text))
    summary = str(parsed.get("summary") or "Bức tranh mẫu").strip()
    is_ss = bool(parsed.get("isScreenshotWithMargins"))
    box = parsed.get("cropBox")
    if (
        not is_ss
        or not isinstance(box, (list, tuple))
        or len(box) < 4
    ):
        return summary, [0, 0, 1000, 1000]

    x1 = _clamp_int(box[0], 0, 900, 0)
    y1 = _clamp_int(box[1], 0, 900, 0)
    x2 = _clamp_int(box[2], x1 + 50, 1000, 1000)
    y2 = _clamp_int(box[3], y1 + 50, 1000, 1000)
    if (x2 - x1) < 250 or (y2 - y1) < 250:
        return summary, [0, 0, 1000, 1000]
    return summary, [x1, y1, x2, y2]


class ArtDirectorAgent:
    """
    Agent 1: Ket hop Gemini Vision (tim vung tranh ROI + tom tat ngu nghia)
    va CV Vectorizer (trich xuat mang mau & duong net chinh xac tung pixel).
    """

    def __init__(self, gemini_client: GeminiFallbackClient | None = None):
        self.gemini = gemini_client or GeminiFallbackClient()

    def detect_artwork_roi(
        self, api_key: str, ref_rgb: bytes, ref_w: int, ref_h: int
    ) -> tuple[str, list[int], str]:
        gridded_rgb = render_grid_overlay_rgb(ref_rgb, ref_w, ref_h, step_norm=100)
        gridded_png = encode_rgb_to_png(gridded_rgb, ref_w, ref_h)

        prompt = (
            "Ảnh đã phủ lưới tọa độ chuẩn hóa [0..1000]. Hãy quan sát:\n"
            "- Nếu đây là ảnh chụp màn hình có thanh công cụ (ví dụ thanh Ribbon Paint cũ, thanh tiêu đề, hoặc viền xám trống thừa xung quanh), "
            "đặt isScreenshotWithMargins=true và trả về cropBox=[x1, y1, x2, y2] bao gọn đúng vùng bức tranh chính (không chứa thanh công cụ hay lề xám).\n"
            "- Nếu cả bức ảnh đã là tranh thuần túy, đặt isScreenshotWithMargins=false và cropBox=[0, 0, 1000, 1000]."
        )

        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "roi_grid.png")
            with open(p, "wb") as f:
                f.write(gridded_png)
            res = self.gemini.generate(
                api_key=api_key,
                user_prompt=prompt,
                image_paths=[p],
                response_schema=ROI_CROP_SCHEMA,
            )

        summary, crop_box = parse_roi_crop_box(res["text"])
        return summary, crop_box, res["model_used"]

    def create_plan(
        self,
        api_key: str,
        reference_image_path: str,
        detail_mode: str = "hybrid_cv",
        paint_palette_rgbs: list[tuple[int, int, int]] | None = None,
    ) -> dict:
        ref_rgb, ref_w, ref_h = load_image_as_rgb(reference_image_path, max_dim=800)

        # Che do mac dinh: Hybrid CV (AI cat bo thanh cong cu thua + CV trich xuat duong net chinh xac)
        if detail_mode != "ai_sketch":
            summary = "Tranh vẽ mẫu"
            crop_box = [0, 0, 1000, 1000]
            model_used = "cv_vectorizer"
            try:
                summary, crop_box, model_used = self.detect_artwork_roi(
                    api_key, ref_rgb, ref_w, ref_h
                )
            except Exception:
                pass

            crop_rgb, cw, ch = crop_rgb_normalized(ref_rgb, ref_w, ref_h, crop_box)
            palette = extract_dominant_palette(crop_rgb, cw, ch, max_colors=8)
            cv_mode = "detailed" if detail_mode == "detailed" else "standard"
            plan = vectorize_image_to_layers(
                crop_rgb,
                cw,
                ch,
                palette_rgbs=paint_palette_rgbs,
                detail_mode=cv_mode,
            )
            plan["summary"] = f"{summary} ({plan['summary']})"
            return {
                "plan": plan,
                "palette": palette,
                "ref_rgb": crop_rgb,
                "ref_size": (cw, ch),
                "crop_box": crop_box,
                "model_used": model_used,
            }

        # Che do ai_sketch: Thuan Vision LLM tu phac thao hinh khoi
        palette = extract_dominant_palette(ref_rgb, ref_w, ref_h, max_colors=8)
        gridded_rgb = render_grid_overlay_rgb(ref_rgb, ref_w, ref_h, step_norm=100)
        gridded_png = encode_rgb_to_png(gridded_rgb, ref_w, ref_h)
        palette_lines = (
            "\n".join(f"- RGB{c['rgb']} (chiếm ~{c['pct']}%)" for c in palette)
            or "- Đen RGB[0, 0, 0]"
        )
        user_prompt = (
            f"Hãy phân tích ảnh mẫu đính kèm ({ref_w}x{ref_h}, lưới 0..1000) và tạo kế hoạch vẽ phác thảo trong MS Paint.\n"
            f"<EXTRACTED_PALETTE>\n{palette_lines}\n</EXTRACTED_PALETTE>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_img = os.path.join(tmp, "reference_gridded.png")
            with open(tmp_img, "wb") as f:
                f.write(gridded_png)
            res = self.gemini.generate(
                api_key=api_key,
                system_prompt=build_art_director_system_prompt(),
                user_prompt=user_prompt,
                image_paths=[tmp_img],
                response_schema=PAINTING_PLAN_SCHEMA,
            )

        plan = parse_painting_plan(res["text"])
        return {
            "plan": plan,
            "palette": palette,
            "ref_rgb": ref_rgb,
            "ref_size": (ref_w, ref_h),
            "crop_box": [0, 0, 1000, 1000],
            "model_used": res["model_used"],
        }

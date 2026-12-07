import json
import os
import tempfile

from agents.art_director import (
    VALID_SIZES,
    VALID_TOOLS,
    _strip_json_fence,
    normalize_painting_operations,
)
from core.gemini_client import GeminiFallbackClient
from core.image_utils import (
    compute_canvas_diff,
    encode_rgb_to_png,
    render_grid_overlay_rgb,
)

CRITIC_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "verdict": {
            "type": "STRING",
            "enum": ["PASS", "RETRY_UNDO", "REFINE"],
        },
        "reason": {"type": "STRING"},
        "undoCount": {"type": "INTEGER"},
        "correctiveOperations": {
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
    "required": ["verdict", "reason", "undoCount", "correctiveOperations"],
}


def build_critic_system_prompt() -> str:
    return "\n".join(
        [
            "Bạn là Visual Critic Agent (Self-Verification / Reflexion) kiểm tra chất lượng tranh đang vẽ trên MS Paint so với ảnh mẫu.",
            "Bạn nhận được 2 ảnh đã phủ lưới [0..1000]:",
            "- Ảnh 1: Ảnh mẫu gốc (reference).",
            "- Ảnh 2: Trạng thái Canvas hiện tại sau khi vừa vẽ xong một Layer.",
            "Ngoài ra bạn nhận <UI_DELTA_METRICS> gồm % độ tương đồng và các vùng sai lệch lớn nhất.",
            "",
            "Quyết định verdict:",
            "- 'PASS': Layer vừa vẽ khớp tương đối hợp lý (nhớ rằng các Layer sau sẽ vẽ tiếp chi tiết, nên đừng bắt bẻ chi tiết chưa tới lượt).",
            "- 'RETRY_UNDO': Lỗi nghiêm trọng ở Layer vừa vẽ (ví dụ tô màu Fill bị tràn khắp màn hình, hình bị lệch hẳn tọa độ, sai hình hoàn toàn). Ghi rõ undoCount (số bước Ctrl+Z cần hoàn tác) và correctiveOperations thay thế nếu có.",
            "- 'REFINE': Hình tổng thể ổn nhưng còn thiếu 1-3 nét nhỏ bổ sung ngay trong correctiveOperations.",
        ]
    )


def detect_fill_overflow(
    layer: dict,
    prev_cov_pct: float,
    diff_metrics: dict,
) -> bool:
    """Phat hien nhanh su co tran mau (flood-fill leak) ngay bang chi so UI Delta (0ms)."""
    fill_ops = [op for op in layer.get("operations", []) if op.get("tool") == "fill"]
    if not fill_ops:
        return False

    # Neu day la Layer to nen toan trang (expectedPct >= 75%) thi do la chu dich
    if all(float(op.get("expectedPct", 0.0)) >= 75.0 for op in fill_ops):
        return False

    cur_cov = float(diff_metrics.get("cur_non_white_pct", 0.0))
    ref_cov = float(diff_metrics.get("ref_non_white_pct", 0.0))
    jump = cur_cov - prev_cov_pct

    # Neu 1 lan Fill khien vung to tang vot > 45% va vuot xa do phu cua anh mau
    if jump > 45.0 and cur_cov > ref_cov + 28.0 and cur_cov >= 80.0:
        return True
    return False


def parse_critic_response(raw_text: str) -> dict:
    parsed = json.loads(_strip_json_fence(raw_text))
    verdict = str(parsed.get("verdict", "PASS")).upper()
    if verdict not in ("PASS", "RETRY_UNDO", "REFINE"):
        verdict = "PASS"

    try:
        undo_count = max(0, min(20, int(parsed.get("undoCount", 0))))
    except Exception:
        undo_count = 0

    return {
        "verdict": verdict,
        "reason": str(parsed.get("reason") or "").strip(),
        "undoCount": undo_count,
        "correctiveOperations": normalize_painting_operations(
            parsed.get("correctiveOperations") or []
        ),
    }


class VisualCriticAgent:
    """Agent 5: So sanh UI Delta + Vision LLM sau moi Layer va kich hoat Undo Checkpoint khi can."""

    def __init__(self, gemini_client: GeminiFallbackClient | None = None):
        self.gemini = gemini_client or GeminiFallbackClient()

    def evaluate_layer(
        self,
        api_key: str,
        ref_rgb: bytes,
        ref_size: tuple[int, int],
        cur_rgb: bytes,
        cur_size: tuple[int, int],
        layer: dict,
        prev_cov_pct: float,
        is_final_layer: bool = False,
    ) -> dict:
        ref_w, ref_h = ref_size
        cur_w, cur_h = cur_size
        diff = compute_canvas_diff(ref_rgb, ref_w, ref_h, cur_rgb, cur_w, cur_h)

        # Kiem tra nhanh bang toan hoc truoc (khong ton API call neu tran mau ro rang)
        if detect_fill_overflow(layer, prev_cov_pct, diff):
            non_fill_ops = [
                op for op in layer.get("operations", []) if op.get("tool") != "fill"
            ]
            return {
                "verdict": "RETRY_UNDO",
                "reason": (
                    f"Phát hiện tràn màu Fill (độ phủ tăng từ {prev_cov_pct}% lên "
                    f"{diff['cur_non_white_pct']}%, vượt mức ảnh mẫu {diff['ref_non_white_pct']}%)."
                ),
                "undoCount": len(layer.get("operations", [])),
                "correctiveOperations": non_fill_ops,
                "diff": diff,
                "source": "deterministic_guard",
            }

        ref_grid_png = encode_rgb_to_png(
            render_grid_overlay_rgb(ref_rgb, ref_w, ref_h, step_norm=200), ref_w, ref_h
        )
        cur_grid_png = encode_rgb_to_png(
            render_grid_overlay_rgb(cur_rgb, cur_w, cur_h, step_norm=200), cur_w, cur_h
        )

        hotspot_text = (
            "\n".join(
                f"- Vùng {h['region']}: sai khác ~{h['error_pct']}%"
                for h in diff["hotspots"]
            )
            or "- Không có vùng lệch lớn bất thường."
        )
        user_prompt = (
            f"Vừa thực thi xong Layer '{layer.get('name', '')}' "
            f"({'Layer cuối' if is_final_layer else 'Layer trung gian'}).\n"
            f"<UI_DELTA_METRICS>\n"
            f"Độ tương đồng tổng thể: {diff['similarity_pct']}%\n"
            f"Độ phủ màu Canvas hiện tại: {diff['cur_non_white_pct']}% (Ảnh mẫu: {diff['ref_non_white_pct']}%)\n"
            f"Các vùng sai lệch cao nhất:\n{hotspot_text}\n"
            f"</UI_DELTA_METRICS>\n"
            f"Hãy đối chiếu Ảnh 1 (Mẫu) và Ảnh 2 (Canvas hiện tại) để đánh giá."
        )

        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "ref.png")
            p2 = os.path.join(tmp, "cur.png")
            with open(p1, "wb") as f:
                f.write(ref_grid_png)
            with open(p2, "wb") as f:
                f.write(cur_grid_png)

            res = self.gemini.generate(
                api_key=api_key,
                system_prompt=build_critic_system_prompt(),
                user_prompt=user_prompt,
                image_paths=[p1, p2],
                response_schema=CRITIC_SCHEMA,
            )

        verdict = parse_critic_response(res["text"])
        verdict["diff"] = diff
        verdict["model_used"] = res["model_used"]
        return verdict

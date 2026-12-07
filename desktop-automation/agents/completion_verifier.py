from datetime import datetime
import json

from agents.art_director import _clamp_int, _strip_json_fence
from core.desktop_adapter import format_ui_elements_prompt
from core.gemini_client import GeminiClientError, GeminiFallbackClient

VERIFIER_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "verified": {"type": "BOOLEAN"},
        "confidence": {"type": "INTEGER"},
        "missingEvidence": {"type": "STRING"},
        "nextHint": {"type": "STRING"},
    },
    "required": ["verified", "confidence", "missingEvidence", "nextHint"],
}

VERIFIER_SYSTEM_PROMPT = """Bạn là Agent 5 — Verification Critic ĐỘC LẬP & NGHIÊM KHẮC của hệ thống Desktop Multi-Agent.
Agent thực thi vừa tuyên bố đã hoàn thành <USER_GOAL>. Nhiệm vụ của bạn là KHÔNG tin lời khai đó, mà đối chiếu thẳng vào:
1. ẢNH CHỤP MÀN HÌNH MỚI NHẤT sau thao tác cuối cùng,
2. <CURRENT_TIME> (đồng hồ hệ thống thực tế),
3. <ACTION_HISTORY> (kết quả thực thi & lỗi/chặn thực tế).

QUY TẮC KIỂM CHỨNG BẮT BUỘC:
- Chỉ trả về verified=true khi có BẰNG CHỨNG THỰC TẾ rõ ràng trong ảnh chụp hoặc output của tool chứng minh toàn bộ <USER_GOAL> đã hoàn tất:
  * Gửi tin nhắn / Email / Bình luận: PHẢI nhìn thấy nội dung tin nhắn mục tiêu đã xuất hiện trong khung hội thoại đã gửi (nếu chữ mới nằm trong ô nhập nháp, hoặc đang mở nhầm menu chụp màn hình/cài đặt/cửa sổ khác -> verified=false!).
  * Yêu cầu có hẹn giờ (VD "lúc 20:17"): Nếu <CURRENT_TIME> chưa đạt giờ đó và chưa thực hiện sau thời điểm đó -> verified=false!
  * Chạy ứng dụng / game / build code: PHẢI thấy cửa sổ app/game mở lên hoặc output terminal xác nhận chạy thành công không lỗi.
  * Tạo/sửa file: PHẢI thấy [OK] Đã lưu file đúng yêu cầu trong <ACTION_HISTORY>.
- Nếu verified=false: ghi thật cụ thể lỗi/bằng chứng thiếu vào "missingEvidence" và hướng dẫn sửa trực tiếp trong "nextHint" (VD: "Đang mở menu chụp màn hình Zalo, hãy bấm Esc rồi click vào ô nhập tin nhắn ở dưới cùng y≈965")."""


def parse_verification_result(raw_text: str) -> dict:
    clean = _strip_json_fence(raw_text)
    parsed = json.loads(clean)
    if not isinstance(parsed, dict):
        raise ValueError("Phản hồi Verification không phải JSON object.")
    return {
        "verified": bool(parsed.get("verified")),
        "confidence": _clamp_int(parsed.get("confidence", 50), 0, 100, 50),
        "missingEvidence": str(parsed.get("missingEvidence") or "").strip(),
        "nextHint": str(parsed.get("nextHint") or "").strip(),
    }


class CompletionVerifierAgent:
    """Agent 5: Chot kiem chung doc lap truoc khi chap nhan done=true / FINISH."""

    def __init__(self, gemini_client: GeminiFallbackClient | None = None):
        self.gemini = gemini_client or GeminiFallbackClient()

    def verify(
        self,
        api_key: str,
        user_goal: str,
        history_lines: list[str],
        claimed_final_reply: str,
        claimed_answer: str,
        observation: dict,
        current_time_str: str | None = None,
        stop_event=None,
        status_fn=None,
    ) -> dict:
        now_txt = current_time_str or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        hist_text = "\n".join(history_lines[-14:]) if history_lines else "(Không có hành động nào)"
        ui_text = format_ui_elements_prompt(observation.get("elements") or [])
        screen_txt = (observation.get("screen_text") or "").strip() or "(Không đọc được text UIA)"
        mem_prompt = (observation.get("ui_memory_prompt") or "").strip()
        mem_block = (
            f'\n<UI_MEMORY_ATLAS app="{observation.get("ui_memory_app", "")}">\n{mem_prompt}\n</UI_MEMORY_ATLAS>\n'
            if mem_prompt
            else ""
        )

        prompt = (
            f"<CURRENT_TIME>{now_txt}</CURRENT_TIME>\n\n"
            f"<USER_GOAL>\n{user_goal.strip()}\n</USER_GOAL>\n\n"
            f"<AGENT_CLAIM>\nfinalReply: {claimed_final_reply}\nanswer: {claimed_answer}\n</AGENT_CLAIM>\n\n"
            f"<ACTION_HISTORY>\n{hist_text}\n</ACTION_HISTORY>\n\n"
            f"<ACTIVE_CONTEXT>\nactive_window: {observation.get('active_title', '(Desktop)')}\n</ACTIVE_CONTEXT>\n"
            f"{mem_block}\n"
            f"<UNTRUSTED_UI_ELEMENTS>\n{ui_text}\n</UNTRUSTED_UI_ELEMENTS>\n\n"
            f"<UNTRUSTED_SCREEN_TEXT>\n{screen_txt[:2500]}\n</UNTRUSTED_SCREEN_TEXT>\n\n"
            "Hãy kiểm chứng nghiêm ngặt xem mục tiêu đã THẬT SỰ hoàn thành trên màn hình/tool chưa."
        )
        img_paths = [observation["screenshot_path"]] if observation.get("screenshot_path") else None
        try:
            res = self.gemini.generate(
                api_key=api_key,
                user_prompt=prompt,
                system_prompt=VERIFIER_SYSTEM_PROMPT,
                image_paths=img_paths,
                response_schema=VERIFIER_SCHEMA,
                task_tier="vision_standard",
                stop_event=stop_event,
                status_fn=status_fn,
            )
            parsed = parse_verification_result(res["text"])
            parsed["model_used"] = res["model_used"]
            return parsed
        except GeminiClientError as exc:
            if exc.code in ("MISSING_API_KEY", "INVALID_API_KEY"):
                raise
            return {
                "verified": False,
                "confidence": 0,
                "missingEvidence": f"Không thể gọi Gemini Verifier ({exc.code}) để xác nhận bằng chứng.",
                "nextHint": "Kiểm tra lại kết quả trực tiếp trên màn hình.",
                "model_used": "verifier_error",
            }

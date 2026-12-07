from datetime import datetime
import json

from agents.art_director import _strip_json_fence
from core.gemini_client import GeminiClientError, GeminiFallbackClient

TASK_PLAN_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "strategy": {
            "type": "STRING",
            "enum": ["tool_first", "ui_first", "hybrid"],
        },
        "milestones": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "verifyHint": {"type": "STRING"},
                },
                "required": ["title", "verifyHint"],
            },
        },
        "safetyNotes": {"type": "STRING"},
    },
    "required": ["summary", "strategy", "milestones", "safetyNotes"],
}

PLANNER_SYSTEM_PROMPT = """Bạn là Agent 1 — Strategic Task Planner trong hệ thống Đa Agent Tự động hóa Windows Desktop.
Nhiệm vụ của bạn là đọc mục tiêu tự do của người dùng (<USER_GOAL>) và phân rã thành kế hoạch thực thi rõ ràng gồm 2 đến 6 cột mốc (milestones) ngắn gọn, kiểm chứng được.

Quy tắc lập kế hoạch:
1. Ưu tiên Tool-First + GUI-Second:
   - Nếu công việc liên quan đến đọc/ghi file, liệt kê thư mục, chạy lệnh terminal/kiểm tra localhost -> gợi ý chiến lược "tool_first" hoặc "hybrid".
   - Nếu công việc cần thao tác trình duyệt tương tác, bấm nút trong IDE/app Windows, trả lời hộp thoại AI khác -> dùng "hybrid" hoặc "ui_first".
2. Mỗi milestone phải có verifyHint (dấu hiệu trên màn hình hoặc output chứng minh bước đó đã xong thật, ví dụ: "Thấy kết quả tìm kiếm hoặc nội dung bài viết", "Ứng dụng/game mở lên và không báo lỗi").
3. Chỉ rõ rủi ro bảo mật nếu có (mật khẩu, xóa file, thanh toán, gửi tin nhắn). Trả về đúng JSON theo schema."""


def parse_task_plan(raw_text: str, user_goal: str) -> dict:
    clean = _strip_json_fence(raw_text)
    parsed = json.loads(clean)
    if not isinstance(parsed, dict):
        raise ValueError("Kế hoạch tác vụ không phải JSON object.")

    milestones = []
    for m in (parsed.get("milestones") or [])[:6]:
        if not isinstance(m, dict):
            continue
        title = str(m.get("title") or "").strip()
        if not title:
            continue
        milestones.append(
            {
                "title": title,
                "verifyHint": str(m.get("verifyHint") or "Kiểm tra kết quả trên màn hình").strip(),
            }
        )

    if not milestones:
        milestones = [
            {
                "title": user_goal[:80].strip() or "Thực hiện yêu cầu",
                "verifyHint": "Xác nhận hoàn thành mục tiêu người dùng",
            }
        ]

    strategy = str(parsed.get("strategy") or "hybrid").lower()
    if strategy not in ("tool_first", "ui_first", "hybrid"):
        strategy = "hybrid"

    return {
        "summary": str(parsed.get("summary") or f"Kế hoạch thực thi: {user_goal[:80]}").strip(),
        "strategy": strategy,
        "milestones": milestones,
        "safetyNotes": str(parsed.get("safetyNotes") or "").strip(),
    }


class TaskPlannerAgent:
    """Agent 1: Phan ra muc tieu tu do thanh Milestone + Chien luoc Tool/GUI."""

    def __init__(self, gemini_client: GeminiFallbackClient | None = None):
        self.gemini = gemini_client or GeminiFallbackClient()

    def create_plan(
        self,
        api_key: str,
        user_goal: str,
        open_windows: list[str] | None = None,
        current_time_str: str | None = None,
    ) -> dict:
        win_hint = ", ".join(open_windows[:8]) if open_windows else "(chưa rõ)"
        now_txt = current_time_str or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        prompt = (
            f"<CURRENT_TIME>{now_txt}</CURRENT_TIME>\n\n"
            f"<USER_GOAL>\n{user_goal.strip()}\n</USER_GOAL>\n\n"
            f"<OPEN_WINDOWS_HINT>\n{win_hint}\n</OPEN_WINDOWS_HINT>\n\n"
            "Hãy lập kế hoạch milestones súc tích bằng tiếng Việt "
            "(nếu yêu cầu có hẹn giờ cụ thể như 'lúc 20:17', phải có milestone dùng WAIT_UNTIL trước khi thực hiện hành động chốt)."
        )
        try:
            res = self.gemini.generate(
                api_key=api_key,
                user_prompt=prompt,
                system_prompt=PLANNER_SYSTEM_PROMPT,
                response_schema=TASK_PLAN_SCHEMA,
                task_tier="text_fast",
            )
            plan = parse_task_plan(res["text"], user_goal)
            return {
                "plan": plan,
                "model_used": res["model_used"],
                "fallback_used": False,
            }
        except GeminiClientError as exc:
            if exc.code in ("MISSING_API_KEY", "INVALID_API_KEY"):
                raise
            return {
                "plan": {
                    "summary": f"Thực thi trực tiếp: {user_goal[:80]}",
                    "strategy": "hybrid",
                    "milestones": [
                        {
                            "title": user_goal[:80].strip() or "Thực hiện yêu cầu",
                            "verifyHint": "Xác nhận kết quả trên màn hình/tool",
                        }
                    ],
                    "safetyNotes": f"Fallback plan ({exc.code})",
                },
                "model_used": "heuristic_fallback",
                "fallback_used": True,
            }

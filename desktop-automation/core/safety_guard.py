import os
import re

POLICY_MODES = ("safe_confirm", "ide_copilot_auto", "dry_run")

DANGEROUS_TEXT_PATTERNS = (
    r"\b(xóa\s*vĩnh\s*viễn|xóa\s*tài\s*khoản|delete\s*account|format\s*disk)\b",
    r"\b(chuyển\s*tiền|thanh\s*toán|đặt\s*hàng|checkout|place\s*order|confirm\s*payment|bank\s*transfer)\b",
    r"\b(gửi\s*email|send\s*email|send\s*message|đăng\s*bài|publish\s*post|submit\s*order|đăng\s*xuất|sign\s*out|log\s*out)\b",
)

DANGEROUS_COMMAND_PATTERNS = (
    r"(^|\s)(rm\s+-rf|del\s+/[fsq]|erase\s+/[fsq]|rmdir\s+/s|rd\s+/s|format\s+[a-z]:|diskpart)\b",
    r"\b(remove-item\b.*-recurse|clear-disk|stop-computer|restart-computer|shutdown\s+/[srt]|reg\s+delete|bcdedit)\b",
    r"\b(taskkill\s+/f|net\s+user\b|sc\s+delete\b|mkfs)\b",
)

PASSWORD_INDICATORS = (
    "password",
    "mật khẩu",
    "passcode",
    "mã pin",
    "otp",
    "cvv",
    "pin code",
    "secret key",
)

SENSITIVE_WINDOW_INDICATORS = (
    "internet banking",
    "ngân hàng",
    "thanh toán",
    "checkout",
    "payment",
    "uac",
    "user account control",
    "credential",
)


def _match_any(patterns: tuple[str, ...], text: str) -> bool:
    low = (text or "").lower()
    return any(re.search(pat, low, re.IGNORECASE) for pat in patterns)


def _contains_any(keywords: tuple[str, ...], text: str) -> bool:
    low = (text or "").lower()
    return any(kw in low for kw in keywords)


class SafetyGuard:
    """Chot chan an toan Policy-Scoped Auto-Approve cho Agent da tac vu."""

    def evaluate_action(
        self,
        action: dict,
        policy_mode: str = "safe_confirm",
        active_window_title: str = "",
        target_element: dict | None = None,
    ) -> dict:
        """
        Tra ve dict:
        - decision: 'allow' | 'confirm' | 'block' | 'dry_run'
        - reason: str
        """
        mode = policy_mode if policy_mode in POLICY_MODES else "safe_confirm"
        act_name = str(action.get("action") or "").upper()
        if act_name in ("WAIT", "WAIT_UNTIL", "READ_SCREEN", "ANSWER_OR_SUMMARIZE", "FINISH", "NOOP"):
            return {"decision": "allow", "reason": "Thao tác đọc/quan sát/chờ an toàn."}

        if target_element and target_element.get("isPassword"):
            return {
                "decision": "block",
                "reason": "Chặn tuyệt đối tự động thao tác trên trường mật khẩu (IsPassword).",
            }

        target_desc = " ".join(
            [
                str(action.get("target") or ""),
                str(action.get("note") or ""),
                str(action.get("confirmationReason") or ""),
                str((target_element or {}).get("name") or ""),
                str((target_element or {}).get("automationId") or ""),
                str(active_window_title or ""),
            ]
        )

        if act_name == "INPUT_TEXT" and _contains_any(PASSWORD_INDICATORS, target_desc):
            return {
                "decision": "block",
                "reason": "Chặn tự động điền mật khẩu/OTP/PIN/thẻ thanh toán.",
            }

        if mode == "dry_run":
            return {
                "decision": "dry_run",
                "reason": "Chế độ Dry-Run: chỉ mô phỏng, không thực thi ra hệ thống.",
            }

        if act_name == "RUN_COMMAND":
            cmd = str(action.get("command") or action.get("text") or "")
            if _match_any(DANGEROUS_COMMAND_PATTERNS, cmd):
                return {
                    "decision": "confirm",
                    "reason": f"Lệnh terminal có rủi ro hệ thống: {cmd[:120]}",
                }
            if mode == "ide_copilot_auto":
                return {"decision": "allow", "reason": "Lệnh dev an toàn trong chế độ IDE Copilot."}
            return {
                "decision": "confirm",
                "reason": f"Chạy lệnh terminal cần bạn duyệt: {cmd[:120]}",
            }

        if act_name == "WRITE_FILE":
            raw_path = str(action.get("path") or action.get("target") or "").strip()
            path = raw_path.lower()
            if ":\\windows" in path or "program files" in path or "system32" in path:
                return {
                    "decision": "block",
                    "reason": "Chặn ghi file vào thư mục hệ thống Windows.",
                }
            if raw_path and not os.path.isabs(raw_path) and not raw_path.startswith("~"):
                parent_rel = os.path.dirname(raw_path)
                ide_markers = (
                    "visual studio code",
                    "vscode",
                    "cursor",
                    "antigravity",
                    "pycharm",
                    "notepad",
                )
                in_external_editor = any(
                    m in (active_window_title or "").lower() for m in ide_markers
                )
                if in_external_editor or (parent_rel and not os.path.isdir(parent_rel)) or not os.path.isfile(raw_path):
                    return {
                        "decision": "block",
                        "reason": (
                            f"Chặn WRITE_FILE dùng đường dẫn tương đối '{raw_path}' "
                            "(sẽ ghi nhầm vào thư mục chạy app thay vì thư mục dự án đang mở). "
                            "Hãy dùng đường dẫn tuyệt đối (VD: E:\\...) hoặc click vào khung code của Editor "
                            "rồi dùng INPUT_TEXT (useClipboard=true) để dán code trực tiếp."
                        ),
                    }
            if mode == "safe_confirm":
                return {
                    "decision": "confirm",
                    "reason": f"Ghi/cập nhật file: {raw_path}",
                }

        if _contains_any(SENSITIVE_WINDOW_INDICATORS, active_window_title):
            return {
                "decision": "confirm",
                "reason": f"Cửa sổ hiện tại nhạy cảm ({active_window_title[:60]}), cần bạn xác nhận.",
            }

        if _match_any(DANGEROUS_TEXT_PATTERNS, target_desc):
            return {
                "decision": "confirm",
                "reason": action.get("confirmationReason")
                or f"Hành động chạm từ khóa rủi ro/không hoàn tác ({act_name}).",
            }

        if action.get("requiresConfirmation"):
            if mode == "ide_copilot_auto" and act_name in ("TAP_OR_CLICK", "INPUT_TEXT", "PRESS_KEY_OR_SHORTCUT"):
                ide_safe_words = ("run", "accept", "apply", "allow", "continue", "retry", "build", "test", "proceed", "save", "lưu", "chạy")
                elem_text = f"{(target_element or {}).get('name', '')} {action.get('note', '')}".lower()
                if any(w in elem_text for w in ide_safe_words) and not _match_any(DANGEROUS_TEXT_PATTERNS, elem_text):
                    return {
                        "decision": "allow",
                        "reason": "Tự duyệt thao tác dev/IDE trong chế độ ide_copilot_auto.",
                    }
            return {
                "decision": "confirm",
                "reason": action.get("confirmationReason") or f"Model yêu cầu xác nhận trước khi thực hiện {act_name}.",
            }

        return {"decision": "allow", "reason": "Hợp lệ theo policy."}

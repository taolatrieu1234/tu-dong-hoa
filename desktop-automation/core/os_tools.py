import html
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

from core import win32_input

APP_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "msedge": ("msedge.exe",),
    "notepad": ("notepad.exe",),
    "paint": ("mspaint.exe",),
    "mspaint": ("mspaint.exe",),
    "calc": ("calc.exe",),
    "calculator": ("calc.exe",),
    "explorer": ("explorer.exe",),
    "cmd": ("cmd.exe",),
    "powershell": ("powershell.exe",),
    "code": ("code.cmd", "code"),
    "vscode": ("code.cmd", "code"),
    "taskmgr": ("taskmgr.exe",),
}


def open_app_or_url(target: str) -> str:
    """Mo ung dung Windows, file/thu muc hoac URL bang shell an toan."""
    clean = (target or "").strip()
    if not clean:
        raise ValueError("Thiếu tên ứng dụng hoặc URL cần mở.")

    lower = clean.lower()
    if lower.startswith("google:"):
        q = urllib.parse.quote_plus(clean[7:].strip())
        clean = f"https://www.google.com/search?q={q}"
        lower = clean.lower()

    if lower.startswith(("http://", "https://", "mailto:")):
        if win32_input.IS_WINDOWS:
            os.startfile(clean)
        else:
            raise RuntimeError("Mở URL trực tiếp chỉ hỗ trợ trên Windows.")
        time.sleep(0.8)
        return f"Đã mở URL: {clean}"

    if os.path.exists(clean):
        if win32_input.IS_WINDOWS:
            os.startfile(clean)
        time.sleep(0.6)
        return f"Đã mở đường dẫn: {clean}"

    if lower in APP_ALIASES:
        candidates = APP_ALIASES[lower]
        for exe in candidates:
            try:
                subprocess.Popen(
                    [exe],
                    shell=False,
                    creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
                )
                time.sleep(0.9)
                return f"Đã khởi chạy ứng dụng: {exe}"
            except Exception:
                continue

    # Thu tim cua so dang mo khop ten truoc khi Start-Process
    matched = win32_input.find_windows(title_contains=clean) if win32_input.IS_WINDOWS else []
    if matched:
        win32_input.focus_window(matched[0]["hwnd"])
        return f"Đã đưa cửa sổ '{matched[0]['title']}' lên trước."

    if win32_input.IS_WINDOWS:
        escaped = clean.replace("'", "''")
        ps_cmd = f"Start-Process -FilePath '{escaped}'"
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            time.sleep(0.9)
            return f"Đã khởi chạy: {clean}"
        err = (res.stderr or "").strip()
        raise RuntimeError(f"Không mở được '{clean}': {err or 'Start-Process thất bại'}")

    raise RuntimeError(f"Không thể mở '{clean}' trên hệ điều hành này.")


def switch_window_by_title(title_query: str) -> str:
    """Tim va focus cua so theo tu khoa tieu de."""
    q = (title_query or "").strip()
    if not q:
        raise ValueError("Thiếu từ khóa tên cửa sổ.")
    wins = win32_input.find_windows(title_contains=q)
    if not wins:
        raise RuntimeError(f"Không tìm thấy cửa sổ nào chứa '{q}'.")
    target = wins[0]
    win32_input.focus_window(target["hwnd"])
    return f"Đã chuyển sang cửa sổ: {target['title']}"


def list_directory(path: str, max_entries: int = 80) -> str:
    target = os.path.abspath(os.path.expanduser((path or ".").strip()))
    if not os.path.isdir(target):
        raise FileNotFoundError(f"Không tìm thấy thư mục: {target}")
    entries = sorted(os.listdir(target))[:max_entries]
    lines = []
    for name in entries:
        full = os.path.join(target, name)
        prefix = "[DIR] " if os.path.isdir(full) else "[FILE]"
        size_str = ""
        if os.path.isfile(full):
            try:
                size_str = f" ({os.path.getsize(full)} B)"
            except Exception:
                pass
        lines.append(f"{prefix} {name}{size_str}")
    return f"Thư mục {target}:\n" + ("\n".join(lines) if lines else "(rỗng)")


def read_text_file(path: str, max_chars: int = 6000) -> str:
    target = os.path.abspath(os.path.expanduser((path or "").strip()))
    if not os.path.isfile(target):
        raise FileNotFoundError(f"Không tìm thấy file: {target}")
    with open(target, "r", encoding="utf-8", errors="replace") as f:
        content = f.read(max_chars + 1)
    truncated = len(content) > max_chars
    if truncated:
        content = content[:max_chars] + "\n... [ĐÃ CẮT BỚT]"
    return content


def write_text_file(path: str, text: str, append: bool = False) -> str:
    target = os.path.abspath(os.path.expanduser((path or "").strip()))
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    mode = "a" if append else "w"
    with open(target, mode, encoding="utf-8") as f:
        f.write(text or "")
    return f"Đã {'ghi nối' if append else 'lưu'} file ({len(text or '')} ký tự): {target}"


def run_shell_command(command: str, cwd: str | None = None, timeout_s: float = 20.0) -> str:
    clean = (command or "").strip()
    if not clean:
        raise ValueError("Lệnh terminal rỗng.")
    work_dir = os.path.abspath(cwd) if cwd and os.path.isdir(cwd) else None
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", clean],
        cwd=work_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        creationflags=creation_flags,
    )
    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    combined = f"exit={res.returncode}"
    if out:
        combined += f"\nSTDOUT:\n{out[:2500]}"
    if err:
        combined += f"\nSTDERR:\n{err[:1200]}"
    return combined


def http_fetch_text(url: str, max_chars: int = 5500, timeout_s: float = 10.0) -> str:
    clean_url = (url or "").strip()
    if not clean_url.lower().startswith(("http://", "https://")):
        raise ValueError("URL phải bắt đầu bằng http:// hoặc https://")
    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) taolatrieu1234-Agent/1.0"
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(250_000).decode("utf-8", errors="replace")

    cleaned = re.sub(r"(?is)<(script|style|noscript|svg).*?>.*?</\1>", " ", raw)
    cleaned = re.sub(r"(?s)<[^>]+>", "\n", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in cleaned.splitlines()]
    lines = [ln for ln in lines if len(ln) >= 2]
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... [ĐÃ CẮT BỚT]"
    return text or "(Trang không có nội dung văn bản đọc được)"

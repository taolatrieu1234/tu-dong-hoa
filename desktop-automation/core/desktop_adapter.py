import ctypes
import math
import time

from core import os_tools, uia_helper, win32_input
from core.image_utils import (
    compute_screen_signature,
    render_grid_overlay_rgb,
    render_som_boxes_rgb,
    save_rgb_image,
    scale_rgb_to_max_dim,
)
from core.ui_memory import UIMemoryStore, format_ui_memory_prompt

BUCKET_1_TYPES = frozenset({"Edit", "ComboBox", "CheckBox", "RadioButton", "Spinner"})
BUCKET_2_TYPES = frozenset(
    {"Button", "SplitButton", "ToggleButton", "Hyperlink", "TabItem", "MenuItem"}
)


def _norm_coord(val: int, origin: int, span: int) -> int:
    if span <= 1:
        return 0
    raw = ((val - origin) / float(span - 1)) * 1000.0
    return max(0, min(1000, int(round(raw))))


def norm_to_screen(nx: int, ny: int, bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    """Quy doi toa do chuan hoa [0..1000] thanh toa do pixel thuc tren monitor."""
    left, top, width, height = bounds
    cx = max(0, min(1000, int(nx)))
    cy = max(0, min(1000, int(ny)))
    sx = left + int(round((cx / 1000.0) * max(1, width - 1)))
    sy = top + int(round((cy / 1000.0) * max(1, height - 1)))
    return sx, sy


def rank_and_index_uia_elements(
    raw_elements: list[dict],
    monitor_bounds: tuple[int, int, int, int],
    max_items: int = 110,
) -> list[dict]:
    """
    Loc, xep hang theo Priority Buckets (Inputs -> Action Buttons -> Lists/Trees)
    va danh so tuan tu [1..N] cho Indexed Grounding.
    """
    mon_l, mon_t, mon_w, mon_h = monitor_bounds
    mon_r = mon_l + mon_w
    mon_b = mon_t + mon_h

    candidates = []
    seen_keys = set()

    for el in raw_elements or []:
        left = int(el.get("left", 0))
        top = int(el.get("top", 0))
        width = int(el.get("width", 0))
        height = int(el.get("height", 0))
        cx = int(el.get("cx", left + width // 2))
        cy = int(el.get("cy", top + height // 2))

        if width < 4 or height < 4:
            continue
        if cx < mon_l or cx >= mon_r or cy < mon_t or cy >= mon_b:
            continue

        ctype = str(el.get("controlType") or "Control")
        name = str(el.get("name") or "").strip()
        aid = str(el.get("automationId") or "").strip()
        vhint = str(el.get("valueHint") or "").strip()
        has_label = bool(name or aid or vhint)

        dedup_key = (ctype, name.lower(), cx // 8, cy // 8)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        if el.get("hasFocus") or ctype in BUCKET_1_TYPES:
            bucket = 1
        elif ctype in BUCKET_2_TYPES:
            bucket = 2
        else:
            bucket = 3

        # Uu tien element co ten ro rang trong cung bucket
        score = (bucket, 0 if has_label else 1, top, left)
        item = dict(el)
        item["bucket"] = bucket
        item["nx"] = _norm_coord(cx, mon_l, mon_w)
        item["ny"] = _norm_coord(cy, mon_t, mon_h)
        candidates.append((score, item))

    candidates.sort(key=lambda pair: pair[0])
    selected = []
    for idx, (_score, item) in enumerate(candidates[:max_items], start=1):
        item["id"] = idx
        selected.append(item)
    return selected


def format_ui_elements_prompt(elements: list[dict]) -> str:
    if not elements:
        return "(Không phát hiện control UIA tương tác nào — hãy dùng tọa độ x,y 0..1000 trên ảnh chụp)"
    lines = []
    for el in elements:
        flags = []
        if el.get("hasFocus"):
            flags.append("focused")
        if el.get("isPassword"):
            flags.append("password")
        state_str = f' state="{",".join(flags)}"' if flags else ""
        label = (el.get("name") or el.get("automationId") or "").replace('"', "'")
        hint = (el.get("valueHint") or "").replace('"', "'")
        hint_str = f' hint="{hint}"' if hint else ""
        lines.append(
            f'[{el["id"]}] <{el.get("controlType", "Control")}{state_str} '
            f'xy="{el.get("nx", 0)},{el.get("ny", 0)}"{hint_str}> "{label}"'
        )
    return "\n".join(lines)


def _is_win32_password_edit(hwnd: int) -> bool:
    if not win32_input.IS_WINDOWS or not hwnd:
        return False
    try:
        # GWL_STYLE = -16, ES_PASSWORD = 0x20
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -16)
        return bool(style & 0x20)
    except Exception:
        return False


def _win32_children_fallback(target_hwnd: int) -> tuple[list[dict], str]:
    """Fallback cuc nhanh (0ms PowerShell) doc child HWND khi UIA tra ve rong."""
    try:
        children = win32_input.find_child_windows(target_hwnd)
    except Exception:
        return [], ""

    elems = []
    texts = []
    for ch in children:
        cls_low = (ch.get("class") or "").lower()
        left, top, right, bottom = ch.get("rect", (0, 0, 0, 0))
        w = right - left
        h = bottom - top
        if w < 4 or h < 4:
            continue

        ctype = None
        if "button" in cls_low:
            ctype = "Button"
        elif "edit" in cls_low or "richedit" in cls_low:
            ctype = "Edit"
        elif "combobox" in cls_low:
            ctype = "ComboBox"
        elif "listbox" in cls_low:
            ctype = "ListItem"
        elif "static" in cls_low:
            t = (ch.get("title") or "").strip()
            if len(t) >= 2:
                texts.append(t)
            continue
        else:
            continue

        is_pwd = (ctype == "Edit") and _is_win32_password_edit(ch.get("hwnd", 0))
        title = "[REDACTED_PASSWORD]" if is_pwd else (ch.get("title") or "").strip()
        if title and ctype in ("Edit", "ComboBox") and not is_pwd:
            texts.append(title)
        elems.append(
            {
                "name": title[:90],
                "automationId": str(ch.get("class") or ""),
                "controlType": ctype,
                "isPassword": is_pwd,
                "hasFocus": False,
                "valueHint": "[REDACTED_PASSWORD]" if is_pwd else (title[:80] if ctype == "Edit" else ""),
                "left": left,
                "top": top,
                "width": w,
                "height": h,
                "cx": left + w // 2,
                "cy": top + h // 2,
            }
        )
    return elems, "\n".join(texts[:60])


class DesktopObserver:
    """Quan sat man hinh, cua so dang mo, UIA tree, UI Memory Atlas va tao anh SoM+Grid cho Agent."""

    def __init__(self, ui_memory: UIMemoryStore | None = None):
        self.ui_memory = ui_memory or UIMemoryStore()

    def observe(
        self,
        exclude_hwnd: int | set[int] | list[int] | tuple[int, ...] | None = None,
        screenshot_path: str | None = None,
        max_uia_items: int = 110,
        defer_screenshot: bool = False,
    ) -> dict:
        if isinstance(exclude_hwnd, int):
            excluded = {exclude_hwnd}
        else:
            excluded = set(exclude_hwnd or ())

        open_windows = []
        if win32_input.IS_WINDOWS:
            for w in win32_input.find_windows():
                if not w.get("title"):
                    continue
                if w["hwnd"] in excluded:
                    continue
                open_windows.append(w)

        fg_hwnd = win32_input.get_foreground_window() if win32_input.IS_WINDOWS else 0
        target_hwnd = fg_hwnd
        if target_hwnd in excluded and open_windows:
            target_hwnd = open_windows[0]["hwnd"]

        active_title = win32_input.get_window_text(target_hwnd) if target_hwnd else "(Desktop)"
        mon_bounds = (
            win32_input.get_active_monitor_bounds(target_hwnd)
            if win32_input.IS_WINDOWS
            else (0, 0, 1920, 1080)
        )

        uia_data = (
            uia_helper.observe_window_uia_tree(target_hwnd, max_items=max_uia_items)
            if target_hwnd and win32_input.IS_WINDOWS
            else {"elements": [], "screen_text": "", "truncated": False, "elapsed_ms": 0}
        )
        raw_elems = uia_data.get("elements") or []
        screen_txt = uia_data.get("screen_text") or ""
        if not raw_elems and target_hwnd and win32_input.IS_WINDOWS:
            raw_elems, fb_text = _win32_children_fallback(target_hwnd)
            if not screen_txt:
                screen_txt = fb_text

        elements = rank_and_index_uia_elements(
            raw_elems,
            monitor_bounds=mon_bounds,
            max_items=max_uia_items,
        )

        rgb = (
            win32_input.capture_rect_rgb(*mon_bounds)
            if win32_input.IS_WINDOWS
            else b""
        )
        signature = (
            compute_screen_signature(rgb, mon_bounds[2], mon_bounds[3]) if rgb else []
        )

        win_rect = (
            win32_input.get_window_rect(target_hwnd)
            if (target_hwnd and win32_input.IS_WINDOWS)
            else (
                mon_bounds[0],
                mon_bounds[1],
                mon_bounds[0] + mon_bounds[2],
                mon_bounds[1] + mon_bounds[3],
            )
        )
        mem_match = (
            self.ui_memory.match_window(active_title, win_rect, rgb, mon_bounds)
            if self.ui_memory
            else None
        )
        mem_elements = mem_match["elements"] if mem_match else []
        mem_app = mem_match["appName"] if mem_match else ""
        mem_prompt = (
            format_ui_memory_prompt(mem_app, mem_elements) if mem_elements else ""
        )

        saved_path = None
        obs = {
            "active_hwnd": target_hwnd,
            "active_title": active_title,
            "open_windows": open_windows[:15],
            "monitor_bounds": mon_bounds,
            "elements": elements,
            "elements_by_id": {el["id"]: el for el in elements},
            "memory_elements": mem_elements,
            "memory_by_id": {m["id"]: m for m in mem_elements},
            "ui_memory_app": mem_app,
            "ui_memory_prompt": mem_prompt,
            "screen_text": screen_txt,
            "uia_elapsed_ms": uia_data.get("elapsed_ms", 0),
            "signature": signature,
            "screenshot_path": saved_path,
            "_raw_rgb": rgb if (defer_screenshot and rgb) else None,
        }
        if rgb and screenshot_path and not defer_screenshot:
            obs["_raw_rgb"] = rgb
            self.render_screenshot_for_observation(obs, screenshot_path)
            obs["_raw_rgb"] = None
        return obs

    def render_screenshot_for_observation(
        self, obs: dict, dst_path: str, quality: int = 78
    ) -> str | None:
        rgb = obs.pop("_raw_rgb", None)
        if not rgb or not dst_path:
            return obs.get("screenshot_path")
        mon_bounds = obs["monitor_bounds"]
        elements = obs.get("elements") or []
        mem_elements = obs.get("memory_elements") or []

        scaled_rgb, sw, sh = scale_rgb_to_max_dim(
            rgb, mon_bounds[2], mon_bounds[3], max_dim=1360
        )
        sx_ratio = sw / float(max(1, mon_bounds[2]))
        sy_ratio = sh / float(max(1, mon_bounds[3]))
        som_boxes = []
        for el in elements:
            if len(som_boxes) >= 42:
                break
            if not (el.get("name") or el.get("valueHint")):
                continue
            som_boxes.append(
                {
                    "id": el["id"],
                    "left": int((el["left"] - mon_bounds[0]) * sx_ratio),
                    "top": int((el["top"] - mon_bounds[1]) * sy_ratio),
                    "width": max(4, int(el["width"] * sx_ratio)),
                    "height": max(4, int(el["height"] * sy_ratio)),
                }
            )
        for mel in mem_elements:
            if mel.get("role") == "area":
                continue
            som_boxes.append(
                {
                    "id": mel["id"],
                    "left": max(0, int((mel["left"] - mon_bounds[0]) * sx_ratio)),
                    "top": max(0, int((mel["top"] - mon_bounds[1]) * sy_ratio)),
                    "width": max(8, int(mel["width"] * sx_ratio)),
                    "height": max(8, int(mel["height"] * sx_ratio)),
                }
            )
        annotated = render_grid_overlay_rgb(scaled_rgb, sw, sh, step_norm=100)
        if som_boxes:
            annotated = render_som_boxes_rgb(annotated, sw, sh, som_boxes)
        actual_path = save_rgb_image(annotated, sw, sh, dst_path, quality=quality)
        obs["screenshot_path"] = actual_path
        return actual_path


class DesktopActionExecutor:
    """Thuc thi tung hanh dong da chuan hoa tren Windows / OS Tools."""

    def execute_action(self, action: dict, observation: dict) -> dict:
        act = str(action.get("action") or "").upper()
        bounds = observation.get("monitor_bounds") or (0, 0, 1920, 1080)
        by_id = observation.get("elements_by_id") or {}
        mem_by_id = observation.get("memory_by_id") or {}

        if act == "OPEN_APP_OR_URL":
            target = action.get("target") or action.get("text") or ""
            detail = os_tools.open_app_or_url(target)
            return {"ok": True, "detail": detail, "early_break": True}

        if act == "SWITCH_WINDOW":
            target = action.get("target") or action.get("text") or ""
            detail = os_tools.switch_window_by_title(target)
            return {"ok": True, "detail": detail, "early_break": True}

        if act == "TAP_OR_CLICK":
            sx, sy, label = self._resolve_point(action, by_id, bounds, mem_by_id)
            click_type = str(action.get("clickType") or "single").lower()
            if click_type == "double":
                win32_input.double_click_at(sx, sy)
            elif click_type == "right":
                win32_input.right_click_at(sx, sy)
            elif click_type == "long_press":
                win32_input.mouse_down(sx, sy)
                time.sleep(0.6)
                win32_input.mouse_up(sx, sy)
            else:
                win32_input.click_at(sx, sy)
            time.sleep(0.25)
            return {
                "ok": True,
                "detail": f"Click ({click_type}) tại {label} ({sx},{sy})",
                "early_break": True,
            }

        if act == "INPUT_TEXT":
            text = str(action.get("text") or "")
            clicked = ""
            if (
                action.get("memoryId") is not None
                or action.get("targetId") is not None
                or (action.get("x") is not None and action.get("y") is not None)
            ):
                sx, sy, label = self._resolve_point(action, by_id, bounds, mem_by_id)
                win32_input.click_at(sx, sy)
                time.sleep(0.15)
                clicked = f"vào {label} "
            if action.get("clearFirst"):
                win32_input.send_key_combo(["Ctrl", "A"])
                time.sleep(0.05)
                win32_input.send_key_combo(["Back"])
                time.sleep(0.05)

            use_clip = bool(action.get("useClipboard")) or (
                "\n" in text or len(text) > 20 or any(ord(c) > 127 for c in text)
            )
            if text:
                if use_clip:
                    win32_input.paste_text_via_clipboard(text)
                else:
                    win32_input.send_text_unicode(text)
                time.sleep(0.12)
            submitted = bool(action.get("submit"))
            if submitted:
                win32_input.send_key_combo(["Enter"])
                time.sleep(0.35)
            preview = text[:45] + ("..." if len(text) > 45 else "")
            return {
                "ok": True,
                "detail": f"Nhập {clicked}'{preview}'{' + Enter' if submitted else ''}",
                "early_break": submitted,
            }

        if act == "PRESS_KEY_OR_SHORTCUT":
            keys = action.get("keys") or []
            if isinstance(keys, str):
                keys = [keys]
            win32_input.send_key_combo(keys)
            time.sleep(0.28)
            return {
                "ok": True,
                "detail": f"Phím tắt {'+'.join(str(k) for k in keys)}",
                "early_break": True,
            }

        if act == "SCROLL_OR_SWIPE":
            direction = str(action.get("direction") or "down").lower()
            distance = str(action.get("distance") or "page").lower()
            mag = {"short": 3, "page": 7, "end": 16}.get(distance, 6)
            delta = mag if direction in ("up", "top") else -mag
            sx = sy = None
            if action.get("x") is not None and action.get("y") is not None:
                sx, sy = norm_to_screen(action["x"], action["y"], bounds)
            win32_input.scroll_wheel(delta, x=sx, y=sy)
            time.sleep(0.25)
            return {
                "ok": True,
                "detail": f"Cuộn {direction} ({distance})",
                "early_break": False,
            }

        if act == "WAIT":
            wait_ms = max(250, min(15000, int(action.get("waitMs") or 1200)))
            time.sleep(wait_ms / 1000.0)
            return {"ok": True, "detail": f"Đợi {wait_ms}ms", "early_break": True}

        if act == "READ_SCREEN":
            hwnd = observation.get("active_hwnd") or 0
            tree = (
                uia_helper.observe_window_uia_tree(hwnd, max_items=60, max_text_chars=5500, budget_ms=2600)
                if hwnd and win32_input.IS_WINDOWS
                else {"screen_text": ""}
            )
            txt = (tree.get("screen_text") or "").strip()
            if not txt and action.get("note") == "clipboard":
                txt = win32_input.get_clipboard_text().strip()
            return {
                "ok": True,
                "detail": f"Đọc được {len(txt)} ký tự trên màn hình",
                "extracted_text": txt[:5000],
                "early_break": False,
            }

        if act == "LIST_DIR":
            out = os_tools.list_directory(action.get("path") or action.get("target") or ".")
            return {"ok": True, "detail": f"Liệt kê thư mục", "extracted_text": out, "early_break": False}

        if act == "READ_FILE":
            out = os_tools.read_text_file(action.get("path") or action.get("target") or "")
            return {"ok": True, "detail": f"Đọc file ({len(out)} ký tự)", "extracted_text": out, "early_break": False}

        if act == "WRITE_FILE":
            detail = os_tools.write_text_file(
                action.get("path") or action.get("target") or "",
                action.get("text") or "",
                append=bool(action.get("append")),
            )
            return {"ok": True, "detail": detail, "early_break": False}

        if act == "RUN_COMMAND":
            cmd = action.get("command") or action.get("text") or ""
            out = os_tools.run_shell_command(cmd, cwd=action.get("path") or None)
            return {"ok": True, "detail": f"Chạy lệnh: {cmd[:60]}", "extracted_text": out, "early_break": True}

        if act == "HTTP_FETCH_TEXT":
            url = action.get("target") or action.get("path") or ""
            out = os_tools.http_fetch_text(url)
            return {"ok": True, "detail": f"Tải nội dung URL ({len(out)} ký tự)", "extracted_text": out, "early_break": False}

        if act in ("ANSWER_OR_SUMMARIZE", "FINISH", "NOOP"):
            return {"ok": True, "detail": act, "early_break": True}

        raise ValueError(f"Hành động không được hỗ trợ: {act}")

    def _resolve_point(
        self,
        action: dict,
        by_id: dict[int, dict],
        bounds: tuple[int, int, int, int],
        memory_by_id: dict[str, dict] | None = None,
    ) -> tuple[int, int, str]:
        mid = str(action.get("memoryId") or "").strip().upper()
        if mid and memory_by_id:
            if not mid.startswith("M") and mid.isdigit():
                mid = f"M{mid}"
            mel = memory_by_id.get(mid)
            if mel:
                label = f'[{mel["id"]}] "{mel.get("label")}"'
                return int(mel["cx"]), int(mel["cy"]), label

        tid = action.get("targetId")
        if tid is not None:
            el = by_id.get(int(tid))
            if el:
                label = f'#{tid} "{el.get("name") or el.get("controlType")}"'
                return int(el["cx"]), int(el["cy"]), label
            # Fallback neu model cung cap x,y kem targetId lech
            if action.get("x") is None or action.get("y") is None:
                raise ValueError(f"Không tìm thấy phần tử UIA targetId={tid} trên màn hình hiện tại.")

        if action.get("x") is not None and action.get("y") is not None:
            sx, sy = norm_to_screen(action["x"], action["y"], bounds)
            return sx, sy, f"tọa độ ({action['x']},{action['y']})"

        raise ValueError("Thiếu cả memoryId, targetId hợp lệ lẫn tọa độ (x, y).")

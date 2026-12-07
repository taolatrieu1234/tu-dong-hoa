from datetime import datetime, timedelta
import os
import re
import tempfile
import threading
import time

from agents.completion_verifier import CompletionVerifierAgent
from agents.react_agent import GeneralReActAgent
from agents.task_planner import TaskPlannerAgent
from core import win32_input
from core.desktop_adapter import DesktopActionExecutor, DesktopObserver
from core.gemini_client import GeminiFallbackClient
from core.image_utils import compute_screen_signature, compute_signature_diff_pct
from core.safety_guard import SafetyGuard

_MUTATING_ACTIONS = frozenset(
    {
        "OPEN_APP_OR_URL",
        "SWITCH_WINDOW",
        "TAP_OR_CLICK",
        "INPUT_TEXT",
        "PRESS_KEY_OR_SHORTCUT",
        "SCROLL_OR_SWIPE",
        "WRITE_FILE",
        "RUN_COMMAND",
    }
)


def parse_target_time(
    target_time_str: str,
    now: datetime | None = None,
    max_wait_s: int = 14400,
) -> dict:
    """
    Phan tich moc gio muc tieu ('20:17', '20:17:30', '20h17', '2026-12-01 20:17').
    Tra ve dict: {'status': 'ready'|'wait'|'passed'|'too_far'|'invalid', 'target_dt': datetime|None, 'wait_seconds': float, 'message': str}
    """
    raw = (target_time_str or "").strip()
    now_dt = now or datetime.now()
    if not raw:
        return {"status": "invalid", "target_dt": None, "wait_seconds": 0.0, "message": "Thiếu targetTime."}

    date_match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    time_match = re.search(
        r"(\d{1,2})\s*[:hHg]\s*(\d{1,2})(?:\s*[:mMp]\s*(\d{1,2}))?", raw
    )
    if not time_match:
        return {
            "status": "invalid",
            "target_dt": None,
            "wait_seconds": 0.0,
            "message": f"Không hiểu định dạng giờ '{raw}' (hãy dùng HH:MM, VD '20:17').",
        }

    hh = int(time_match.group(1))
    mm = int(time_match.group(2))
    ss = int(time_match.group(3) or 0)
    if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
        return {
            "status": "invalid",
            "target_dt": None,
            "wait_seconds": 0.0,
            "message": f"Giờ không hợp lệ: {hh:02d}:{mm:02d}:{ss:02d}.",
        }

    if date_match:
        target_dt = datetime(
            int(date_match.group(1)),
            int(date_match.group(2)),
            int(date_match.group(3)),
            hh,
            mm,
            ss,
        )
    else:
        target_dt = now_dt.replace(hour=hh, minute=mm, second=ss, microsecond=0)

    delta_s = (target_dt - now_dt).total_seconds()
    if not date_match and delta_s < -43200:
        # Vi du 23:55 hen 00:05 -> sang ngay hom sau
        target_dt = target_dt + timedelta(days=1)
        delta_s = (target_dt - now_dt).total_seconds()

    if -90 <= delta_s <= 0:
        return {
            "status": "ready",
            "target_dt": target_dt,
            "wait_seconds": 0.0,
            "message": f"Đã tới giờ mục tiêu {target_dt.strftime('%H:%M:%S')}.",
        }

    if delta_s < -90:
        return {
            "status": "passed",
            "target_dt": target_dt,
            "wait_seconds": 0.0,
            "message": (
                f"Giờ mục tiêu {target_dt.strftime('%H:%M:%S')} đã trôi qua "
                f"(hiện tại {now_dt.strftime('%H:%M:%S')})."
            ),
        }

    if delta_s > max_wait_s:
        return {
            "status": "too_far",
            "target_dt": target_dt,
            "wait_seconds": delta_s,
            "message": f"Thời gian chờ ({int(delta_s)}s) vượt quá giới hạn tối đa {max_wait_s}s.",
        }

    return {
        "status": "wait",
        "target_dt": target_dt,
        "wait_seconds": delta_s,
        "message": f"Cần đợi {int(round(delta_s))}s tới {target_dt.strftime('%H:%M:%S')}.",
    }


class GeneralTaskOrchestrator:
    """
    Dieu phoi he thong Da Agent Đa năng:
    Agent 1 (Task Planner) -> Agent 2 (Desktop Observer / UI Delta)
    -> Agent 3 (ReAct Decision) -> Agent 4 (Safety Guard + Action Executor)
    -> Agent 5 (Completion Verifier).
    """

    def __init__(
        self,
        gemini_client: GeminiFallbackClient | None = None,
        observer: DesktopObserver | None = None,
        executor: DesktopActionExecutor | None = None,
        safety_guard: SafetyGuard | None = None,
        verifier: CompletionVerifierAgent | None = None,
        now_fn=None,
    ):
        self.gemini = gemini_client or GeminiFallbackClient()
        self.planner = TaskPlannerAgent(self.gemini)
        self.react_agent = GeneralReActAgent(self.gemini)
        self.observer = observer or DesktopObserver()
        self.executor = executor or DesktopActionExecutor()
        self.safety = safety_guard or SafetyGuard()
        self.verifier = verifier or CompletionVerifierAgent(self.gemini)
        self._now_fn = now_fn or datetime.now

    def _is_stopped(self, stop_event: threading.Event | None) -> bool:
        if stop_event and stop_event.is_set():
            return True
        if win32_input.IS_WINDOWS and win32_input.is_key_pressed(win32_input.VK_ESCAPE):
            if stop_event:
                stop_event.set()
            return True
        return False

    def _watch_screen_until_change(
        self,
        timeout_s: float,
        stop_event: threading.Event | None,
        emit,
    ) -> str:
        """Zero-Token Idle Monitor: theo doi pixel delta cuc bo khong goi API."""
        if not win32_input.IS_WINDOWS:
            time.sleep(min(0.5, timeout_s))
            return "Đã đợi (môi trường non-Windows)."

        bounds = win32_input.get_active_monitor_bounds()
        base_rgb = win32_input.capture_rect_rgb(*bounds)
        base_sig = compute_screen_signature(base_rgb, bounds[2], bounds[3])
        deadline = time.monotonic() + max(0.8, min(18.0, timeout_s))
        emit(f"Zero-Token Watch: đang theo dõi thay đổi màn hình tối đa {timeout_s:.1f}s (0 token)...")

        while time.monotonic() < deadline:
            if self._is_stopped(stop_event):
                return "Đã dừng trong lúc theo dõi màn hình."
            time.sleep(0.6)
            cur_rgb = win32_input.capture_rect_rgb(*bounds)
            cur_sig = compute_screen_signature(cur_rgb, bounds[2], bounds[3])
            diff_pct = compute_signature_diff_pct(base_sig, cur_sig)
            if diff_pct >= 1.2:
                emit(f"Zero-Token Watch: phát hiện màn hình thay đổi ({diff_pct:.1f}%), tiếp tục ReAct.")
                return f"Màn hình thay đổi (+{diff_pct:.1f}%) sau khi đợi."
        return f"Hết {timeout_s:.1f}s chờ (màn hình chưa đổi nhiều)."

    def _wait_until_target_time(
        self,
        target_time_str: str,
        stop_event: threading.Event | None,
        emit,
        emit_status,
        step: int,
        milestone: str,
    ) -> tuple[bool, str]:
        """Ngủ 0-token theo dong ho he thong cho toi dung moc targetTime."""
        parsed = parse_target_time(target_time_str, now=self._now_fn())
        status = parsed["status"]
        if status in ("invalid", "too_far"):
            emit(f"[WAIT_UNTIL] {parsed['message']}")
            return False, parsed["message"]
        if status == "passed":
            emit(f"[WAIT_UNTIL] {parsed['message']}")
            return True, f"[TIME_PASSED] {parsed['message']}"
        if status == "ready":
            emit(f"[WAIT_UNTIL] {parsed['message']}")
            return True, parsed["message"]

        target_dt = parsed["target_dt"]
        target_label = target_dt.strftime("%H:%M:%S")
        emit(f"[WAIT_UNTIL] Ngủ 0-token chờ tới {target_label} (còn {int(parsed['wait_seconds'])}s)...")
        last_hud_sec = -1

        while True:
            if self._is_stopped(stop_event):
                return False, "Đã dừng trong lúc chờ hẹn giờ."
            now_dt = self._now_fn()
            rem = (target_dt - now_dt).total_seconds()
            if rem <= 0:
                emit(f"[WAIT_UNTIL] Đúng giờ {now_dt.strftime('%H:%M:%S')} — đánh thức Agent thực hiện!")
                return True, f"Đã chờ đúng đến {now_dt.strftime('%H:%M:%S')} (mục tiêu {target_label})."

            rem_int = int(rem)
            if rem_int != last_hud_sec:
                last_hud_sec = rem_int
                mins, secs = divmod(max(0, rem_int), 60)
                emit_status(
                    "WATCH",
                    step=step,
                    milestone=milestone,
                    detail=f"Chờ đúng {target_label} (còn {mins:02d}:{secs:02d} • 0 token)",
                )
            time.sleep(min(0.5, max(0.05, rem)))

    def _decide_vision_mode(
        self,
        obs: dict,
        lazy_vision: bool,
        prev_had_issue: bool,
        requested_vision: bool,
    ) -> tuple[bool, str]:
        if not lazy_vision:
            return True, "Vision JPEG (đầy đủ)"
        if requested_vision:
            return True, "Vision JPEG (yêu cầu READ_SCREEN)"
        if prev_had_issue:
            return True, "Vision JPEG (sửa lỗi / kẹt)"

        has_atlas = bool(obs.get("ui_memory_app")) and len(obs.get("memory_elements") or []) > 0
        has_uia = len(obs.get("elements") or []) >= 3
        if has_atlas or has_uia:
            src = "UI Atlas" if has_atlas else "UIA"
            return False, f"Text-Only ({src} -> ưu tiên Groq)"
        return True, "Vision JPEG (UIA=0 / chưa học Atlas)"

    def _action_fingerprint(self, action: dict) -> tuple:
        return (
            str(action.get("action") or ""),
            action.get("memoryId"),
            action.get("targetId"),
            str(action.get("target") or ""),
            str(action.get("path") or ""),
            str(action.get("command") or ""),
            action.get("x"),
            action.get("y"),
            str(action.get("text") or "")[:40],
        )

    def run(
        self,
        api_key: str,
        user_goal: str,
        policy_mode: str = "safe_confirm",
        max_steps: int = 15,
        exclude_hwnd=None,
        enable_verification: bool = True,
        lazy_vision: bool = True,
        stop_event: threading.Event | None = None,
        log_fn=None,
        on_milestones=None,
        on_answer=None,
        on_status=None,
        confirm_fn=None,
    ) -> dict:
        def emit(msg: str):
            if log_fn:
                log_fn(msg)

        def emit_status(
            phase: str,
            step: int = 0,
            model: str = "",
            milestone: str = "",
            detail: str = "",
        ):
            if on_status:
                on_status(
                    {
                        "phase": phase,
                        "step": step,
                        "max_steps": max_steps,
                        "model": model,
                        "milestone": milestone,
                        "detail": detail,
                    }
                )

        clean_goal = (user_goal or "").strip()
        if not clean_goal:
            raise ValueError("Chưa nhập yêu cầu công việc cho AI.")
        if not (api_key or "").strip() and not (self.gemini.groq_api_key or "").strip():
            raise ValueError("Chưa nhập Gemini API Key hoặc Groq API Key.")

        max_steps = max(1, min(35, int(max_steps)))
        open_win_titles = (
            [w.get("title", "") for w in win32_input.find_windows() if w.get("title")]
            if win32_input.IS_WINDOWS
            else []
        )

        emit("Agent 1 (Task Planner): Đang phân rã mục tiêu thành các cột mốc...")
        emit_status("PLAN", step=0, detail="Đang phân rã mục tiêu thành các cột mốc...")
        now_start_str = self._now_fn().strftime("%Y-%m-%d %H:%M:%S")
        plan_res = self.planner.create_plan(
            api_key=api_key,
            user_goal=clean_goal,
            open_windows=open_win_titles,
            current_time_str=now_start_str,
        )
        plan = plan_res["plan"]
        milestones = plan["milestones"]
        completed_ms: set[int] = set()
        current_ms = 0
        if on_milestones:
            on_milestones(milestones, current_ms, completed_ms)

        emit(
            f"Kế hoạch ({plan_res['model_used']}, chiến lược={plan['strategy']}): "
            f"{plan['summary']} ({len(milestones)} cột mốc)."
        )
        if plan.get("safetyNotes"):
            emit(f"Lưu ý an toàn: {plan['safetyNotes']}")

        history_lines: list[str] = []
        last_answers: list[str] = []
        last_fp = None
        repeat_no_change = 0
        last_write_path: str | None = None
        repeat_write_count = 0
        has_mutating_action = False
        verify_rejections = 0
        verifier_hint = ""
        prev_had_issue = False
        requested_vision = False
        watch_next_s: float | None = None
        final_reply = ""
        used_models = [plan_res["model_used"]]

        with tempfile.TemporaryDirectory() as tmp_dir:
            for step in range(1, max_steps + 1):
                cur_ms_title = f"[{current_ms + 1}/{len(milestones)}] {milestones[current_ms]['title']}" if milestones else ""
                if self._is_stopped(stop_event):
                    emit("Đã dừng tác vụ theo tín hiệu Esc / Dừng khẩn cấp.")
                    emit_status("STOPPED", step=step - 1, milestone=cur_ms_title, detail="Đã dừng khẩn cấp.")
                    return {
                        "ok": False,
                        "cancelled": True,
                        "steps_executed": step - 1,
                        "answer": "\n\n".join(last_answers),
                        "finalReply": "Người dùng đã dừng giữa chừng.",
                        "milestones": milestones,
                        "used_models": used_models,
                    }

                if watch_next_s is not None:
                    emit_status("WATCH", step=step - 1, milestone=cur_ms_title, detail=f"Theo dõi màn hình (0 token, tối đa {watch_next_s:.0f}s)...")
                    watch_msg = self._watch_screen_until_change(watch_next_s, stop_event, emit)
                    history_lines.append(f"{step - 0.5:.1f}. [WATCH] {watch_msg}")
                    watch_next_s = None
                    if self._is_stopped(stop_event):
                        emit_status("STOPPED", step=step - 1, milestone=cur_ms_title, detail="Đã dừng khẩn cấp.")
                        return {
                            "ok": False,
                            "cancelled": True,
                            "steps_executed": step - 1,
                            "answer": "\n\n".join(last_answers),
                            "finalReply": "Người dùng đã dừng giữa chừng.",
                            "milestones": milestones,
                            "used_models": used_models,
                        }

                emit_status("OBSERVE", step=step, milestone=cur_ms_title, detail="Đang đọc UIA & bộ nhớ giao diện...")
                ss_path = os.path.join(tmp_dir, f"obs_{step}.jpg")
                obs = self.observer.observe(
                    exclude_hwnd=exclude_hwnd,
                    screenshot_path=ss_path,
                    defer_screenshot=True,
                )
                emit(
                    f"--- Bước {step}/{max_steps} | Cửa sổ: '{obs['active_title']}' | "
                    f"UIA={len(obs['elements'])} ({obs.get('uia_elapsed_ms', 0)}ms) ---"
                )
                if obs.get("ui_memory_app"):
                    emit(
                        f"UI Memory: khớp {len(obs.get('memory_elements') or [])} phần tử mẫu "
                        f"cho '{obs['ui_memory_app']}'."
                    )

                anti_loop_warn = ""
                if verifier_hint:
                    anti_loop_warn = verifier_hint
                    verifier_hint = ""
                    prev_had_issue = True
                elif repeat_write_count >= 1 and last_write_path:
                    anti_loop_warn = (
                        f"BẠN ĐÃ GHI FILE '{last_write_path}' THÀNH CÔNG Ở BƯỚC TRƯỚC! "
                        "TUYỆT ĐỐI KHÔNG gọi WRITE_FILE ghi lại cùng file đó nữa. Hãy chạy thử (RUN_COMMAND) hoặc chuyển sang bước kế tiếp!"
                    )
                elif repeat_no_change >= 2:
                    anti_loop_warn = (
                        "Thao tác trước lặp lại mà màn hình không đổi! "
                        "BẮT BUỘC đổi cách làm: SWITCH_WINDOW, cuộn trang, dùng phím tắt hoặc tool khác."
                    )
                    prev_had_issue = True

                use_vision, vision_reason = self._decide_vision_mode(
                    obs=obs,
                    lazy_vision=lazy_vision,
                    prev_had_issue=prev_had_issue,
                    requested_vision=requested_vision,
                )
                if use_vision and hasattr(self.observer, "render_screenshot_for_observation"):
                    self.observer.render_screenshot_for_observation(obs, ss_path, quality=78)
                else:
                    obs.pop("_raw_rgb", None)

                react_tier = (
                    ("vision_hard" if (prev_had_issue or requested_vision) else "vision_standard")
                    if use_vision
                    else "text_fast"
                )
                prev_had_issue = False
                requested_vision = False
                emit(f"Chế độ bước {step}: {vision_reason}")

                step_now_str = self._now_fn().strftime("%Y-%m-%d %H:%M:%S")
                emit_status("THINK", step=step, milestone=cur_ms_title, detail=f"{vision_reason} — hỏi AI...")
                res = self.react_agent.decide_next(
                    api_key=api_key,
                    user_goal=clean_goal,
                    policy_mode=policy_mode,
                    step=step,
                    max_steps=max_steps,
                    milestones=milestones,
                    completed_milestones=completed_ms,
                    history_lines=history_lines,
                    observation=obs,
                    anti_loop_warning=anti_loop_warn,
                    current_time_str=step_now_str,
                    use_vision=use_vision,
                    task_tier=react_tier,
                    stop_event=stop_event,
                    status_fn=lambda msg: emit_status("THINK", step=step, milestone=cur_ms_title, detail=msg),
                )
                decision = res["decision"]
                used_models.append(res["model_used"])

                current_ms = min(len(milestones) - 1, max(0, decision.get("currentMilestoneIndex", current_ms)))
                for idx in decision.get("completedMilestoneIndices") or []:
                    if 0 <= idx < len(milestones):
                        completed_ms.add(idx)
                if on_milestones:
                    on_milestones(milestones, current_ms, completed_ms)

                cur_ms_title = f"[{current_ms + 1}/{len(milestones)}] {milestones[current_ms]['title']}" if milestones else ""
                if decision["thought"]:
                    emit(f"ReAct ({res['model_used']}): {decision['thought']}")

                if decision.get("answer"):
                    last_answers.append(decision["answer"])
                    if on_answer:
                        on_answer("\n\n".join(last_answers))

                if decision.get("finalReply"):
                    final_reply = decision["finalReply"]

                batch_stopped = False
                dry_run_triggered = False
                pending_finish = False
                explicit_noop = False
                for act in decision["actions"]:
                    if self._is_stopped(stop_event):
                        batch_stopped = True
                        break

                    act_name = act["action"]
                    act_preview = str(act.get("target") or act.get("targetTime") or act.get("command") or act.get("path") or act.get("note") or "")[:36]
                    emit_status(
                        "ACT",
                        step=step,
                        model=res["model_used"],
                        milestone=cur_ms_title,
                        detail=f"Thực thi {act_name}" + (f": {act_preview}" if act_preview else ""),
                    )

                    if act_name == "NOOP":
                        explicit_noop = True
                        history_lines.append(f"{step}. [NOOP] {decision['finalReply'] or act.get('note', '')}")
                        emit_status("STOPPED", step=step, model=res["model_used"], milestone=cur_ms_title, detail="Agent dừng (NOOP).")
                        return {
                            "ok": False,
                            "steps_executed": step,
                            "answer": "\n\n".join(last_answers),
                            "finalReply": final_reply or decision.get("answer") or act.get("note", ""),
                            "milestones": milestones,
                            "used_models": used_models,
                        }

                    if act_name == "FINISH":
                        history_lines.append(f"{step}. [CLAIM_FINISH] {decision['finalReply'] or act.get('note', '')}")
                        pending_finish = True
                        break

                    if act_name == "ANSWER_OR_SUMMARIZE":
                        ans_txt = act.get("text") or decision.get("answer") or final_reply
                        if ans_txt and ans_txt not in last_answers:
                            last_answers.append(ans_txt)
                            if on_answer:
                                on_answer("\n\n".join(last_answers))
                        history_lines.append(f"{step}. [ANSWER] Đã hiển thị nội dung trả lời cho người dùng.")
                        continue

                    if act_name == "WAIT_UNTIL":
                        target_t = act.get("targetTime") or act.get("target") or act.get("text") or ""
                        ok_w, w_msg = self._wait_until_target_time(
                            target_t, stop_event, emit, emit_status, step, cur_ms_title
                        )
                        if self._is_stopped(stop_event):
                            batch_stopped = True
                            break
                        history_lines.append(f"{step}. [WAIT_UNTIL] {w_msg}")
                        if not ok_w:
                            verifier_hint = w_msg
                        break

                    if act_name == "WAIT" and act.get("waitForChange"):
                        watch_next_s = max(1.0, min(18.0, (act.get("waitMs") or 6000) / 1000.0))
                        history_lines.append(f"{step}. [WAIT] Hẹn Zero-Token Watch {watch_next_s:.1f}s.")
                        break

                    tid = act.get("targetId")
                    target_el = obs["elements_by_id"].get(int(tid)) if tid is not None else None
                    if not target_el and act.get("memoryId"):
                        mid = str(act.get("memoryId")).strip().upper()
                        mel = (obs.get("memory_by_id") or {}).get(mid)
                        if mel:
                            target_el = {"name": mel.get("label", ""), "automationId": mel.get("key", "")}
                    guard = self.safety.evaluate_action(
                        action=act,
                        policy_mode=policy_mode,
                        active_window_title=obs["active_title"],
                        target_element=target_el,
                    )

                    if guard["decision"] == "block":
                        msg = f"[BLOCKED] {guard['reason']}"
                        emit(msg)
                        history_lines.append(f"{step}. {msg}")
                        prev_had_issue = True
                        break

                    if guard["decision"] == "dry_run":
                        dry_run_triggered = True
                        msg = f"[DRY-RUN dự kiến] {act_name}: {act.get('target') or act.get('command') or act.get('text') or act.get('note') or ''}"
                        emit(msg)
                        history_lines.append(f"{step}. {msg}")
                        continue

                    if guard["decision"] == "confirm":
                        emit(f"[SAFETY GATE] Yêu cầu xác nhận: {guard['reason']}")
                        emit_status("CONFIRM", step=step, model=res["model_used"], milestone=cur_ms_title, detail=f"Chờ xác nhận: {guard['reason'][:42]}")
                        approved = bool(confirm_fn(guard["reason"], act)) if confirm_fn else False
                        if not approved:
                            msg = f"[DENIED] Người dùng từ chối: {guard['reason']}"
                            emit(msg)
                            history_lines.append(f"{step}. {msg}")
                            batch_stopped = True
                            break
                        emit(f"[APPROVED] Người dùng đã cho phép thực hiện {act_name}.")

                    norm_wp = None
                    if act_name == "WRITE_FILE":
                        raw_wp = str(act.get("path") or act.get("target") or "").strip()
                        norm_wp = os.path.abspath(os.path.expanduser(raw_wp)).lower() if raw_wp else ""
                        if norm_wp and last_write_path and norm_wp == last_write_path:
                            repeat_write_count += 1
                            msg = (
                                f"[ANTI-REPEAT] File '{raw_wp}' đã được lưu thành công ở bước trước — "
                                "bỏ qua ghi đè lặp lại, hãy chạy kiểm tra hoặc sang bước kế tiếp."
                            )
                            emit(msg)
                            history_lines.append(f"{step}. {msg}")
                            break

                    before_sig = obs.get("signature") or []
                    try:
                        exec_res = self.executor.execute_action(act, obs)
                    except Exception as exc:
                        err_msg = f"[ERROR] {act_name}: {exc}"
                        emit(err_msg)
                        history_lines.append(f"{step}. {err_msg}")
                        prev_had_issue = True
                        break

                    if act_name == "READ_SCREEN":
                        requested_vision = True

                    if act_name in _MUTATING_ACTIONS:
                        has_mutating_action = True

                    if act_name == "WRITE_FILE" and norm_wp:
                        last_write_path = norm_wp
                        repeat_write_count = 0
                    elif act_name in ("RUN_COMMAND", "READ_FILE", "TAP_OR_CLICK", "INPUT_TEXT", "PRESS_KEY_OR_SHORTCUT"):
                        last_write_path = None
                        repeat_write_count = 0

                    # Kiem chung UI Delta sau thuc thi
                    effect_note = ""
                    if win32_input.IS_WINDOWS and before_sig and act_name in (
                        "TAP_OR_CLICK",
                        "INPUT_TEXT",
                        "PRESS_KEY_OR_SHORTCUT",
                        "SCROLL_OR_SWIPE",
                    ):
                        bounds = obs["monitor_bounds"]
                        after_rgb = win32_input.capture_rect_rgb(*bounds)
                        after_sig = compute_screen_signature(after_rgb, bounds[2], bounds[3])
                        delta = compute_signature_diff_pct(before_sig, after_sig)
                        effect_note = f" [EFFECT: màn hình đổi {delta:.1f}%]" if delta >= 0.8 else " [EFFECT: không thấy thay đổi]"
                        if delta < 0.8:
                            prev_had_issue = True

                        fp = self._action_fingerprint(act)
                        if fp == last_fp and delta < 0.8:
                            repeat_no_change += 1
                        else:
                            repeat_no_change = 0
                        last_fp = fp
                    else:
                        repeat_no_change = 0

                    snippet = ""
                    if exec_res.get("extracted_text"):
                        snippet = f"\nDỮ LIỆU THU ĐƯỢC:\n{exec_res['extracted_text'][:1600]}"
                        emit(f"Kết quả {act_name}: {exec_res['detail']} ({len(exec_res['extracted_text'])} ký tự)")
                    else:
                        emit(f"Thực thi: {exec_res['detail']}{effect_note}")

                    history_lines.append(f"{step}. [OK] {exec_res['detail']}{effect_note}{snippet}")

                    if exec_res.get("early_break"):
                        emit("Early-Break: ngắt batch để quan sát giao diện mới.")
                        break

                if policy_mode == "dry_run" and (dry_run_triggered or step >= 3):
                    return {
                        "ok": True,
                        "dry_run": True,
                        "steps_executed": step,
                        "answer": "\n\n".join(last_answers),
                        "finalReply": final_reply or "Đã mô phỏng bước kế tiếp ở chế độ Dry-Run (không click/gõ thật).",
                        "milestones": milestones,
                        "used_models": used_models,
                    }

                if batch_stopped or self._is_stopped(stop_event):
                    return {
                        "ok": False,
                        "cancelled": True,
                        "steps_executed": step,
                        "answer": "\n\n".join(last_answers),
                        "finalReply": "Đã dừng tác vụ theo yêu cầu.",
                        "milestones": milestones,
                        "used_models": used_models,
                    }

                if (pending_finish or decision.get("done")) and not explicit_noop:
                    needs_verify = (
                        enable_verification
                        and policy_mode != "dry_run"
                        and (has_mutating_action or not (last_answers or decision.get("answer")))
                    )
                    if needs_verify:
                        emit_status("VERIFY", step=step, model=res["model_used"], milestone=cur_ms_title, detail="Đang kiểm chứng kết quả thực tế...")
                        if win32_input.IS_WINDOWS:
                            time.sleep(0.3)
                        v_ss_path = os.path.join(tmp_dir, f"verify_{step}.jpg")
                        v_obs = self.observer.observe(
                            exclude_hwnd=exclude_hwnd,
                            screenshot_path=v_ss_path,
                        )
                        v_now_str = self._now_fn().strftime("%Y-%m-%d %H:%M:%S")
                        v_res = self.verifier.verify(
                            api_key=api_key,
                            user_goal=clean_goal,
                            history_lines=history_lines,
                            claimed_final_reply=final_reply,
                            claimed_answer="\n\n".join(last_answers),
                            observation=v_obs,
                            current_time_str=v_now_str,
                            stop_event=stop_event,
                            status_fn=lambda msg: emit_status("VERIFY", step=step, milestone=cur_ms_title, detail=msg),
                        )
                        used_models.append(v_res.get("model_used", ""))
                        if not v_res["verified"]:
                            verify_rejections += 1
                            miss = v_res.get("missingEvidence") or "Chưa thấy bằng chứng hoàn thành trên màn hình."
                            nhint = v_res.get("nextHint") or "Kiểm tra lại giao diện hiện tại và sửa thao tác còn thiếu."
                            emit(f"Agent 5 (Verifier): CHƯA ĐẠT — {miss} (từ chối FINISH lần {verify_rejections}/3)")
                            history_lines.append(f"{step}. [VERIFICATION_REJECTED] {miss} | Gợi ý sửa: {nhint}")
                            verifier_hint = f"KIỂM CHỨNG TỪ CHỐI KẾT THÚC: {miss}. HÃY SỬA NGAY: {nhint}"
                            last_fp = None
                            repeat_no_change = 0
                            if verify_rejections >= 3:
                                fail_msg = f"Chưa thể xác minh hoàn thành sau 3 lần kiểm chứng: {miss}"
                                emit(fail_msg)
                                emit_status("STOPPED", step=step, milestone=cur_ms_title, detail="Chưa đạt kiểm chứng cuối.")
                                return {
                                    "ok": False,
                                    "verified": False,
                                    "verification_failed": True,
                                    "steps_executed": step,
                                    "answer": "\n\n".join(last_answers),
                                    "finalReply": fail_msg,
                                    "milestones": milestones,
                                    "used_models": used_models,
                                }
                            continue
                        emit(
                            f"Agent 5 (Verifier — {v_res.get('model_used')}): ĐẠT (tin cậy {v_res.get('confidence', 0)}%)!"
                        )

                    completed_ms = set(range(len(milestones)))
                    if on_milestones:
                        on_milestones(milestones, len(milestones) - 1, completed_ms)
                    emit(f"Hoàn tất mục tiêu sau {step} bước!")
                    emit_status("DONE", step=step, model=res["model_used"], milestone=cur_ms_title, detail="Hoàn tất mục tiêu!")
                    return {
                        "ok": True,
                        "verified": True,
                        "steps_executed": step,
                        "answer": "\n\n".join(last_answers),
                        "finalReply": final_reply or decision.get("answer") or "Đã hoàn thành yêu cầu.",
                        "milestones": milestones,
                        "used_models": used_models,
                    }

                if repeat_no_change >= 3 or repeat_write_count >= 3:
                    msg = "Phát hiện lặp thao tác không hiệu quả 3 lần liên tiếp (Stuck Detector), tạm dừng để tránh kẹt."
                    emit(msg)
                    emit_status("STOPPED", step=step, milestone=cur_ms_title, detail="Dừng do phát hiện lặp.")
                    return {
                        "ok": False,
                        "stalled": True,
                        "steps_executed": step,
                        "answer": "\n\n".join(last_answers),
                        "finalReply": msg,
                        "milestones": milestones,
                        "used_models": used_models,
                    }

        return {
            "ok": False,
            "steps_executed": max_steps,
            "answer": "\n\n".join(last_answers),
            "finalReply": final_reply or f"Đã đạt giới hạn {max_steps} bước nhưng chưa nhận tín hiệu hoàn tất cuối cùng.",
            "milestones": milestones,
            "used_models": used_models,
        }

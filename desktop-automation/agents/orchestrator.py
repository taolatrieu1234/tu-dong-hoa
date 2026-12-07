import os
import threading
import time

from agents.art_director import ArtDirectorAgent
from agents.stroke_executor import StrokeExecutorAgent
from agents.tool_specialist import ToolSpecialistAgent
from agents.visual_critic import VisualCriticAgent
from core import win32_input
from core.cv_vectorizer import extract_residual_correction_ops
from core.gemini_client import GeminiFallbackClient
from core.image_utils import compute_canvas_diff
from core.paint_adapter import CanvasBox, PaintController


class PaintMultiAgentOrchestrator:
    """
    Agent 2: Dieu phoi vong lap ReAct (Art Director -> Tool Specialist -> Executor -> Visual Critic).
    Ho tro Checkpoint Undo (Ctrl+Z) va dung khan cap qua stop_event.
    """

    def __init__(
        self,
        gemini_client: GeminiFallbackClient | None = None,
        paint_controller: PaintController | None = None,
        cache_path: str | None = None,
    ):
        self.gemini = gemini_client or GeminiFallbackClient()
        self.paint = paint_controller or PaintController()
        self.art_director = ArtDirectorAgent(self.gemini)
        self.tool_specialist = ToolSpecialistAgent(self.gemini, cache_path=cache_path)
        self.executor = StrokeExecutorAgent(self.tool_specialist)
        self.critic = VisualCriticAgent(self.gemini)

    def run(
        self,
        api_key: str,
        reference_image_path: str,
        detail_mode: str = "hybrid_cv",
        enable_critic: bool = True,
        max_retries_per_layer: int = 1,
        max_refine_rounds: int = 3,
        target_similarity: float = 92.0,
        stop_event: threading.Event | None = None,
        log_fn=None,
        on_canvas_calibrated=None,
    ) -> dict:
        def emit(msg: str):
            if log_fn:
                log_fn(msg)

        if not api_key or not api_key.strip():
            raise ValueError("Chưa nhập Gemini API Key.")
        if not reference_image_path or not os.path.isfile(reference_image_path):
            raise FileNotFoundError("Không tìm thấy file ảnh mẫu.")

        emit("Agent 2 (Calibrator): Đang mở MS Paint và hiệu chuẩn vùng Canvas...")
        hwnd, canvas, cal_method = self.paint.open_and_calibrate()
        if on_canvas_calibrated:
            on_canvas_calibrated(hwnd, canvas, cal_method)
        emit(f"Canvas ({cal_method}): {canvas.width}x{canvas.height} tại ({canvas.left}, {canvas.top}).")

        self.tool_specialist.reset_session_state()
        self.tool_specialist.discover_ribbon(hwnd, api_key=api_key, log_fn=emit)
        paint_palette_rgbs = [s["rgb"] for s in self.tool_specialist.swatch_coords]

        if stop_event and stop_event.is_set():
            return {"ok": False, "cancelled": True, "message": "Đã dừng trước khi phân tích ảnh."}

        emit("Agent 1 (Art Director + CV Vectorizer): Đang phân tích ảnh mẫu và trích xuất vector...")
        plan_bundle = self.art_director.create_plan(
            api_key=api_key,
            reference_image_path=reference_image_path,
            detail_mode=detail_mode,
            paint_palette_rgbs=paint_palette_rgbs,
        )
        plan = plan_bundle["plan"]
        ref_rgb = plan_bundle["ref_rgb"]
        ref_size = plan_bundle["ref_size"]
        layers = plan["layers"]
        emit(
            f"Art Director ({plan_bundle['model_used']}): {plan['summary']}."
        )

        total_layers = len(layers)
        final_diff = None

        for idx, layer in enumerate(layers):
            if stop_event and stop_event.is_set():
                return {"ok": False, "cancelled": True, "message": "Đã dừng bởi người dùng."}

            emit(f"--- Thực thi Layer {idx + 1}/{total_layers}: {layer['name']} ---")

            ready, guard_reason = win32_input.ensure_window_ready_for_drawing(hwnd)
            if not ready:
                raise RuntimeError(f"Pre-Draw Guard: {guard_reason}")

            before_rgb = win32_input.capture_rect_rgb(
                canvas.left, canvas.top, canvas.width, canvas.height
            )
            before_diff = compute_canvas_diff(
                ref_rgb, ref_size[0], ref_size[1], before_rgb, canvas.width, canvas.height
            )
            prev_cov = before_diff["cur_non_white_pct"]

            executed = self.executor.execute_operations(
                hwnd=hwnd,
                canvas=canvas,
                operations=layer["operations"],
                api_key=api_key,
                stop_event=stop_event,
                log_fn=emit,
            )

            if stop_event and stop_event.is_set():
                return {"ok": False, "cancelled": True, "message": "Đã dừng bởi người dùng."}

            time.sleep(0.2)
            after_rgb = win32_input.capture_rect_rgb(
                canvas.left, canvas.top, canvas.width, canvas.height
            )
            final_diff = compute_canvas_diff(
                ref_rgb, ref_size[0], ref_size[1], after_rgb, canvas.width, canvas.height
            )

            should_run_llm_critic = enable_critic and detail_mode == "ai_sketch"
            if not should_run_llm_critic:
                emit(
                    f"Layer {idx + 1} xong (tương đồng hiện tại: {final_diff['similarity_pct']}%)."
                )
                continue

            for attempt in range(max_retries_per_layer + 1):
                if stop_event and stop_event.is_set():
                    return {"ok": False, "cancelled": True, "message": "Đã dừng bởi người dùng."}

                emit(f"Agent 5 (Visual Critic): Đang đối chiếu Layer {idx + 1} với ảnh mẫu...")
                critic_res = self.critic.evaluate_layer(
                    api_key=api_key,
                    ref_rgb=ref_rgb,
                    ref_size=ref_size,
                    cur_rgb=after_rgb,
                    cur_size=(canvas.width, canvas.height),
                    layer=layer,
                    prev_cov_pct=prev_cov,
                    is_final_layer=(idx == total_layers - 1),
                )
                final_diff = critic_res["diff"]
                verdict = critic_res["verdict"]
                emit(
                    f"Visual Critic -> {verdict} (tương đồng: {final_diff['similarity_pct']}%): "
                    f"{critic_res['reason']}"
                )

                if verdict == "PASS":
                    break

                if verdict == "RETRY_UNDO" and attempt < max_retries_per_layer:
                    undo_steps = max(1, critic_res.get("undoCount") or executed)
                    emit(f"Hoàn tác {undo_steps} bước (Ctrl+Z) để vẽ lại Layer {idx + 1}...")
                    for _ in range(undo_steps):
                        win32_input.send_hotkey(win32_input.VK_CONTROL, win32_input.VK_Z)
                        time.sleep(0.08)
                    self.tool_specialist.reset_session_state()

                    retry_ops = critic_res.get("correctiveOperations") or layer["operations"]
                    executed = self.executor.execute_operations(
                        hwnd=hwnd,
                        canvas=canvas,
                        operations=retry_ops,
                        api_key=api_key,
                        stop_event=stop_event,
                        log_fn=emit,
                    )
                    time.sleep(0.2)
                    after_rgb = win32_input.capture_rect_rgb(
                        canvas.left, canvas.top, canvas.width, canvas.height
                    )
                    continue

                if verdict == "REFINE" and critic_res.get("correctiveOperations"):
                    emit("Thực thi nét tinh chỉnh bổ sung từ Visual Critic...")
                    self.executor.execute_operations(
                        hwnd=hwnd,
                        canvas=canvas,
                        operations=critic_res["correctiveOperations"],
                        api_key=api_key,
                        stop_event=stop_event,
                        log_fn=emit,
                    )
                break

        # Vòng lặp tự kiểm chứng & vẽ bù sai khác (Iterative Residual Verification Loop)
        if enable_critic and max_refine_rounds > 0 and detail_mode != "ai_sketch":
            for r_idx in range(1, max_refine_rounds + 1):
                if (stop_event and stop_event.is_set()) or win32_input.is_key_pressed(
                    win32_input.VK_ESCAPE
                ):
                    if stop_event:
                        stop_event.set()
                    return {"ok": False, "cancelled": True, "message": "Đã dừng bởi người dùng."}

                ready, guard_reason = win32_input.ensure_window_ready_for_drawing(hwnd)
                if not ready:
                    raise RuntimeError(f"Pre-Draw Guard: {guard_reason}")

                cur_rgb = win32_input.capture_rect_rgb(
                    canvas.left, canvas.top, canvas.width, canvas.height
                )
                prev_diff = compute_canvas_diff(
                    ref_rgb, ref_size[0], ref_size[1], cur_rgb, canvas.width, canvas.height
                )
                final_diff = prev_diff

                if prev_diff["similarity_pct"] >= target_similarity:
                    emit(
                        f"Đã đạt ngưỡng tương đồng mục tiêu ({prev_diff['similarity_pct']}% >= {target_similarity}%)."
                    )
                    break

                residual_ops = extract_residual_correction_ops(
                    ref_rgb,
                    ref_size[0],
                    ref_size[1],
                    cur_rgb,
                    canvas.width,
                    canvas.height,
                    palette_rgbs=paint_palette_rgbs,
                    max_ops=160,
                )
                if not residual_ops:
                    emit("Không còn sai lệch đáng kể để vẽ bù thêm.")
                    break

                emit(
                    f"Vòng tự kiểm chứng {r_idx}/{max_refine_rounds}: "
                    f"tương đồng {prev_diff['similarity_pct']}% → vẽ bù {len(residual_ops)} vùng/nét còn thiếu..."
                )
                exec_count = self.executor.execute_operations(
                    hwnd=hwnd,
                    canvas=canvas,
                    operations=residual_ops,
                    api_key=api_key,
                    stop_event=stop_event,
                    log_fn=emit,
                )
                time.sleep(0.18)

                after_refine_rgb = win32_input.capture_rect_rgb(
                    canvas.left, canvas.top, canvas.width, canvas.height
                )
                new_diff = compute_canvas_diff(
                    ref_rgb,
                    ref_size[0],
                    ref_size[1],
                    after_refine_rgb,
                    canvas.width,
                    canvas.height,
                )

                if new_diff["similarity_pct"] < prev_diff["similarity_pct"] - 1.5 and exec_count > 0:
                    emit(
                        f"Vòng {r_idx} làm giảm độ khớp ({prev_diff['similarity_pct']}% -> {new_diff['similarity_pct']}%) → hoàn tác Ctrl+Z."
                    )
                    for _ in range(exec_count):
                        win32_input.send_hotkey(win32_input.VK_CONTROL, win32_input.VK_Z)
                        time.sleep(0.04)
                    self.tool_specialist.reset_session_state()
                    break

                gain = new_diff["similarity_pct"] - prev_diff["similarity_pct"]
                final_diff = new_diff
                emit(
                    f"Sau vòng kiểm chứng {r_idx}: độ tương đồng = {final_diff['similarity_pct']}% (tăng {gain:+.1f}%)."
                )
                if gain < 0.5:
                    emit("Độ khớp đã hội tụ tối đa với nét cọ hiện tại.")
                    break

        sim = final_diff["similarity_pct"] if final_diff else 0.0
        emit(f"Hoàn tất Multi-Agent vẽ tranh! Độ tương đồng ước tính: {sim}%.")
        return {
            "ok": True,
            "layers_count": total_layers,
            "similarity_pct": sim,
            "summary": plan["summary"],
        }

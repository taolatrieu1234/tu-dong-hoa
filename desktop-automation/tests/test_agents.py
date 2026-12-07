import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from agents.art_director import ArtDirectorAgent, parse_painting_plan, parse_roi_crop_box
from agents.orchestrator import PaintMultiAgentOrchestrator
from agents.stroke_executor import StrokeExecutorAgent, compute_changed_area_pct
from agents.tool_specialist import (
    ToolSpecialistAgent,
    extract_palette_swatches,
    match_controls_by_heuristics,
)
from agents.visual_critic import VisualCriticAgent, detect_fill_overflow
from core import uia_helper
from core.cv_vectorizer import (
    crop_rgb_normalized,
    downsample_preserving_outlines,
    extract_residual_correction_ops,
    quantize_to_paint_grid,
    vectorize_image_to_layers,
)
from core.image_utils import (
    compute_canvas_diff,
    decode_png_to_rgb,
    encode_rgb_to_png,
    extract_dominant_palette,
    render_grid_overlay_rgb,
    render_som_boxes_rgb,
)
from core.paint_adapter import CanvasBox


def make_solid_rgb(w: int, h: int, color: tuple[int, int, int]) -> bytes:
    return bytes(color) * (w * h)


class TestImageUtils(unittest.TestCase):
    def test_png_roundtrip_and_overlays(self):
        w, h = 120, 120
        rgb = bytearray(make_solid_rgb(w, h, (255, 255, 255)))
        # Ve o vuong do o giua
        for y in range(40, 80):
            for x in range(40, 80):
                idx = (y * w + x) * 3
                rgb[idx : idx + 3] = b"\xdc\x26\x26"

        png = encode_rgb_to_png(bytes(rgb), w, h)
        dec_rgb, dw, dh = decode_png_to_rgb(png)
        self.assertEqual((dw, dh), (w, h))
        self.assertEqual(dec_rgb, bytes(rgb))

        gridded = render_grid_overlay_rgb(dec_rgb, w, h, step_norm=100)
        self.assertEqual(len(gridded), len(dec_rgb))
        self.assertNotEqual(gridded, dec_rgb)

        som = render_som_boxes_rgb(
            dec_rgb, w, h, [{"id": 1, "left": 10, "top": 10, "width": 30, "height": 20}]
        )
        self.assertEqual(len(som), len(dec_rgb))
        self.assertNotEqual(som, dec_rgb)

    def test_extract_dominant_palette_and_diff(self):
        w, h = 100, 100
        ref = bytearray(make_solid_rgb(w, h, (255, 255, 255)))
        for y in range(10, 60):
            for x in range(10, 90):
                idx = (y * w + x) * 3
                ref[idx : idx + 3] = b"\x00\x64\xff"  # Xanh duong

        palette = extract_dominant_palette(bytes(ref), w, h, max_colors=4)
        self.assertGreaterEqual(len(palette), 1)
        self.assertLess(palette[0]["rgb"][0], 30)
        self.assertGreater(palette[0]["rgb"][2], 200)

        same = compute_canvas_diff(bytes(ref), w, h, bytes(ref), w, h)
        self.assertEqual(same["similarity_pct"], 100.0)
        self.assertEqual(same["hotspots"], [])

        blank = make_solid_rgb(w, h, (255, 255, 255))
        diff = compute_canvas_diff(bytes(ref), w, h, blank, w, h)
        self.assertLess(diff["similarity_pct"], 80.0)
        self.assertGreater(len(diff["hotspots"]), 0)


class TestArtDirectorAndCritic(unittest.TestCase):
    def test_parse_painting_plan_clamps_coords_and_rgb(self):
        raw = json.dumps(
            {
                "summary": "Ngôi nhà đơn giản",
                "layers": [
                    {
                        "name": "Layer 0: Khối nhà",
                        "operations": [
                            {
                                "tool": "rectangle",
                                "size": "thick",
                                "colorRgb": [300, -10, 128],
                                "points": [[-50, 1500], [700, 800]],
                            }
                        ],
                    }
                ],
            }
        )
        plan = parse_painting_plan(raw)
        op = plan["layers"][0]["operations"][0]
        self.assertEqual(op["colorRgb"], [255, 0, 128])
        self.assertEqual(op["points"], [[5, 995], [700, 800]])

    def test_art_director_create_plan_with_mock_gemini(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.return_value = {
            "text": json.dumps(
                {
                    "summary": "Mặt trời đỏ",
                    "layers": [
                        {
                            "name": "Layer 0",
                            "operations": [
                                {
                                    "tool": "oval",
                                    "size": "medium",
                                    "colorRgb": [255, 0, 0],
                                    "points": [[300, 300], [600, 600]],
                                }
                            ],
                        }
                    ],
                }
            ),
            "model_used": "gemini-4-hydrogen",
        }
        director = ArtDirectorAgent(mock_gemini)

        with tempfile.TemporaryDirectory() as tmp:
            img_path = os.path.join(tmp, "ref.png")
            rgb = make_solid_rgb(80, 80, (255, 0, 0))
            with open(img_path, "wb") as f:
                f.write(encode_rgb_to_png(rgb, 80, 80))

            res = director.create_plan("fake-key", img_path, detail_mode="ai_sketch")
            self.assertEqual(res["model_used"], "gemini-4-hydrogen")
            self.assertEqual(len(res["plan"]["layers"]), 1)
            self.assertTrue(mock_gemini.generate.called)

    def test_cv_vectorizer_and_roi_crop_pipeline(self):
        summary, box = parse_roi_crop_box(
            json.dumps(
                {
                    "summary": "Khuôn mặt buồn",
                    "isScreenshotWithMargins": True,
                    "cropBox": [0, 150, 760, 1000],
                }
            )
        )
        self.assertEqual(summary, "Khuôn mặt buồn")
        self.assertEqual(box, [0, 150, 760, 1000])

        # Tao anh cartoon gia lap 160x120: nen xanh nhat, dau vang co vien den, ao cam
        w, h = 160, 120
        rgb = bytearray(make_solid_rgb(w, h, (153, 217, 234)))
        # Ao cam o duoi (y=90..119)
        for y in range(90, h):
            for x in range(w):
                idx = (y * w + x) * 3
                rgb[idx : idx + 3] = b"\xff\x7f\x27"
        # Vien den ngan ao
        for x in range(w):
            for y in (88, 89, 90):
                idx = (y * w + x) * 3
                rgb[idx : idx + 3] = b"\x00\x00\x00"
        # Dau tron o giua (cx=80, cy=50, r=28) to da va vien den
        for y in range(18, 84):
            for x in range(48, 112):
                d = ((x - 80) ** 2 + (y - 50) ** 2) ** 0.5
                idx = (y * w + x) * 3
                if 25.5 <= d <= 29.0:
                    rgb[idx : idx + 3] = b"\x00\x00\x00"
                elif d < 25.5:
                    rgb[idx : idx + 3] = b"\xef\xe4\xb0"

        cropped, cw, ch = crop_rgb_normalized(bytes(rgb), w, h, [0, 0, 1000, 1000])
        plan = vectorize_image_to_layers(
            cropped,
            cw,
            ch,
            palette_rgbs=[(153, 217, 234), (239, 228, 176), (255, 127, 39)],
        )
        names = [l["name"] for l in plan["layers"]]
        self.assertTrue(any("nền" in n.lower() for n in names))
        self.assertTrue(any("mảng màu" in n.lower() for n in names))
        self.assertTrue(any("đường viền" in n.lower() for n in names))
        # Co nhieu duong polyline chi tiet chu khong phai vai net tho
        outline_ops = plan["layers"][-1]["operations"]
        self.assertGreaterEqual(len(outline_ops), 2)
        self.assertGreaterEqual(max(len(op["points"]) for op in outline_ops), 6)

    def test_pastel_colors_never_snap_to_white_and_residual_loop_recovers(self):
        # Kiem tra mau pastel (xanh troi nhat, da nhat) khong bi mat thanh White ngay ca khi thieu swatch pastel
        w, h = 80, 80
        ref = bytearray(make_solid_rgb(w, h, (165, 217, 234)))  # Sky blue
        for y in range(25, 55):
            for x in range(25, 55):
                idx = (y * w + x) * 3
                ref[idx : idx + 3] = b"\xf5\xe5\xb2"  # Beige skin
        for x in range(20, 60):
            idx = (40 * w + x) * 3
            ref[idx : idx + 3] = b"\x00\x00\x00"  # Net den manh 1px

        avg_rgb, dark_mask, nw, nh = downsample_preserving_outlines(bytes(ref), w, h, max_side=40)
        # Net den 1px van phai con lien tuc sau khi thu nho 2x
        self.assertGreaterEqual(sum(dark_mask), 18)

        # Chi dua bang mau ngheo nan (thieu pastel) -> pastel van giu nguyen mau gan nhat, KHONG thanh White (1)
        grid, _ = quantize_to_paint_grid(avg_rgb, dark_mask, nw, nh, [(0, 162, 232), (255, 242, 0)])
        self.assertNotIn(1, grid)

        # Kiem tra Residual Extractor phat hien vung mau + net den bi thieu tren canvas rong
        blank_cur = make_solid_rgb(w, h, (255, 255, 255))
        ops = extract_residual_correction_ops(
            bytes(ref),
            w,
            h,
            blank_cur,
            w,
            h,
            palette_rgbs=[(153, 217, 234), (239, 228, 176)],
        )
        self.assertGreater(len(ops), 0)
        self.assertTrue(any(op["colorRgb"] == [0, 0, 0] for op in ops))
        self.assertTrue(any(op["colorRgb"] != [0, 0, 0] for op in ops))

    def test_orchestrator_iterative_verification_loop_rolls_back_on_degradation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref_path = os.path.join(tmp, "ref.png")
            ref_rgb = make_solid_rgb(64, 64, (153, 217, 234))
            with open(ref_path, "wb") as f:
                f.write(encode_rgb_to_png(ref_rgb, 64, 64))

            mock_paint = mock.MagicMock()
            mock_paint.open_and_calibrate.return_value = (
                12345,
                CanvasBox(0, 150, 64, 64),
                "pixel_white_scan",
            )
            orch = PaintMultiAgentOrchestrator(paint_controller=mock_paint)
            orch.tool_specialist.discover_ribbon = mock.MagicMock(return_value={"brush": (50, 50)})
            orch.tool_specialist.swatch_coords = [{"rgb": (153, 217, 234), "pos": (100, 50), "name": "sky"}]
            orch.art_director.create_plan = mock.MagicMock(
                return_value={
                    "plan": {"summary": "Test", "layers": [{"index": 0, "name": "L0", "operations": [{"tool": "fill", "size": "medium", "colorRgb": [153, 217, 234], "points": [[50, 50]], "expectedPct": 95.0}]}]},
                    "palette": [],
                    "ref_rgb": ref_rgb,
                    "ref_size": (64, 64),
                    "model_used": "cv",
                }
            )
            orch.executor.execute_operations = mock.MagicMock(return_value=2)

            # Lan 1: canvas trang -> thap (~35%), sau do tang len 70%, vong 2 giam xuong 50% -> phai Ctrl+Z va dung!
            blank = make_solid_rgb(64, 64, (255, 255, 255))
            better = bytearray(blank)
            better[: len(better) // 2] = make_solid_rgb(64, 32, (153, 217, 234))
            worse = make_solid_rgb(64, 64, (0, 0, 0))

            with mock.patch("agents.orchestrator.win32_input.ensure_window_ready_for_drawing", return_value=(True, "OK")), \
                 mock.patch("agents.orchestrator.win32_input.capture_rect_rgb", side_effect=[blank, blank, blank, bytes(better), bytes(better), worse]), \
                 mock.patch("agents.orchestrator.win32_input.send_hotkey") as mock_hotkey:
                logs = []
                res = orch.run(
                    api_key="fake-key",
                    reference_image_path=ref_path,
                    detail_mode="hybrid_cv",
                    enable_critic=True,
                    max_refine_rounds=3,
                    log_fn=logs.append,
                )

            self.assertTrue(res["ok"])
            self.assertTrue(mock_hotkey.called)
            self.assertTrue(any("hoàn tác Ctrl+Z" in m for m in logs))

    def test_per_fill_leak_guard_undoes_and_falls_back_to_scanline(self):
        tools = ToolSpecialistAgent()
        tools.tool_coords = {"brush": (40, 25), "fill": (70, 25)}
        tools.swatch_coords = [{"rgb": (255, 127, 39), "pos": (120, 25), "name": "orange"}]
        executor = StrokeExecutorAgent(tools)
        canvas = CanvasBox(0, 150, 64, 64)

        before_rgb = make_solid_rgb(64, 64, (153, 217, 234))
        leaked_rgb = make_solid_rgb(64, 64, (255, 127, 39))  # 100% man hinh bi tran mau

        op = {
            "tool": "fill",
            "size": "medium",
            "colorRgb": [255, 127, 39],
            "points": [[500, 800]],
            "expectedPct": 15.0,
            "fallbackStrips": [[[100, 800], [900, 800]], [[100, 820], [900, 820]]],
        }

        with mock.patch("agents.stroke_executor.win32_input.ensure_window_ready_for_drawing", return_value=(True, "OK")), \
             mock.patch("agents.stroke_executor.win32_input.click_at"), \
             mock.patch("agents.stroke_executor.win32_input.capture_rect_rgb", side_effect=[before_rgb, leaked_rgb]), \
             mock.patch("agents.stroke_executor.win32_input.send_hotkey") as mock_hotkey, \
             mock.patch("agents.stroke_executor.win32_input.drag_path") as mock_drag:
            logs = []
            count = executor.execute_operations(12345, canvas, [op], log_fn=logs.append)

        self.assertTrue(mock_hotkey.called)  # Ctrl+Z khi phat hien tran
        self.assertEqual(mock_drag.call_count, 2)  # Ve 2 dai Scanline fallback
        self.assertEqual(count, 2)

    def test_visual_critic_detects_fill_overflow_without_api_call(self):
        layer = {
            "name": "Tô màu trời",
            "operations": [
                {"tool": "brush", "size": "medium", "colorRgb": [0, 0, 0], "points": [[10, 10], [90, 90]]},
                {"tool": "fill", "size": "medium", "colorRgb": [0, 150, 255], "points": [[500, 500]]},
            ],
        }
        ref_rgb = make_solid_rgb(64, 64, (255, 255, 255))
        # Canvas bi tran mau xanh kin 100%
        leaked_rgb = make_solid_rgb(64, 64, (0, 150, 255))

        mock_gemini = mock.MagicMock()
        critic = VisualCriticAgent(mock_gemini)
        res = critic.evaluate_layer(
            api_key="fake-key",
            ref_rgb=ref_rgb,
            ref_size=(64, 64),
            cur_rgb=leaked_rgb,
            cur_size=(64, 64),
            layer=layer,
            prev_cov_pct=5.0,
        )
        self.assertEqual(res["verdict"], "RETRY_UNDO")
        self.assertEqual(res["source"], "deterministic_guard")
        self.assertFalse(mock_gemini.generate.called)


class TestToolSpecialistAndOrchestrator(unittest.TestCase):
    def test_match_controls_swatches_and_cache_roundtrip(self):
        # Tao anh Ribbon gia lap 200x60: ben phai (x=150..180, y=10..40) la o mau xanh la dong nhat
        rw, rh = 200, 60
        ribbon_rgb = bytearray(make_solid_rgb(rw, rh, (240, 240, 240)))
        for y in range(15, 35):
            for x in range(155, 175):
                idx = (y * rw + x) * 3
                ribbon_rgb[idx : idx + 3] = b"\x22\xb1\x4c"

        controls = [
            {"id": 1, "name": "Brushes", "automationId": "BrushBtn", "cx": 40, "cy": 25, "width": 24, "height": 24},
            {"id": 2, "name": "Tô màu", "automationId": "FillBtn", "cx": 70, "cy": 25, "width": 24, "height": 24},
            {"id": 3, "name": "Red", "automationId": "SwatchRed", "cx": 120, "cy": 25, "width": 20, "height": 20},
            {"id": 4, "name": "", "automationId": "ColorItem4", "cx": 165, "cy": 25, "width": 20, "height": 20},
        ]
        matched = match_controls_by_heuristics(controls)
        self.assertIn("brush", matched)
        self.assertIn("fill", matched)

        swatches = extract_palette_swatches(
            controls, ribbon_rgb=bytes(ribbon_rgb), origin_x=0, origin_y=0, ribbon_w=rw, ribbon_h=rh
        )
        self.assertEqual(len(swatches), 2)
        self.assertEqual(swatches[0]["pos"], (120, 25))
        self.assertEqual(swatches[1]["pos"], (165, 25))
        self.assertEqual(swatches[1]["rgb"], (0x22, 0xB1, 0x4C))

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = os.path.join(tmp, "tool_cache.json")
            agent1 = ToolSpecialistAgent(cache_path=cache_file)
            agent1.tool_coords = {"brush": (40, 25), "fill": (70, 25)}
            agent1.swatch_coords = swatches + [
                {"rgb": (0, 0, 0), "pos": (100, 25), "name": "black"},
                {"rgb": (255, 255, 255), "pos": (110, 25), "name": "white"},
            ]
            agent1._save_cache((0, 0, 1920, 1080))

            agent2 = ToolSpecialistAgent(cache_path=cache_file)
            loaded = agent2._load_cache((0, 0, 1920, 1080))
            self.assertTrue(loaded)
            self.assertEqual(agent2.tool_coords["brush"], (40, 25))
            self.assertEqual(len(agent2.swatch_coords), 4)

            with mock.patch("agents.tool_specialist.win32_input.click_at") as mock_click:
                self.assertTrue(agent2.set_color_rgb(123, [30, 175, 70]))
                self.assertTrue(agent2.set_color_rgb(123, [35, 180, 75]))
                # Cung o mau gan nhat -> chi click 1 lan duy nhat
                self.assertEqual(mock_click.call_count, 1)
                mock_click.assert_called_with(165, 25)

    def test_pre_draw_guard_blocks_execution_when_modal_open(self):
        tools = ToolSpecialistAgent()
        tools.tool_coords = {"brush": (40, 25)}
        executor = StrokeExecutorAgent(tools)
        canvas = CanvasBox(0, 150, 500, 500)

        with mock.patch(
            "agents.stroke_executor.win32_input.ensure_window_ready_for_drawing",
            return_value=(False, "Paint đang bị hộp thoại modal chặn"),
        ), mock.patch("agents.stroke_executor.win32_input.drag_path") as mock_drag:
            with self.assertRaises(RuntimeError) as ctx:
                executor.execute_operations(
                    12345,
                    canvas,
                    [{"tool": "brush", "size": "medium", "colorRgb": [0, 0, 0], "points": [[10, 10], [50, 50]]}],
                )
            self.assertIn("Pre-Draw Guard", str(ctx.exception))
            self.assertFalse(mock_drag.called)

    def test_uia_helper_uses_dollar_null_no_window_and_handles_timeout(self):
        with mock.patch("core.uia_helper.subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="powershell", timeout=8)
            res = uia_helper.inspect_window_uia_controls(12345, timeout_s=8)
            self.assertEqual(res, [])
            ps_arg = mock_run.call_args[0][0][-1]
            self.assertIn("$maxY = $null", ps_arg)
            self.assertIn("OrCondition", ps_arg)
            self.assertIn("creationflags", mock_run.call_args[1])

    def test_orchestrator_runs_layers_with_undo_recovery_and_stop_event(self):
        fake_plan = {
            "summary": "Vẽ test",
            "layers": [
                {
                    "index": 0,
                    "name": "Layer 0",
                    "purpose": "Nền",
                    "operations": [
                        {"tool": "line", "size": "medium", "colorRgb": [0, 0, 0], "points": [[100, 100], [400, 400]]}
                    ],
                },
                {
                    "index": 1,
                    "name": "Layer 1",
                    "purpose": "Chi tiết",
                    "operations": [
                        {"tool": "brush", "size": "thin", "colorRgb": [255, 0, 0], "points": [[500, 500], [600, 600]]}
                    ],
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            ref_path = os.path.join(tmp, "ref.png")
            ref_rgb = make_solid_rgb(64, 64, (255, 255, 255))
            with open(ref_path, "wb") as f:
                f.write(encode_rgb_to_png(ref_rgb, 64, 64))

            mock_paint = mock.MagicMock()
            mock_paint.open_and_calibrate.return_value = (
                12345,
                CanvasBox(0, 150, 64, 64),
                "pixel_white_scan",
            )

            orch = PaintMultiAgentOrchestrator(paint_controller=mock_paint)
            orch.art_director.create_plan = mock.MagicMock(
                return_value={
                    "plan": fake_plan,
                    "palette": [],
                    "ref_rgb": ref_rgb,
                    "ref_size": (64, 64),
                    "model_used": "gemini-4-hydrogen",
                }
            )
            orch.tool_specialist.discover_ribbon = mock.MagicMock(return_value={"brush": (50, 50)})
            orch.executor.execute_operations = mock.MagicMock(return_value=1)
            orch.critic.evaluate_layer = mock.MagicMock(
                side_effect=[
                    {
                        "verdict": "RETRY_UNDO",
                        "reason": "Lệch nhẹ",
                        "undoCount": 1,
                        "correctiveOperations": fake_plan["layers"][0]["operations"],
                        "diff": {"similarity_pct": 60.0, "cur_non_white_pct": 10.0, "ref_non_white_pct": 5.0},
                    },
                    {
                        "verdict": "PASS",
                        "reason": "Ổn sau sửa",
                        "undoCount": 0,
                        "correctiveOperations": [],
                        "diff": {"similarity_pct": 92.0, "cur_non_white_pct": 5.0, "ref_non_white_pct": 5.0},
                    },
                    {
                        "verdict": "PASS",
                        "reason": "Hoàn chỉnh",
                        "undoCount": 0,
                        "correctiveOperations": [],
                        "diff": {"similarity_pct": 96.0, "cur_non_white_pct": 5.0, "ref_non_white_pct": 5.0},
                    },
                ]
            )

            with mock.patch("agents.orchestrator.win32_input.ensure_window_ready_for_drawing", return_value=(True, "OK")), \
                 mock.patch("agents.orchestrator.win32_input.capture_rect_rgb", return_value=ref_rgb), \
                 mock.patch("agents.orchestrator.win32_input.send_hotkey") as mock_hotkey:
                logs = []
                res = orch.run(
                    api_key="fake-key",
                    reference_image_path=ref_path,
                    detail_mode="ai_sketch",
                    enable_critic=True,
                    max_retries_per_layer=1,
                    log_fn=logs.append,
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["layers_count"], 2)
            self.assertEqual(res["similarity_pct"], 96.0)
            # Kiem tra Ctrl+Z da duoc goi khi RETRY_UNDO
            self.assertTrue(mock_hotkey.called)

            # Kiem tra stop_event dung ngay lap tuc
            stop_ev = threading.Event()
            stop_ev.set()
            stopped = orch.run(
                api_key="fake-key",
                reference_image_path=ref_path,
                stop_event=stop_ev,
            )
            self.assertTrue(stopped.get("cancelled"))


if __name__ == "__main__":
    unittest.main()

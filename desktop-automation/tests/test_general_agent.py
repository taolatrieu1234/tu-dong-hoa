from datetime import datetime
import io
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

from agents.general_orchestrator import GeneralTaskOrchestrator, parse_target_time
from agents.react_agent import GeneralReActAgent, parse_react_decision
from agents.task_planner import TaskPlannerAgent, parse_task_plan
from core import os_tools, uia_helper, win32_input
from core.desktop_adapter import (
    DesktopActionExecutor,
    DesktopObserver,
    _win32_children_fallback,
    format_ui_elements_prompt,
    norm_to_screen,
    rank_and_index_uia_elements,
)
from core.image_utils import (
    compute_screen_signature,
    compute_signature_diff_pct,
    scale_rgb_to_max_dim,
)
from core.progress_hud import FloatingProgressHUD
from core.safety_guard import SafetyGuard


def _solid_rgb(w: int, h: int, rgb: tuple[int, int, int]) -> bytes:
    return bytes(rgb) * (w * h)


class TestWin32AndImageExtensions(unittest.TestCase):
    def test_resolve_key_vks_supports_combos_and_rejects_unknown(self):
        vks = win32_input.resolve_key_vks(["Ctrl+Shift", "T", "Enter"])
        self.assertEqual(vks, [win32_input.VK_CONTROL, win32_input.VK_SHIFT, ord("T"), win32_input.VK_RETURN])
        # Kiem tra cac phim OEM dac biet (dac biet Ctrl+` mo terminal VS Code khong nham sang Numpad0)
        self.assertEqual(win32_input.resolve_key_vks(["Ctrl", "Shift", "`"]), [win32_input.VK_CONTROL, win32_input.VK_SHIFT, 0xC0])
        self.assertEqual(win32_input.resolve_key_vks(["Ctrl+`"]), [win32_input.VK_CONTROL, 0xC0])
        self.assertEqual(win32_input.resolve_key_vks(["Ctrl", "-"]), [win32_input.VK_CONTROL, 0xBD])
        self.assertEqual(win32_input.resolve_key_vks(["Ctrl", "+"]), [win32_input.VK_CONTROL, 0xBB])
        with self.assertRaises(ValueError):
            win32_input.resolve_key_vks(["NonExistentSuperKey"])

    def test_scale_rgb_and_screen_signature_diff(self):
        w, h = 160, 90
        rgb = bytearray(_solid_rgb(w, h, (255, 255, 255)))
        scaled, sw, sh = scale_rgb_to_max_dim(bytes(rgb), w, h, max_dim=80)
        self.assertEqual((sw, sh), (80, 45))
        self.assertEqual(len(scaled), 80 * 45 * 3)

        sig1 = compute_screen_signature(bytes(rgb), w, h)
        self.assertEqual(compute_signature_diff_pct(sig1, sig1), 0.0)

        changed = bytearray(rgb)
        for y in range(20, 70):
            for x in range(30, 130):
                idx = (y * w + x) * 3
                changed[idx : idx + 3] = b"\x00\x00\x00"
        sig2 = compute_screen_signature(bytes(changed), w, h)
        self.assertGreater(compute_signature_diff_pct(sig1, sig2), 10.0)


class TestUiaWalkerAndSafetyGuard(unittest.TestCase):
    def test_observe_window_uia_tree_uses_bfs_budget_and_handles_timeout(self):
        sample = {
            "elements": [
                {
                    "name": "Tìm kiếm",
                    "automationId": "searchBox",
                    "controlType": "Edit",
                    "isPassword": False,
                    "hasFocus": True,
                    "valueHint": "",
                    "left": 100,
                    "top": 50,
                    "width": 300,
                    "height": 32,
                    "cx": 250,
                    "cy": 66,
                }
            ],
            "screen_text": "Kết quả tìm kiếm\n[REDACTED_PASSWORD]",
            "truncated": False,
            "elapsed_ms": 42,
        }
        fake_res = mock.MagicMock(returncode=0, stdout=json.dumps(sample))
        with mock.patch("core.uia_helper.subprocess.run", return_value=fake_res) as mock_run:
            out = uia_helper.observe_window_uia_tree(99999)
        self.assertEqual(len(out["elements"]), 1)
        self.assertIn("[REDACTED_PASSWORD]", out["screen_text"])
        ps_cmd = mock_run.call_args[0][0][-1]
        self.assertIn("ControlViewWalker", ps_cmd)
        self.assertIn("Stopwatch", ps_cmd)
        self.assertIn("IsPassword", ps_cmd)

        with mock.patch(
            "core.uia_helper.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="powershell", timeout=6),
        ):
            timed_out = uia_helper.observe_window_uia_tree(99999, timeout_s=6.0)
        self.assertEqual(timed_out["elements"], [])
        self.assertTrue(timed_out["truncated"])

    def test_safety_guard_policies(self):
        guard = SafetyGuard()

        # Luon chan dien password
        res_pwd = guard.evaluate_action(
            {"action": "INPUT_TEXT", "text": "secret123", "targetId": 1},
            policy_mode="ide_copilot_auto",
            target_element={"name": "Password", "isPassword": True},
        )
        self.assertEqual(res_pwd["decision"], "block")

        # Lenh xoa nguy hiem bat buoc xac nhan ke ca trong ide_copilot_auto
        res_rm = guard.evaluate_action(
            {"action": "RUN_COMMAND", "command": "rm -rf /tmp/data"},
            policy_mode="ide_copilot_auto",
        )
        self.assertEqual(res_rm["decision"], "confirm")

        # Lenh test an toan duoc tu duyet trong ide_copilot_auto nhung hoi o safe_confirm
        res_test_ide = guard.evaluate_action(
            {"action": "RUN_COMMAND", "command": "python -m unittest"},
            policy_mode="ide_copilot_auto",
        )
        self.assertEqual(res_test_ide["decision"], "allow")

        res_test_safe = guard.evaluate_action(
            {"action": "RUN_COMMAND", "command": "python -m unittest"},
            policy_mode="safe_confirm",
        )
        self.assertEqual(res_test_safe["decision"], "confirm")

        # Nut Run trong IDE duoc tu bam o ide_copilot_auto ngay ca khi requiresConfirmation=True
        res_ide_btn = guard.evaluate_action(
            {"action": "TAP_OR_CLICK", "targetId": 2, "requiresConfirmation": True},
            policy_mode="ide_copilot_auto",
            target_element={"name": "Run App"},
        )
        self.assertEqual(res_ide_btn["decision"], "allow")

        # Dry run khong thuc thi
        res_dry = guard.evaluate_action(
            {"action": "TAP_OR_CLICK", "x": 100, "y": 100},
            policy_mode="dry_run",
        )
        self.assertEqual(res_dry["decision"], "dry_run")

        # Chan WRITE_FILE duong dan tuong doi (khong tu tao thu muc ma ben trong app folder)
        res_rel = guard.evaluate_action(
            {"action": "WRITE_FILE", "path": "testN8n/snake_game.py", "text": "print(1)"},
            policy_mode="ide_copilot_auto",
            active_window_title="snake_game.py - test N8n - Visual Studio Code",
        )
        self.assertEqual(res_rel["decision"], "block")
        self.assertIn("tương đối", res_rel["reason"])

        with tempfile.TemporaryDirectory() as tmp:
            abs_file = os.path.join(tmp, "game.py")
            res_abs = guard.evaluate_action(
                {"action": "WRITE_FILE", "path": abs_file, "text": "print(1)"},
                policy_mode="ide_copilot_auto",
                active_window_title="game.py - Visual Studio Code",
            )
            self.assertEqual(res_abs["decision"], "allow")


class TestDesktopAdapterAndOsTools(unittest.TestCase):
    def test_priority_buckets_and_coordinate_projection(self):
        bounds = (1920, 0, 1001, 501)
        self.assertEqual(norm_to_screen(500, 500, bounds), (1920 + 500, 250))

        raw = [
            {"controlType": "ListItem", "name": "Item 1", "left": 1950, "top": 10, "width": 80, "height": 20},
            {"controlType": "Button", "name": "Submit", "left": 1950, "top": 120, "width": 80, "height": 30},
            {"controlType": "Edit", "name": "Search", "hasFocus": True, "left": 1950, "top": 200, "width": 200, "height": 30},
            {"controlType": "Button", "name": "Offscreen", "left": 50, "top": 50, "width": 50, "height": 20},
        ]
        ranked = rank_and_index_uia_elements(raw, bounds, max_items=10)
        self.assertEqual(len(ranked), 3)  # Bo qua phan tu ngoai man hinh ben trai
        self.assertEqual([e["name"] for e in ranked], ["Search", "Submit", "Item 1"])
        self.assertEqual([e["id"] for e in ranked], [1, 2, 3])
        prompt_str = format_ui_elements_prompt(ranked)
        self.assertIn('[1] <Edit state="focused"', prompt_str)

    def test_os_tools_file_roundtrip_and_http_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "note.txt")
            msg = os_tools.write_text_file(fpath, "Xin chào Multi-Agent")
            self.assertIn("Đã lưu file", msg)
            content = os_tools.read_text_file(fpath)
            self.assertEqual(content, "Xin chào Multi-Agent")
            listing = os_tools.list_directory(tmp)
            self.assertIn("note.txt", listing)

        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = b"<html><body><script>evil()</script><h1>Tin AI</h1><p>Tom tat hay.</p></body></html>"
        fake_resp.__enter__.return_value = fake_resp
        with mock.patch("core.os_tools.urllib.request.urlopen", return_value=fake_resp):
            txt = os_tools.http_fetch_text("https://example.com")
        self.assertIn("Tin AI", txt)
        self.assertNotIn("evil()", txt)

    def test_executor_resolves_target_id_and_fallback_coords(self):
        executor = DesktopActionExecutor()
        obs = {
            "monitor_bounds": (0, 0, 1001, 1001),
            "elements_by_id": {
                7: {"id": 7, "name": "SearchBtn", "controlType": "Button", "cx": 333, "cy": 444}
            },
        }
        with mock.patch("core.desktop_adapter.win32_input.click_at") as mock_click:
            res1 = executor.execute_action({"action": "TAP_OR_CLICK", "targetId": 7}, obs)
            mock_click.assert_called_with(333, 444)
            self.assertTrue(res1["early_break"])

            res2 = executor.execute_action({"action": "TAP_OR_CLICK", "x": 500, "y": 250}, obs)
            mock_click.assert_called_with(500, 250)
            self.assertTrue(res2["early_break"])

    def test_win32_children_fallback_extracts_controls_and_redacts_password(self):
        fake_children = [
            {"hwnd": 101, "title": "SaveBtn", "class": "WindowsForms10.BUTTON.app", "rect": (10, 10, 90, 40)},
            {"hwnd": 102, "title": "Secret99", "class": "WindowsForms10.EDIT.app", "rect": (10, 50, 150, 75)},
            {"hwnd": 103, "title": "HelloBox", "class": "WindowsForms10.EDIT.app", "rect": (10, 85, 150, 110)},
        ]
        with mock.patch("core.desktop_adapter.win32_input.find_child_windows", return_value=fake_children), \
             mock.patch("core.desktop_adapter._is_win32_password_edit", side_effect=lambda h: h == 102):
            elems, txt = _win32_children_fallback(999)

        self.assertEqual(len(elems), 3)
        pwd_el = [e for e in elems if e["controlType"] == "Edit" and e["isPassword"]][0]
        self.assertEqual(pwd_el["name"], "[REDACTED_PASSWORD]")
        self.assertNotIn("Secret99", txt)
        self.assertIn("HelloBox", txt)


class TestGeneralMultiAgentOrchestrator(unittest.TestCase):
    def _mock_observer(self):
        obs = mock.MagicMock(spec=DesktopObserver)
        obs.observe.return_value = {
            "active_hwnd": 111,
            "active_title": "Google Chrome",
            "open_windows": [{"hwnd": 111, "title": "Google Chrome"}],
            "monitor_bounds": (0, 0, 1001, 1001),
            "elements": [],
            "elements_by_id": {},
            "screen_text": "Kết quả tìm kiếm AI Agent",
            "uia_elapsed_ms": 20,
            "signature": [(10, 10, 10)] * 576,
            "screenshot_path": None,
        }
        return obs

    def test_planner_and_react_multi_step_search_and_answer(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Tìm và giải thích thông tin",
                        "strategy": "hybrid",
                        "milestones": [
                            {"title": "Mở tìm kiếm", "verifyHint": "Thấy trang kết quả"},
                            {"title": "Đọc & Giải thích", "verifyHint": "Có tóm tắt tiếng Việt"},
                        ],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "Lấy nội dung trang web trước",
                        "done": False,
                        "currentMilestoneIndex": 0,
                        "completedMilestoneIndices": [],
                        "answer": "",
                        "finalReply": "",
                        "actions": [{"action": "HTTP_FETCH_TEXT", "target": "https://example.com"}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "Đã có thông tin, tổng hợp trả lời người dùng",
                        "done": True,
                        "currentMilestoneIndex": 1,
                        "completedMilestoneIndices": [0, 1],
                        "answer": "Multi-Agent AI là hệ thống nhiều tác nhân phối hợp.",
                        "finalReply": "Đã tìm kiếm và giải thích xong.",
                        "actions": [{"action": "FINISH"}],
                    }
                ),
                "model_used": "gemini-3.8-flash",
            },
        ]

        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        mock_executor.execute_action.return_value = {
            "ok": True,
            "detail": "Tải nội dung URL",
            "extracted_text": "Multi-Agent Systems coordinate specialized AI agents.",
            "early_break": False,
        }

        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
            executor=mock_executor,
        )
        answers = []
        milestones_updates = []
        res = orch.run(
            api_key="fake-key",
            user_goal="Tìm hiểu và giải thích Multi-Agent AI",
            policy_mode="safe_confirm",
            max_steps=5,
            on_answer=answers.append,
            on_milestones=lambda ms, idx, done: milestones_updates.append((len(ms), idx, set(done))),
        )

        self.assertTrue(res["ok"])
        self.assertEqual(res["steps_executed"], 2)
        self.assertIn("Multi-Agent AI", res["answer"])
        self.assertTrue(answers)
        self.assertEqual(milestones_updates[-1][2], {0, 1})

    def test_confirmation_gate_denies_dangerous_action(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Dọn thư mục",
                        "strategy": "tool_first",
                        "milestones": [{"title": "Xóa file", "verifyHint": "Xác nhận"}],
                        "safetyNotes": "Cần xác nhận",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "Chạy lệnh xóa",
                        "done": False,
                        "finalReply": "",
                        "actions": [{"action": "RUN_COMMAND", "command": "rm -rf ./temp"}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
        ]
        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
            executor=mock_executor,
        )
        logs = []
        res = orch.run(
            api_key="fake-key",
            user_goal="Xóa thư mục temp",
            policy_mode="safe_confirm",
            max_steps=3,
            log_fn=logs.append,
            confirm_fn=lambda reason, act: False,
        )
        self.assertTrue(res.get("cancelled"))
        self.assertFalse(mock_executor.execute_action.called)
        self.assertTrue(any("DENIED" in m or "SAFETY GATE" in m for m in logs))

    def test_stuck_detector_stops_repeated_ineffective_clicks(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Click test",
                        "strategy": "ui_first",
                        "milestones": [{"title": "Bấm nút", "verifyHint": "Đổi trang"}],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            }
        ] + [
            {
                "text": json.dumps(
                    {
                        "thought": "Thử bấm vào tọa độ 100,100",
                        "done": False,
                        "finalReply": "",
                        "actions": [{"action": "TAP_OR_CLICK", "x": 100, "y": 100}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            }
            for _ in range(5)
        ]

        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        mock_executor.execute_action.return_value = {
            "ok": True,
            "detail": "Click (100,100)",
            "early_break": True,
        }

        same_rgb = _solid_rgb(32, 18, (40, 40, 40))
        same_sig = compute_screen_signature(same_rgb, 32, 18)
        obs = self._mock_observer()
        obs.observe.return_value["signature"] = same_sig
        obs.observe.return_value["monitor_bounds"] = (0, 0, 32, 18)

        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=obs,
            executor=mock_executor,
        )
        with mock.patch("agents.general_orchestrator.win32_input.IS_WINDOWS", True), \
             mock.patch("agents.general_orchestrator.win32_input.is_key_pressed", return_value=False), \
             mock.patch("agents.general_orchestrator.win32_input.find_windows", return_value=[]), \
             mock.patch("agents.general_orchestrator.win32_input.capture_rect_rgb", return_value=same_rgb):
            res = orch.run(
                api_key="fake-key",
                user_goal="Bấm nút đổi trang",
                policy_mode="safe_confirm",
                max_steps=8,
            )

        self.assertTrue(res.get("stalled"))
        # Lan 1 reset (0), lan 2 -> 1, lan 3 -> 2, lan 4 -> 3 -> dung
        self.assertEqual(res["steps_executed"], 4)

    def test_zero_token_idle_monitor_waits_for_screen_change(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Theo dõi IDE",
                        "strategy": "ui_first",
                        "milestones": [{"title": "Đợi IDE xong", "verifyHint": "Thấy cửa sổ game"}],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "IDE đang tạo code, đợi màn hình thay đổi",
                        "done": False,
                        "finalReply": "",
                        "actions": [{"action": "WAIT", "waitForChange": True, "waitMs": 5000}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "Màn hình đã cập nhật, hoàn tất",
                        "done": True,
                        "answer": "Game đã chạy.",
                        "finalReply": "Hoàn thành.",
                        "actions": [{"action": "FINISH"}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
        ]

        base_rgb = _solid_rgb(32, 18, (20, 20, 20))
        changed_rgb = _solid_rgb(32, 18, (240, 240, 240))
        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
        )
        logs = []
        with mock.patch("agents.general_orchestrator.win32_input.IS_WINDOWS", True), \
             mock.patch("agents.general_orchestrator.win32_input.is_key_pressed", return_value=False), \
             mock.patch("agents.general_orchestrator.win32_input.find_windows", return_value=[]), \
             mock.patch("agents.general_orchestrator.win32_input.get_active_monitor_bounds", return_value=(0, 0, 32, 18)), \
             mock.patch("agents.general_orchestrator.win32_input.capture_rect_rgb", side_effect=[base_rgb, changed_rgb]), \
             mock.patch("agents.general_orchestrator.time.sleep"):
            res = orch.run(
                api_key="fake-key",
                user_goal="Chờ IDE build xong game",
                max_steps=4,
                log_fn=logs.append,
            )

        self.assertTrue(res["ok"])
        self.assertTrue(any("Zero-Token Watch" in m and "thay đổi" in m for m in logs))

    def test_dry_run_mode_never_executes_real_clicks(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Mô phỏng",
                        "strategy": "ui_first",
                        "milestones": [{"title": "Click nút", "verifyHint": "Xác nhận"}],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            {
                "text": json.dumps(
                    {
                        "thought": "Dự kiến bấm vào tọa độ 300,400",
                        "done": False,
                        "finalReply": "Dự kiến bấm nút.",
                        "actions": [{"action": "TAP_OR_CLICK", "x": 300, "y": 400}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
        ]
        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
            executor=mock_executor,
        )
        logs = []
        res = orch.run(
            api_key="fake-key",
            user_goal="Thử bấm nút",
            policy_mode="dry_run",
            max_steps=5,
            log_fn=logs.append,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res.get("dry_run"))
        self.assertFalse(mock_executor.execute_action.called)
        self.assertTrue(any("DRY-RUN" in m for m in logs))

    def test_anti_repeat_write_file_blocks_duplicate_writes_and_emits_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            abs_target = os.path.join(tmp, "snake_game.py")
            mock_gemini = mock.MagicMock()
            mock_gemini.generate.side_effect = [
                {
                    "text": json.dumps(
                        {
                            "summary": "Ghi va chay code",
                            "strategy": "hybrid",
                            "milestones": [{"title": "Viet code", "verifyHint": "Luu file"}],
                            "safetyNotes": "",
                        }
                    ),
                    "model_used": "gemini-3.5-flash-lite",
                },
                {
                    "text": json.dumps(
                        {
                            "thought": "Ghi file lan 1",
                            "done": False,
                            "finalReply": "",
                            "actions": [{"action": "WRITE_FILE", "path": abs_target, "text": "print('v1')"}],
                        }
                    ),
                    "model_used": "gemini-3.5-flash-lite",
                },
                {
                    "text": json.dumps(
                        {
                            "thought": "Model nhe dinh ghi de lap lai cung file",
                            "done": False,
                            "finalReply": "",
                            "actions": [{"action": "WRITE_FILE", "path": abs_target, "text": "print('v2')"}],
                        }
                    ),
                    "model_used": "gemini-3.5-flash-lite",
                },
                {
                    "text": json.dumps(
                        {
                            "thought": "Da hieu canh bao anti-repeat, chuyen sang ket thuc",
                            "done": True,
                            "answer": "Da luu file thanh cong 1 lan.",
                            "finalReply": "Hoan tat.",
                            "actions": [{"action": "FINISH"}],
                        }
                    ),
                    "model_used": "gemini-3.6-flash",
                },
                {
                    "text": json.dumps(
                        {
                            "verified": True,
                            "confidence": 95,
                            "missingEvidence": "",
                            "nextHint": "",
                        }
                    ),
                    "model_used": "gemini-4-hydrogen",
                },
            ]

            orch = GeneralTaskOrchestrator(
                gemini_client=mock_gemini,
                observer=self._mock_observer(),
            )
            statuses = []
            logs = []
            res = orch.run(
                api_key="fake-key",
                user_goal="Viet game",
                policy_mode="ide_copilot_auto",
                max_steps=5,
                log_fn=logs.append,
                on_status=statuses.append,
            )

            self.assertTrue(res["ok"])
            self.assertTrue(res.get("verified"))
            self.assertEqual(res["steps_executed"], 3)
            with open(abs_target, "r", encoding="utf-8") as f:
                # Ghi lap lan 2 phai bi chan, giu nguyen ban v1
                self.assertEqual(f.read(), "print('v1')")
            self.assertTrue(any("ANTI-REPEAT" in m for m in logs))
            phases = [s["phase"] for s in statuses]
            self.assertIn("PLAN", phases)
            self.assertIn("THINK", phases)
            self.assertIn("ACT", phases)
            self.assertIn("VERIFY", phases)
            self.assertIn("DONE", phases)

    def test_floating_progress_hud_lifecycle(self):
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            hud = FloatingProgressHUD(root)
            hud.show(title="TestHUD")
            root.update()
            hud.update_status(
                {
                    "phase": "THINK",
                    "step": 2,
                    "max_steps": 10,
                    "model": "gemini-3.6-flash",
                    "milestone": "[1/2] Tim kiem",
                    "detail": "Dang phan tich...",
                }
            )
            root.update()
            self.assertTrue(hud._visible)
            hud.hide()
            root.update()
            self.assertFalse(hud._visible)
        finally:
            root.destroy()

    def test_parse_target_time_and_current_time_prompt_injection(self):
        now = datetime(2026, 12, 1, 20, 14, 10)
        p_wait = parse_target_time("20:17", now=now)
        self.assertEqual(p_wait["status"], "wait")
        self.assertEqual(int(p_wait["wait_seconds"]), 170)

        p_ready = parse_target_time("20:17", now=datetime(2026, 12, 1, 20, 17, 25))
        self.assertEqual(p_ready["status"], "ready")

        p_passed = parse_target_time("20:17", now=datetime(2026, 12, 1, 20, 23, 0))
        self.assertEqual(p_passed["status"], "passed")

        p_overnight = parse_target_time("00:05", now=datetime(2026, 12, 1, 23, 55, 0))
        self.assertEqual(p_overnight["status"], "wait")
        self.assertEqual(int(p_overnight["wait_seconds"]), 600)

        p_bad = parse_target_time("khong_phai_gio", now=now)
        self.assertEqual(p_bad["status"], "invalid")

        mock_gemini = mock.MagicMock()
        mock_gemini.generate.return_value = {
            "text": json.dumps(
                {
                    "thought": "Cho toi gio",
                    "done": False,
                    "finalReply": "",
                    "actions": [{"action": "WAIT_UNTIL", "targetTime": "20:17"}],
                }
            ),
            "model_used": "gemini-4-hydrogen",
        }
        react = GeneralReActAgent(mock_gemini)
        out = react.decide_next(
            api_key="fake-key",
            user_goal="Gui tin luc 20:17",
            policy_mode="safe_confirm",
            step=1,
            max_steps=5,
            milestones=[{"title": "Gui", "verifyHint": "Thay tin"}],
            completed_milestones=set(),
            history_lines=[],
            observation={"open_windows": [], "elements": [], "screen_text": "", "active_title": "Zalo"},
            current_time_str="2026-12-01 20:14:10",
        )
        self.assertEqual(out["decision"]["actions"][0]["targetTime"], "20:17")
        user_prompt_sent = mock_gemini.generate.call_args[1]["user_prompt"]
        self.assertIn("<CURRENT_TIME>2026-12-01 20:14:10</CURRENT_TIME>", user_prompt_sent)

    def test_wait_until_and_verification_gate_rejects_fake_finish_then_recovers(self):
        # Mo phong dung bai Zalo gui 'like' luc 20:17:
        # Buoc 1: WAIT_UNTIL(20:17) tu 20:16:58 -> ngu 0-token doi den 20:17:00
        # Buoc 2: AI bam nham menu chup man hinh & ao giac bao FINISH -> Agent 5 Verifier TU CHOI!
        # Buoc 3: AI doc goi y sua, go 'like' + Enter + FINISH -> Agent 5 Verifier xac nhan DAT!
        clock_seq = [
            datetime(2026, 12, 1, 20, 16, 55),  # planner
            datetime(2026, 12, 1, 20, 16, 57),  # step 1 think
            datetime(2026, 12, 1, 20, 16, 58),  # parse_target_time
            datetime(2026, 12, 1, 20, 16, 59),  # while loop check 1
            datetime(2026, 12, 1, 20, 17, 0),   # while loop wake!
            datetime(2026, 12, 1, 20, 17, 1),   # step 2 think
            datetime(2026, 12, 1, 20, 17, 2),   # verifier 1
            datetime(2026, 12, 1, 20, 17, 3),   # step 3 think
            datetime(2026, 12, 1, 20, 17, 4),   # verifier 2
        ]
        clock_idx = {"i": 0}

        def fake_now():
            idx = min(clock_idx["i"], len(clock_seq) - 1)
            clock_idx["i"] += 1
            return clock_seq[idx]

        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            # 1. Planner
            {
                "text": json.dumps(
                    {
                        "summary": "Cho 20:17 va gui like",
                        "strategy": "ui_first",
                        "milestones": [{"title": "Cho va gui like", "verifyHint": "Thay tin like"}],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            # 2. Step 1 ReAct -> WAIT_UNTIL 20:17
            {
                "text": json.dumps(
                    {
                        "thought": "Chua toi 20:17, cho dung gio",
                        "done": False,
                        "finalReply": "",
                        "actions": [{"action": "WAIT_UNTIL", "targetTime": "20:17"}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            # 3. Step 2 ReAct -> bam nham menu & bao FINISH som
            {
                "text": json.dumps(
                    {
                        "thought": "Da bam nut gui",
                        "done": True,
                        "finalReply": "Da gui tin nhan like.",
                        "actions": [{"action": "TAP_OR_CLICK", "x": 395, "y": 925}],
                    }
                ),
                "model_used": "gemini-3.5-flash-lite",
            },
            # 4. Verifier #1 -> REJECT!
            {
                "text": json.dumps(
                    {
                        "verified": False,
                        "confidence": 92,
                        "missingEvidence": "Đang mở menu Chụp kèm cửa sổ Zalo, chưa gửi tin 'like'.",
                        "nextHint": "Bấm Esc đóng menu rồi gõ 'like' vào ô nhập dưới cùng y=965 và Enter.",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
            # 5. Step 3 ReAct -> sua theo goi y Verifier & FINISH
            {
                "text": json.dumps(
                    {
                        "thought": "Dong menu va gui dung tin like vao o nhap",
                        "done": True,
                        "finalReply": "Da gui like thanh cong luc 20:17.",
                        "actions": [{"action": "INPUT_TEXT", "x": 500, "y": 965, "text": "like", "submit": True}],
                    }
                ),
                "model_used": "gemini-3.6-flash",
            },
            # 6. Verifier #2 -> PASS!
            {
                "text": json.dumps(
                    {
                        "verified": True,
                        "confidence": 98,
                        "missingEvidence": "",
                        "nextHint": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            },
        ]

        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        mock_executor.execute_action.return_value = {
            "ok": True,
            "detail": "Thao tac UI thanh cong",
            "early_break": True,
        }

        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
            executor=mock_executor,
            now_fn=fake_now,
        )
        logs = []
        with mock.patch("agents.general_orchestrator.time.sleep"):
            res = orch.run(
                api_key="fake-key",
                user_goal="Vao Zalo gui tin nhan like vao luc 20:17",
                policy_mode="safe_confirm",
                max_steps=6,
                log_fn=logs.append,
            )

        self.assertTrue(res["ok"])
        self.assertTrue(res.get("verified"))
        self.assertEqual(res["steps_executed"], 3)
        self.assertTrue(any("WAIT_UNTIL" in m and "20:17" in m for m in logs))
        self.assertTrue(any("CHƯA ĐẠT" in m for m in logs))
        self.assertTrue(any("ĐẠT" in m for m in logs))
        # Kiem tra buoc 3 co goi y tu Verifier trong prompt
        step3_prompt = mock_gemini.generate.call_args_list[4][1]["user_prompt"]
        self.assertIn("Chụp kèm cửa sổ Zalo", step3_prompt)

    def test_verification_gate_stops_after_3_false_finish_rejections(self):
        mock_gemini = mock.MagicMock()
        mock_gemini.generate.side_effect = [
            {
                "text": json.dumps(
                    {
                        "summary": "Gui tin",
                        "strategy": "ui_first",
                        "milestones": [{"title": "Gui", "verifyHint": "Thay tin"}],
                        "safetyNotes": "",
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            }
        ] + sum(
            [
                [
                    {
                        "text": json.dumps(
                            {
                                "thought": "Toi da gui xong",
                                "done": True,
                                "finalReply": "Xong",
                                "actions": [{"action": "TAP_OR_CLICK", "x": 100, "y": 100}],
                            }
                        ),
                        "model_used": "gemini-3.5-flash-lite",
                    },
                    {
                        "text": json.dumps(
                            {
                                "verified": False,
                                "confidence": 95,
                                "missingEvidence": "Chua thay tin nhan duoc gui",
                                "nextHint": "Bam dung o chat",
                            }
                        ),
                        "model_used": "gemini-4-hydrogen",
                    },
                ]
                for _ in range(3)
            ],
            [],
        )

        mock_executor = mock.MagicMock(spec=DesktopActionExecutor)
        mock_executor.execute_action.return_value = {"ok": True, "detail": "Click", "early_break": True}
        orch = GeneralTaskOrchestrator(
            gemini_client=mock_gemini,
            observer=self._mock_observer(),
            executor=mock_executor,
        )
        res = orch.run(
            api_key="fake-key",
            user_goal="Gui tin nhan like",
            max_steps=8,
        )
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("verification_failed"))
        self.assertFalse(res.get("verified"))
        self.assertEqual(res["steps_executed"], 3)


if __name__ == "__main__":
    unittest.main()

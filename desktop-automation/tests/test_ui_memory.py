import json
import os
import sys
import tempfile
import unittest
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from agents.react_agent import GeneralReActAgent
from core.desktop_adapter import DesktopActionExecutor
from core.image_utils import encode_rgb_to_png, render_som_boxes_rgb
from core.ui_memory import (
    UIMemoryStore,
    _crop_rgb_patch,
    _find_best_patch_match,
    format_ui_memory_prompt,
)


def _draw_rect(buf: bytearray, w: int, h: int, x1: int, y1: int, x2: int, y2: int, rgb: tuple[int, int, int]):
    for y in range(max(0, y1), min(h, y2)):
        for x in range(max(0, x1), min(w, x2)):
            idx = (y * w + x) * 3
            buf[idx : idx + 3] = bytes(rgb)


class TestVisualUIMemory(unittest.TestCase):
    def test_scale_aware_template_matching_finds_shifted_and_scaled_icon(self):
        # Anh mau 200x160 voi nut cam dac trung + vien xanh
        rw, rh = 200, 160
        ref_buf = bytearray([25, 30, 40] * (rw * rh))
        _draw_rect(ref_buf, rw, rh, 80, 110, 104, 130, (245, 158, 11))
        _draw_rect(ref_buf, rw, rh, 86, 115, 98, 125, (16, 185, 129))
        patch_rgb, pw, ph = _crop_rgb_patch(bytes(ref_buf), rw, rh, 92, 120, 24, 20)

        # Man hinh that lon gap doi (400x320) va nut bi dich them (+22px, -14px)
        sw, sh = 400, 320
        scr_buf = bytearray([25, 30, 40] * (sw * sh))
        # Vi tri goc x2 = 160..208, y2 = 220..260 -> dich (+22, -14) thanh 182..230, 206..246
        _draw_rect(scr_buf, sw, sh, 182, 206, 230, 246, (245, 158, 11))
        _draw_rect(scr_buf, sw, sh, 194, 216, 218, 236, (16, 185, 129))

        mx, my, conf = _find_best_patch_match(
            bytes(scr_buf),
            sw,
            sh,
            patch_rgb,
            pw,
            ph,
            exp_cx=184,
            exp_cy=240,
            scale_x=2.0,
            scale_y=2.0,
            search_radius=48,
        )
        # Tam thuc te cua nut la (206, 226)
        self.assertAlmostEqual(mx, 206, delta=2)
        self.assertAlmostEqual(my, 226, delta=2)
        self.assertGreaterEqual(conf, 85.0)

    def test_learn_match_prompt_and_executor_memory_id_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref_path = os.path.join(tmp, "zalo_sample.png")
            rw, rh = 300, 200
            ref_buf = bytearray([24, 28, 36] * (rw * rh))
            # Ve o chat co vien sang + cham placeholder o tam (nx ~ 500, ny ~ 920 -> x=150, y=184)
            _draw_rect(ref_buf, rw, rh, 90, 174, 210, 194, (220, 225, 235))
            _draw_rect(ref_buf, rw, rh, 142, 179, 158, 189, (30, 144, 255))
            # Ve nut icon [Z] don sac phang phia tren (kiem tra ca fallback khong truot)
            _draw_rect(ref_buf, rw, rh, 110, 150, 130, 170, (239, 68, 68))
            with open(ref_path, "wb") as f:
                f.write(encode_rgb_to_png(bytes(ref_buf), rw, rh))

            mock_gemini = mock.MagicMock()
            mock_gemini.generate.return_value = {
                "text": json.dumps(
                    {
                        "appName": "Zalo PC",
                        "layoutSummary": "Danh sách chat bên trái, khung chat bên phải",
                        "elements": [
                            {
                                "key": "chat_input",
                                "label": "Ô nhập tin nhắn Zalo",
                                "role": "input",
                                "bbox": [300, 870, 700, 970],
                                "hint": "Gõ tin nhắn rồi Enter",
                            },
                            {
                                "key": "screenshot_menu_btn",
                                "label": "Nút [Z] Chụp kèm cửa sổ Zalo",
                                "role": "avoid_warning",
                                "bbox": [366, 750, 433, 850],
                                "hint": "KHÔNG bấm khi chỉ cần gửi text",
                            },
                        ],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            }

            store = UIMemoryStore(
                atlas_path=os.path.join(tmp, "ui_atlas.json"),
                patches_dir=os.path.join(tmp, "patches"),
                gemini_client=mock_gemini,
            )
            learned = store.learn_from_reference_image(
                api_key="fake-key",
                image_path=ref_path,
                window_keyword="Zalo",
            )
            self.assertEqual(learned["elements_count"], 2)
            self.assertEqual(len(store.list_profiles()), 1)

            # Tao anh man hinh that 600x400 voi cua so Zalo chiem (100, 50, 400, 250) -> 300x200
            mw, mh = 600, 400
            mon_buf = bytearray([10, 10, 10] * (mw * mh))
            # Dat cua so Zalo tai (100, 50), dich o chat +10px de test template match
            _draw_rect(mon_buf, mw, mh, 190 + 10, 50 + 174, 310 + 10, 50 + 194, (220, 225, 235))
            _draw_rect(mon_buf, mw, mh, 242 + 10, 50 + 179, 258 + 10, 50 + 189, (30, 144, 255))
            _draw_rect(mon_buf, mw, mh, 210, 50 + 150, 230, 50 + 170, (239, 68, 68))

            matched = store.match_window(
                active_title="Zalo - Trọng Vy",
                window_rect=(100, 50, 400, 250),
                monitor_rgb=bytes(mon_buf),
                monitor_bounds=(0, 0, mw, mh),
            )
            self.assertIsNotNone(matched)
            self.assertEqual(len(matched["elements"]), 2)
            chat_el = matched["elements"][0]
            self.assertEqual(chat_el["id"], "M1")
            self.assertEqual(chat_el["match_method"], "template")
            # Tam o chat goc 100+150=250 + dich 10px = 260
            self.assertAlmostEqual(chat_el["cx"], 260, delta=3)
            warn_el = matched["elements"][1]
            # Vung don sac phang khong bi truot ngau nhien ma giu window_norm chuan
            self.assertEqual(warn_el["match_method"], "window_norm")
            self.assertAlmostEqual(warn_el["cx"], 219, delta=1)
            self.assertAlmostEqual(warn_el["cy"], 209, delta=1)

            mem_prompt = format_ui_memory_prompt(matched["appName"], matched["elements"])
            self.assertIn("[M1]", mem_prompt)
            self.assertIn("TRÁNH BẤM NHẦM", mem_prompt)

            # Kiem tra ve khung SoM [M1] khong loi voi glyph 'M'
            som_out = render_som_boxes_rgb(bytes(mon_buf), mw, mh, [chat_el])
            self.assertEqual(len(som_out), len(mon_buf))

            # Kiem tra GeneralReActAgent nhan <UI_MEMORY_ATLAS> va ActionExecutor click dung memoryId
            mock_gemini.generate.return_value = {
                "text": json.dumps(
                    {
                        "thought": "Dung [M1] tu bo nho giao dien",
                        "done": False,
                        "finalReply": "",
                        "actions": [{"action": "INPUT_TEXT", "memoryId": "M1", "text": "like", "submit": True}],
                    }
                ),
                "model_used": "gemini-4-hydrogen",
            }
            react = GeneralReActAgent(mock_gemini)
            dec = react.decide_next(
                api_key="fake-key",
                user_goal="Gui like",
                policy_mode="safe_confirm",
                step=1,
                max_steps=5,
                milestones=[{"title": "Gui", "verifyHint": "Thay like"}],
                completed_milestones=set(),
                history_lines=[],
                observation={
                    "open_windows": [],
                    "elements": [],
                    "screen_text": "",
                    "active_title": "Zalo - Trọng Vy",
                    "ui_memory_app": matched["appName"],
                    "ui_memory_prompt": mem_prompt,
                },
            )
            sent_prompt = mock_gemini.generate.call_args[1]["user_prompt"]
            self.assertIn('<UI_MEMORY_ATLAS app="Zalo PC">', sent_prompt)
            act = dec["decision"]["actions"][0]
            self.assertEqual(act["memoryId"], "M1")

            executor = DesktopActionExecutor()
            obs_exec = {
                "monitor_bounds": (0, 0, mw, mh),
                "elements_by_id": {},
                "memory_by_id": {m["id"]: m for m in matched["elements"]},
            }
            with mock.patch("core.desktop_adapter.win32_input.click_at") as mock_click, \
                 mock.patch("core.desktop_adapter.win32_input.send_text_unicode"), \
                 mock.patch("core.desktop_adapter.win32_input.send_key_combo"):
                res_exec = executor.execute_action(act, obs_exec)
            mock_click.assert_called_with(chat_el["cx"], chat_el["cy"])
            self.assertIn("[M1]", res_exec["detail"])

            # Reload lai tu file ui_atlas.json va test delete
            reloaded = UIMemoryStore(
                atlas_path=os.path.join(tmp, "ui_atlas.json"),
                patches_dir=os.path.join(tmp, "patches"),
            )
            self.assertEqual(len(reloaded.list_profiles()), 1)
            self.assertTrue(reloaded.delete_profile(matched["profile_id"]))
            self.assertEqual(len(reloaded.list_profiles()), 0)


if __name__ == "__main__":
    unittest.main()

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from agents.general_orchestrator import GeneralTaskOrchestrator
from core.desktop_adapter import DesktopObserver
from core.gemini_client import (
    GEMINI_MODELS,
    GROQ_TEXT_MODELS,
    GROQ_VISION_MODELS,
    GeminiClientError,
    GeminiFallbackClient,
)
from core.image_utils import encode_rgb_to_jpeg_bytes, load_image_as_rgb, save_rgb_image


class FakeHttpResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_http_error(code: int, message: str, url: str = "https://example.com", retry_after: str | None = None):
    headers = {}
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    body = json.dumps({"error": {"message": message}}).encode("utf-8")
    return urllib.error.HTTPError(url, code, message, headers, io.BytesIO(body))


class TestJpegCompression(unittest.TestCase):
    def test_encode_and_save_jpeg_roundtrip(self):
        w, h = 96, 64
        rgb = bytearray(w * h * 3)
        for y in range(h):
            for x in range(w):
                idx = (y * w + x) * 3
                rgb[idx] = (x * 3) % 256
                rgb[idx + 1] = (y * 4) % 256
                rgb[idx + 2] = 180

        data, mime = encode_rgb_to_jpeg_bytes(bytes(rgb), w, h, quality=78)
        if sys.platform == "win32":
            self.assertEqual(mime, "image/jpeg")
            self.assertTrue(data.startswith(b"\xff\xd8"))
        else:
            self.assertEqual(mime, "image/png")

        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "shot.jpg")
            actual_path = save_rgb_image(bytes(rgb), w, h, dst, quality=78)
            self.assertTrue(os.path.isfile(actual_path))
            dec_rgb, dec_w, dec_h = load_image_as_rgb(actual_path, max_dim=400)
            self.assertEqual((dec_w, dec_h), (w, h))
            self.assertEqual(len(dec_rgb), w * h * 3)


class TestMultiProviderRouter(unittest.TestCase):
    def test_text_fast_prefers_groq_strips_think_and_falls_back_to_gemini(self):
        calls = []

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            body = json.loads(req.data.decode("utf-8"))
            hdrs = {k.lower(): v for k, v in req.header_items()}
            calls.append((url, body, hdrs))
            if "api.groq.com" in url:
                return FakeHttpResponse(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": "<think>suy nghi noi bo</think>\n{\"ok\": true}"
                                }
                            }
                        ]
                    }
                )
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})

        client = GeminiFallbackClient(
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _s: None,
            groq_api_key="gsk-test",
        )
        res = client.generate(
            api_key="gem-test",
            user_prompt="Lập kế hoạch",
            system_prompt="Plan agent",
            response_schema={"type": "object"},
            task_tier="text_fast",
        )
        self.assertEqual(res["provider"], "groq")
        self.assertEqual(res["model_used"], f"groq:{GROQ_TEXT_MODELS[0]}")
        self.assertEqual(res["text"], '{"ok": true}')
        self.assertEqual(len(calls), 1)
        self.assertIn("api.groq.com", calls[0][0])
        self.assertEqual(calls[0][1]["response_format"], {"type": "json_object"})
        self.assertEqual(calls[0][1]["max_completion_tokens"], 3072)
        self.assertEqual(calls[0][1]["reasoning_effort"], "low")
        self.assertEqual(calls[0][2].get("user-agent"), "DesktopStudio/2.0")
        self.assertEqual(calls[0][2].get("accept"), "application/json")
        self.assertIn("JSON", calls[0][1]["messages"][0]["content"])

        # Neu tat ca model Groq deu bi 429 thi roi ve Gemini Flash Lite
        called_urls = []

        def fake_groq_exhausted(req, timeout=30):
            url = req.full_url
            called_urls.append(url)
            if "api.groq.com" in url:
                raise make_http_error(429, "Rate limit reached per day (RPD)", url)
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "fallback_ok"}]}}]})

        client2 = GeminiFallbackClient(
            urlopen_fn=fake_groq_exhausted,
            sleep_fn=lambda _s: None,
            groq_api_key="gsk-test",
            max_rate_limit_retries=0,
        )
        res2 = client2.generate(
            api_key="gem-test",
            user_prompt="Hello",
            task_tier="text_fast",
        )
        self.assertEqual(res2["provider"], "gemini")
        self.assertEqual(res2["model_used"], "gemini-3.5-flash-lite")
        self.assertTrue(any("api.groq.com" in u for u in called_urls))
        self.assertTrue(any("gemini-3.5-flash-lite" in u for u in called_urls))

    def test_vision_standard_routes_flash_lite_then_groq_qwen_vision_and_distinguishes_rpd_cooldown(self):
        fake_now = [1000.0]
        called = []

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            body = json.loads(req.data.decode("utf-8"))
            if "api.groq.com" in url:
                called.append(("groq", body["model"], body))
                return FakeHttpResponse({"choices": [{"message": {"content": "vision_groq_ok"}}]})
            model_name = url.split("/models/")[1].split(":")[0]
            called.append(("gemini", model_name, body))
            if model_name == "gemini-3.5-flash-lite":
                raise make_http_error(429, "You exceeded your daily quota RPD", url)
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "gemini_ok"}]}}]})

        client = GeminiFallbackClient(
            cooldown_s=40.0,
            urlopen_fn=fake_urlopen,
            now_fn=lambda: fake_now[0],
            sleep_fn=lambda _s: None,
            groq_api_key="gsk-vision",
            max_rate_limit_retries=0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            img_path = os.path.join(tmp, "screen.jpg")
            rgb = bytes([120, 140, 160] * (32 * 24))
            actual = save_rgb_image(rgb, 32, 24, img_path, quality=75)
            res1 = client.generate(
                api_key="gem-test",
                user_prompt="Nhìn ảnh này",
                image_paths=[actual],
                task_tier="vision_standard",
            )
            self.assertEqual(res1["provider"], "groq")
            self.assertEqual(res1["model_used"], f"groq:{GROQ_VISION_MODELS[0]}")
            self.assertEqual([c[:2] for c in called], [("gemini", "gemini-3.5-flash-lite"), ("groq", GROQ_VISION_MODELS[0])])
            groq_user_parts = called[1][2]["messages"][-1]["content"]
            self.assertTrue(any(p.get("type") == "image_url" for p in groq_user_parts))

            # Sau 100s (> 40s RPM cooldown nhung < 600s RPD cooldown), Flash Lite van phai bi bo qua
            fake_now[0] += 100.0
            called.clear()
            res2 = client.generate(
                api_key="gem-test",
                user_prompt="Nhìn ảnh lần 2",
                image_paths=[actual],
                task_tier="vision_standard",
            )
            self.assertEqual(res2["model_used"], f"groq:{GROQ_VISION_MODELS[0]}")
            self.assertEqual([c[:2] for c in called], [("groq", GROQ_VISION_MODELS[0])])

    def test_15_rpm_pacing_and_auto_wait_retry_on_429_and_error_detail(self):
        fake_now = [5000.0]
        sleeps = []
        statuses = []
        attempt_count = [0]

        def fake_sleep(dt):
            sleeps.append(dt)
            fake_now[0] += dt

        def fake_urlopen(req, timeout=30):
            attempt_count[0] += 1
            if attempt_count[0] <= 3:
                raise make_http_error(429, "Rate limit per minute exceeded", req.full_url, retry_after="9")
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "recovered"}]}}]})

        client = GeminiFallbackClient(
            urlopen_fn=fake_urlopen,
            now_fn=lambda: fake_now[0],
            sleep_fn=fake_sleep,
            max_rate_limit_retries=1,
        )
        # Dien san 13 call trong 60s cho gemini-3.5-flash-lite de kich hoat gian nhip 15 RPM
        client._call_timestamps[("gemini", "gemini-3.5-flash-lite")] = [fake_now[0] - 5.0 for _ in range(13)]
        res = client.generate(
            api_key="gem-test",
            user_prompt="Test pacing + 429 recovery",
            task_tier="text_fast",
            groq_api_key="",
            status_fn=statuses.append,
        )
        self.assertEqual(res["text"], "recovered")
        self.assertEqual(res["model_used"], "gemini-3.5-flash-lite")
        self.assertTrue(any("Giãn nhịp" in s for s in statuses))
        self.assertTrue(any("tự đợi hồi quota" in s for s in statuses))
        self.assertGreater(sum(sleeps), 20.0)

        # Khi tat ca model loi -> thong bao ALL_MODELS_FAILED phai in ro tung provider:model=reason
        def always_fail(req, timeout=30):
            raise make_http_error(503, "Service unavailable", req.full_url)

        client_fail = GeminiFallbackClient(
            urlopen_fn=always_fail,
            sleep_fn=lambda _s: None,
            groq_api_key="gsk-test",
            max_rate_limit_retries=0,
        )
        with self.assertRaises(GeminiClientError) as ctx:
            client_fail.generate(api_key="gem-test", user_prompt="fail", task_tier="text_fast")
        self.assertEqual(ctx.exception.code, "ALL_MODELS_FAILED")
        self.assertIn("groq:openai/gpt-oss-120b=HTTP_503", str(ctx.exception))
        self.assertIn("gemini:gemini-3.5-flash-lite=HTTP_503", str(ctx.exception))

    def test_lightweight_gemini_and_groq_connection_checks(self):
        hit_models = []

        def fake_urlopen(req, timeout=30):
            if "api.groq.com" in req.full_url:
                body = json.loads(req.data.decode("utf-8"))
                hit_models.append(("groq", body["model"]))
                return FakeHttpResponse({"choices": [{"message": {"content": "OK"}}]})
            model_name = req.full_url.split("/models/")[1].split(":")[0]
            hit_models.append(("gemini", model_name))
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

        client = GeminiFallbackClient(urlopen_fn=fake_urlopen, groq_api_key="gsk-saved")
        res_gem = client.test_connection("gem-key", lightweight=True)
        res_groq = client.test_groq_connection("gsk-saved")
        res_compat = client.test_connection("gem-key", lightweight=False)

        self.assertEqual(res_gem["model_used"], "gemini-3.5-flash-lite")
        self.assertEqual(res_groq["model_used"], f"groq:{GROQ_TEXT_MODELS[0]}")
        self.assertEqual(res_compat["model_used"], GEMINI_MODELS[0])
        self.assertEqual(
            hit_models,
            [
                ("gemini", "gemini-3.5-flash-lite"),
                ("groq", GROQ_TEXT_MODELS[0]),
                ("gemini", GEMINI_MODELS[0]),
            ],
        )

    def test_http_403_skips_auto_wait_shows_detail_and_checks_all_three_groq_models(self):
        sleeps = []

        def fake_403_urlopen(req, timeout=30):
            raise make_http_error(403, "error code: 1010", req.full_url)

        client_403 = GeminiFallbackClient(
            urlopen_fn=fake_403_urlopen,
            sleep_fn=sleeps.append,
            groq_api_key="gsk-test",
            max_rate_limit_retries=2,
        )
        with self.assertRaises(GeminiClientError) as ctx:
            client_403.generate(api_key="", user_prompt="ping", task_tier="text_fast")
        self.assertEqual(ctx.exception.code, "ALL_MODELS_FAILED")
        self.assertEqual(sleeps, [])  # 403 khong ngu Auto-Wait vo ich
        self.assertIn("HTTP_403:error code: 1010", str(ctx.exception))

        probed = []

        def fake_check_urlopen(req, timeout=30):
            body = json.loads(req.data.decode("utf-8"))
            probed.append(body["model"])
            return FakeHttpResponse({"choices": [{"message": {"content": "OK"}}]})

        client_ok = GeminiFallbackClient(urlopen_fn=fake_check_urlopen, groq_api_key="gsk-test")
        summary = client_ok.check_groq_models("gsk-test")
        self.assertEqual(summary["ok_count"], 3)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(probed, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"])


class _StubDeferredObserver:
    def __init__(self, modes: list[str]):
        self.modes = list(modes)
        self.idx = 0
        self.rendered_paths: list[str] = []

    def observe(self, exclude_hwnd=None, screenshot_path=None, defer_screenshot=False):
        mode = self.modes[min(self.idx, len(self.modes) - 1)]
        self.idx += 1
        base = {
            "active_hwnd": 0,
            "active_title": "Test Window",
            "open_windows": [{"hwnd": 0, "title": "Test Window"}],
            "monitor_bounds": (0, 0, 1001, 1001),
            "elements": [],
            "elements_by_id": {},
            "memory_elements": [],
            "memory_by_id": {},
            "ui_memory_app": "",
            "ui_memory_prompt": "",
            "screen_text": "Noi dung man hinh",
            "uia_elapsed_ms": 15,
            "signature": [(20, 20, 20)] * 576,
            "screenshot_path": None,
        }
        if mode == "uia_rich":
            elems = [
                {"id": 1, "controlType": "Edit", "name": "Search", "cx": 100, "cy": 100, "left": 50, "top": 80, "width": 100, "height": 40},
                {"id": 2, "controlType": "Button", "name": "Go", "cx": 220, "cy": 100, "cx2": 0, "left": 180, "top": 80, "width": 80, "height": 40},
                {"id": 3, "controlType": "Text", "name": "Header", "cx": 320, "cy": 100, "left": 280, "top": 80, "width": 80, "height": 40},
            ]
            base["elements"] = elems
            base["elements_by_id"] = {e["id"]: e for e in elems}
        elif mode == "atlas":
            mel = [{"id": "M1", "role": "button", "label": "Send", "key": "send", "left": 500, "top": 900, "width": 60, "height": 30, "cx": 530, "cy": 915}]
            base["ui_memory_app"] = "Zalo"
            base["memory_elements"] = mel
            base["memory_by_id"] = {"M1": mel[0]}

        if not defer_screenshot and screenshot_path:
            self.render_screenshot_for_observation(base, screenshot_path)
        return base

    def render_screenshot_for_observation(self, obs: dict, dst_path: str, quality: int = 78):
        self.rendered_paths.append(dst_path)
        rgb = bytes([40, 80, 120] * (24 * 24))
        actual = save_rgb_image(rgb, 24, 24, dst_path, quality=quality)
        obs["screenshot_path"] = actual
        return actual


class TestLazyVisionOrchestrator(unittest.TestCase):
    def test_lazy_vision_uses_text_fast_with_groq_only_and_switches_to_vision_on_read_screen_and_uia_zero(self):
        generate_calls = []
        mode_flag = {"read_screen_once": True}

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            body = json.loads(req.data.decode("utf-8"))
            is_groq = "api.groq.com" in url
            model_name = body["model"] if is_groq else url.split("/models/")[1].split(":")[0]
            if is_groq:
                msgs = body["messages"]
                last_content = msgs[-1]["content"]
                has_img = isinstance(last_content, list) and any(p.get("type") == "image_url" for p in last_content)
                prompt_text = last_content[0]["text"] if isinstance(last_content, list) else str(last_content)
            else:
                parts = body["contents"][0]["parts"]
                inline_parts = [p.get("inlineData") or p.get("inline_data") for p in parts if isinstance(p, dict) and ("inlineData" in p or "inline_data" in p)]
                has_img = bool(inline_parts)
                img_mime = inline_parts[0].get("mimeType") if inline_parts else ""
                prompt_text = parts[0].get("text", "")

            if is_groq:
                img_mime = ""
            generate_calls.append(
                {
                    "provider": "groq" if is_groq else "gemini",
                    "model": model_name,
                    "has_img": has_img,
                    "img_mime": img_mime,
                    "prompt": prompt_text,
                }
            )

            if len(generate_calls) == 1:
                payload = {
                    "summary": "Kế hoạch 2 bước",
                    "strategy": "uia_first",
                    "milestones": [{"title": "Đọc màn hình", "verifyHint": "Xong"}],
                }
            elif len(generate_calls) == 2 and mode_flag["read_screen_once"]:
                payload = {
                    "thought": "UIA đủ nhưng cần xem giao diện thực tế bằng READ_SCREEN.",
                    "currentMilestoneIndex": 0,
                    "completedMilestoneIndices": [],
                    "done": False,
                    "answer": "",
                    "finalReply": "",
                    "actions": [{"action": "READ_SCREEN", "note": "Cần đọc thêm hình ảnh"}],
                }
            else:
                payload = {
                    "thought": "Đã xử lý xong.",
                    "currentMilestoneIndex": 0,
                    "completedMilestoneIndices": [0],
                    "done": True,
                    "answer": "Hoàn tất tác vụ",
                    "finalReply": "Đã xong.",
                    "actions": [{"action": "FINISH"}],
                }

            txt = json.dumps(payload, ensure_ascii=False)
            if is_groq:
                return FakeHttpResponse({"choices": [{"message": {"content": txt}}]})
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": txt}]}}]})

        client = GeminiFallbackClient(
            urlopen_fn=fake_urlopen,
            sleep_fn=lambda _s: None,
            groq_api_key="gsk-only",
        )
        # Run 1: Buoc 1 UIA rich (Text-Only, khong ve anh) -> READ_SCREEN -> Buoc 2 Vision JPEG
        obs1 = _StubDeferredObserver(["uia_rich", "uia_rich"])
        orch1 = GeneralTaskOrchestrator(gemini_client=client, observer=obs1)
        res1 = orch1.run(
            api_key="",  # Chi dung Groq Key cung phai chay duoc!
            user_goal="Kiểm tra giao diện và báo kết quả",
            enable_verification=False,
            lazy_vision=True,
            max_steps=4,
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(len(obs1.rendered_paths), 1)
        self.assertTrue(obs1.rendered_paths[0].endswith(".jpg"))
        self.assertEqual([c["has_img"] for c in generate_calls], [False, False, True])
        self.assertIn("Text-Only", generate_calls[1]["prompt"])
        self.assertIn("Vision JPEG (Đang đính kèm", generate_calls[2]["prompt"])
        self.assertEqual(generate_calls[0]["model"], GROQ_TEXT_MODELS[0])
        self.assertEqual(generate_calls[1]["model"], GROQ_TEXT_MODELS[0])
        self.assertEqual(generate_calls[2]["model"], GROQ_VISION_MODELS[0])

        # Run 2: Atlas UI Memory giup Buoc 1 chay Text-Only (0 anh!) ngay ca khi UIA=0
        generate_calls.clear()
        mode_flag["read_screen_once"] = False
        obs2 = _StubDeferredObserver(["atlas"])
        orch2 = GeneralTaskOrchestrator(gemini_client=client, observer=obs2)
        res2 = orch2.run(api_key="", user_goal="Bấm nút theo Atlas", enable_verification=False, lazy_vision=True)
        self.assertTrue(res2["ok"])
        self.assertEqual(obs2.rendered_paths, [])
        self.assertEqual([c["has_img"] for c in generate_calls], [False, False])

        # Run 3: UIA=0 va chua hoc Atlas, co ca 2 key -> Planner dung Groq, Step 1 tu dong dung Gemini Flash Lite Vision JPEG
        generate_calls.clear()
        obs3 = _StubDeferredObserver(["uia_zero"])
        orch3 = GeneralTaskOrchestrator(gemini_client=client, observer=obs3)
        res3 = orch3.run(
            api_key="gem-test",
            user_goal="Gửi tin nhắn trên ứng dụng UIA=0",
            enable_verification=False,
            lazy_vision=True,
        )
        self.assertTrue(res3["ok"])
        self.assertEqual(len(obs3.rendered_paths), 1)
        self.assertEqual([c["has_img"] for c in generate_calls], [False, True])
        self.assertEqual(generate_calls[0]["provider"], "groq")
        self.assertEqual(generate_calls[1]["provider"], "gemini")
        self.assertEqual(generate_calls[1]["model"], "gemini-3.5-flash-lite")
        if sys.platform == "win32":
            self.assertEqual(generate_calls[1]["img_mime"], "image/jpeg")


if __name__ == "__main__":
    unittest.main()

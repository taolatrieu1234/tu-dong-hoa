import ctypes
import io
import json
import os
import struct
import sys
import tempfile
import unittest
import urllib.error

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from core import win32_input
from core.gemini_client import (
    GEMINI_MODELS,
    GeminiClientError,
    GeminiFallbackClient,
)
from core.icon_gen import generate_app_ico
from core.paint_adapter import (
    CanvasBox,
    build_circle_norm_points,
    build_polyline_screen_points,
    detect_white_canvas_box,
    interpolate_line,
)


class FakeHttpResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestWin32AndIcon(unittest.TestCase):
    def test_sendinput_struct_size_on_64bit(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(win32_input.INPUT), 40)

    def test_generate_app_ico_creates_valid_multi_size_ico(self):
        with tempfile.TemporaryDirectory() as tmp:
            ico_path = os.path.join(tmp, "test.ico")
            generate_app_ico(ico_path, sizes=(16, 32, 48))
            with open(ico_path, "rb") as f:
                data = f.read()
            reserved, ico_type, count = struct.unpack("<HHH", data[:6])
            self.assertEqual((reserved, ico_type, count), (0, 1, 3))
            self.assertIn(b"\x89PNG\r\n\x1a\n", data)


class TestPaintAdapter(unittest.TestCase):
    def test_canvas_box_coordinate_projection(self):
        box = CanvasBox(left=100, top=200, width=1001, height=501)
        self.assertEqual(box.to_screen(0, 0), (100, 200))
        self.assertEqual(box.to_screen(500, 500), (600, 450))
        self.assertEqual(box.to_screen(1000, 1000), (1100, 700))
        # Clamping ngoai bien
        self.assertEqual(box.to_screen(-50, 1500), (100, 700))
        nx, ny = box.to_normalized(600, 450)
        self.assertAlmostEqual(nx, 500.0, places=2)
        self.assertAlmostEqual(ny, 500.0, places=2)

    def test_interpolation_and_polyline(self):
        pts = interpolate_line((0, 0), (100, 0), step_px=10.0)
        self.assertEqual(pts[0], (0, 0))
        self.assertEqual(pts[-1], (100, 0))
        self.assertEqual(len(pts), 11)

        box = CanvasBox(left=0, top=0, width=1001, height=1001)
        poly = build_polyline_screen_points(box, [(0, 0), (100, 0), (100, 100)], step_px=20.0)
        self.assertEqual(poly[0], (0, 0))
        self.assertEqual(poly[-1], (100, 100))

        circle = build_circle_norm_points(500, 500, 100, segments=16)
        self.assertEqual(len(circle), 17)
        self.assertAlmostEqual(circle[0][0], 600.0, places=3)

    def test_detect_white_canvas_box_finds_paper_even_with_center_stroke(self):
        width, height = 400, 400
        # Nen xam xung quanh (45, 45, 45)
        buf = bytearray([45, 45, 45] * (width * height))
        # Ve to giay trang tu x=60..340, y=150..360
        for y in range(150, 360):
            for x in range(60, 340):
                idx = (y * width + x) * 3
                buf[idx : idx + 3] = b"\xff\xff\xff"
        # Mo phong mot net ve den nam giua to giay (x=190..210, y=240..255)
        for y in range(240, 255):
            for x in range(190, 210):
                idx = (y * width + x) * 3
                buf[idx : idx + 3] = b"\x00\x00\x00"

        box = detect_white_canvas_box(
            bytes(buf),
            width,
            height,
            origin_x=10,
            origin_y=20,
            search_top_offset=130,
            search_bottom_margin=20,
        )
        self.assertIsNotNone(box)
        self.assertAlmostEqual(box.left, 10 + 60 + 2, delta=4)
        self.assertAlmostEqual(box.top, 20 + 150 + 2, delta=4)
        self.assertAlmostEqual(box.width, 280 - 4, delta=6)
        self.assertAlmostEqual(box.height, 210 - 4, delta=6)


class TestGeminiFallbackClient(unittest.TestCase):
    def test_cascades_all_five_models_on_overload(self):
        called = []
        status_map = {
            "gemini-4-hydrogen": 429,
            "gemini-3.8-flash": 503,
            "gemini-3.6-flash": 500,
            "gemini-3-flash-preview": 504,
        }

        def fake_urlopen(req, timeout=15):
            model = req.full_url.split("/models/")[1].split(":generateContent")[0]
            called.append(model)
            if model in status_map:
                raise urllib.error.HTTPError(
                    req.full_url,
                    status_map[model],
                    "Overloaded",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"message":"Overloaded"}}'),
                )
            return FakeHttpResponse({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

        client = GeminiFallbackClient(urlopen_fn=fake_urlopen, now_fn=lambda: 100.0)
        res = client.test_connection("test-key")
        self.assertEqual(tuple(called), GEMINI_MODELS)
        self.assertEqual(res["model_used"], "gemini-3.5-flash-lite")
        self.assertTrue(res["used_fallback"])

    def test_stops_immediately_on_invalid_api_key(self):
        called = []

        def fake_urlopen(req, timeout=15):
            called.append(req.full_url)
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                hdrs=None,
                fp=io.BytesIO(b'{"error":{"message":"API key not valid"}}'),
            )

        client = GeminiFallbackClient(urlopen_fn=fake_urlopen)
        with self.assertRaises(GeminiClientError) as ctx:
            client.test_connection("bad-key")
        self.assertEqual(ctx.exception.code, "INVALID_API_KEY")
        self.assertEqual(len(called), 1)


if __name__ == "__main__":
    unittest.main()

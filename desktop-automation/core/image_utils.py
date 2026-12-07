import math
import os
import struct
import subprocess
import sys
import tempfile
import zlib

# Font pixel 3x5 toi gian cho cac ky tu '0'-'9', '-', '[', ']'
_FONT_3X5 = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "[": ("110", "100", "100", "100", "110"),
    "]": ("011", "001", "001", "001", "011"),
    "-": ("000", "000", "111", "000", "000"),
    "M": ("101", "111", "111", "101", "101"),
}


def encode_rgb_to_png(rgb_bytes: bytes, width: int, height: int) -> bytes:
    """Ma hoa buffer RGB (3 bytes/pixel) thanh file PNG chuan bang stdlib."""
    row_bytes = width * 3
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # Filter type 0 (None)
        start = y * row_bytes
        raw_rows.extend(rgb_bytes[start : start + row_bytes])

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack("!I", len(data))
            + tag
            + data
            + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=6))
        + chunk(b"IEND", b"")
    )


def _encode_rgb_to_bmp24(rgb_bytes: bytes, width: int, height: int) -> bytes:
    """Ma hoa RGB thanh BMP 24-bit khong nen de nap nhanh vao .NET System.Drawing."""
    row_bytes = width * 3
    pad = (4 - (row_bytes % 4)) % 4
    stride = row_bytes + pad
    img_size = stride * height
    file_size = 54 + img_size
    header = struct.pack(
        "<2sIHHI IIIHHIIIIII",
        b"BM",
        file_size,
        0,
        0,
        54,
        40,
        width,
        height,
        1,
        24,
        0,
        img_size,
        2835,
        2835,
        0,
        0,
    )
    out = bytearray(file_size)
    out[:54] = header
    pos = 54
    for y in range(height - 1, -1, -1):
        src_off = y * row_bytes
        row = rgb_bytes[src_off : src_off + row_bytes]
        bgr = bytearray(row_bytes)
        bgr[0::3] = row[2::3]
        bgr[1::3] = row[1::3]
        bgr[2::3] = row[0::3]
        out[pos : pos + row_bytes] = bgr
        pos += stride
    return bytes(out)


def encode_rgb_to_jpeg_bytes(rgb_bytes: bytes, width: int, height: int, quality: int = 78) -> tuple[bytes, str]:
    """Nen RGB sang JPEG (~75-80% quality) bang .NET System.Drawing, fallback sang PNG neu loi."""
    if sys.platform != "win32":
        return encode_rgb_to_png(rgb_bytes, width, height), "image/png"

    q = max(30, min(95, int(quality)))
    try:
        with tempfile.TemporaryDirectory() as tmp:
            bmp_path = os.path.join(tmp, "src.bmp")
            jpg_path = os.path.join(tmp, "out.jpg")
            with open(bmp_path, "wb") as f:
                f.write(_encode_rgb_to_bmp24(rgb_bytes, width, height))
            ps_code = (
                "Add-Type -AssemblyName System.Drawing; "
                f"$img = [System.Drawing.Image]::FromFile('{bmp_path.replace(chr(39), chr(39)*2)}'); "
                "$codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1; "
                "$ep = New-Object System.Drawing.Imaging.EncoderParameters(1); "
                f"$ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]{q}); "
                f"$img.Save('{jpg_path.replace(chr(39), chr(39)*2)}', $codec, $ep); "
                "$ep.Dispose(); $img.Dispose()"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_code],
                check=True,
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if os.path.isfile(jpg_path):
                with open(jpg_path, "rb") as jf:
                    return jf.read(), "image/jpeg"
    except Exception:
        pass
    return encode_rgb_to_png(rgb_bytes, width, height), "image/png"


def save_rgb_image(rgb_bytes: bytes, width: int, height: int, dst_path: str, quality: int = 78) -> str:
    """Luu RGB ra .jpg (nen nhe) hoac .png theo duoi file, tra ve duong dan thuc te da luu."""
    if dst_path.lower().endswith((".jpg", ".jpeg")):
        data, mime = encode_rgb_to_jpeg_bytes(rgb_bytes, width, height, quality=quality)
        if mime == "image/jpeg":
            with open(dst_path, "wb") as f:
                f.write(data)
            return dst_path
        fallback_png = os.path.splitext(dst_path)[0] + ".png"
        with open(fallback_png, "wb") as f:
            f.write(data)
        return fallback_png

    with open(dst_path, "wb") as f:
        f.write(encode_rgb_to_png(rgb_bytes, width, height))
    return dst_path


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_to_rgb(png_bytes: bytes) -> tuple[bytes, int, int]:
    """Giai ma PNG 8-bit (Grayscale / RGB / RGBA) sang RGB thuan."""
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Khong phai file PNG hop le.")

    pos = 8
    width = height = bit_depth = color_type = 0
    idat_parts = []

    while pos + 8 <= len(png_bytes):
        length = struct.unpack("!I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        data = png_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _flt, interlace = struct.unpack(
                "!IIBBBBB", data
            )
            if bit_depth != 8 or interlace != 0 or color_type not in (0, 2, 6):
                raise ValueError("Can chuyen doi qua System.Drawing.")
        elif ctype == b"IDAT":
            idat_parts.append(data)
        elif ctype == b"IEND":
            break

    bpp = {0: 1, 2: 3, 6: 4}[color_type]
    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * bpp
    out = bytearray(width * height * 3)
    prev_row = bytearray(stride)

    src_pos = 0
    for y in range(height):
        flt = raw[src_pos]
        src_pos += 1
        cur_row = bytearray(raw[src_pos : src_pos + stride])
        src_pos += stride

        if flt == 1:
            for i in range(bpp, stride):
                cur_row[i] = (cur_row[i] + cur_row[i - bpp]) & 0xFF
        elif flt == 2:
            for i in range(stride):
                cur_row[i] = (cur_row[i] + prev_row[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                a = cur_row[i - bpp] if i >= bpp else 0
                cur_row[i] = (cur_row[i] + ((a + prev_row[i]) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                a = cur_row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                cur_row[i] = (cur_row[i] + _paeth(a, b, c)) & 0xFF

        prev_row = cur_row
        dst_off = y * width * 3
        if color_type == 2:
            out[dst_off : dst_off + width * 3] = cur_row
        elif color_type == 6:
            for x in range(width):
                s = x * 4
                d = dst_off + x * 3
                a = cur_row[s + 3] / 255.0
                out[d] = int(cur_row[s] * a + 255 * (1.0 - a))
                out[d + 1] = int(cur_row[s + 1] * a + 255 * (1.0 - a))
                out[d + 2] = int(cur_row[s + 2] * a + 255 * (1.0 - a))
        else:  # color_type == 0 (grayscale)
            for x in range(width):
                g = cur_row[x]
                d = dst_off + x * 3
                out[d] = out[d + 1] = out[d + 2] = g

    return bytes(out), width, height


def _convert_via_system_drawing(src_path: str, dst_png_path: str, max_dim: int = 960):
    """Chuyen moi dinh dang anh (JPG/BMP/GIF/PNG) sang PNG RGB chuan bang .NET System.Drawing."""
    ps_code = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$img = [System.Drawing.Image]::FromFile('{src_path.replace(chr(39), chr(39)*2)}'); "
        f"$scale = [Math]::Min(1.0, {max_dim} / [Math]::Max($img.Width, $img.Height)); "
        "$nw = [Math]::Max(1, [int][Math]::Round($img.Width * $scale)); "
        "$nh = [Math]::Max(1, [int][Math]::Round($img.Height * $scale)); "
        "$bmp = New-Object System.Drawing.Bitmap($nw, $nh, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.Clear([System.Drawing.Color]::White); "
        "$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
        "$g.DrawImage($img, 0, 0, $nw, $nh); "
        f"$bmp.Save('{dst_png_path.replace(chr(39), chr(39)*2)}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose(); $img.Dispose()"
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_code],
        check=True,
        capture_output=True,
        text=True,
        creationflags=creation_flags,
    )


def load_image_as_rgb(path: str, max_dim: int = 960) -> tuple[bytes, int, int]:
    """Doc anh bat ky dinh dang thanh (rgb_bytes, width, height)."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Khong tim thay file anh: {path}")

    if path.lower().endswith(".png"):
        try:
            with open(path, "rb") as f:
                raw = f.read()
            rgb, w, h = decode_png_to_rgb(raw)
            if max(w, h) <= max_dim:
                return rgb, w, h
        except Exception:
            pass

    with tempfile.TemporaryDirectory() as tmp:
        out_png = os.path.join(tmp, "converted.png")
        _convert_via_system_drawing(path, out_png, max_dim=max_dim)
        with open(out_png, "rb") as f:
            return decode_png_to_rgb(f.read())


def _blend_pixel(buf: bytearray, width: int, height: int, x: int, y: int, color: tuple[int, int, int], alpha: float):
    if x < 0 or y < 0 or x >= width or y >= height:
        return
    idx = (y * width + x) * 3
    inv = 1.0 - alpha
    buf[idx] = int(buf[idx] * inv + color[0] * alpha)
    buf[idx + 1] = int(buf[idx + 1] * inv + color[1] * alpha)
    buf[idx + 2] = int(buf[idx + 2] * inv + color[2] * alpha)


def _draw_text_3x5(
    buf: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    text: str,
    fg: tuple[int, int, int] = (255, 255, 255),
    bg: tuple[int, int, int] = (15, 23, 42),
    scale: int = 1,
):
    text = str(text)
    box_w = len(text) * (4 * scale) + 2
    box_h = 5 * scale + 2
    for dy in range(box_h):
        for dx in range(box_w):
            _blend_pixel(buf, width, height, x0 + dx, y0 + dy, bg, 0.85)

    cursor_x = x0 + 1
    for ch in text:
        glyph = _FONT_3X5.get(ch)
        if glyph:
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "1":
                        for sy in range(scale):
                            for sx in range(scale):
                                _blend_pixel(
                                    buf,
                                    width,
                                    height,
                                    cursor_x + gx * scale + sx,
                                    y0 + 1 + gy * scale + sy,
                                    fg,
                                    1.0,
                                )
        cursor_x += 4 * scale


def render_grid_overlay_rgb(
    rgb_bytes: bytes,
    width: int,
    height: int,
    step_norm: int = 100,
    line_color: tuple[int, int, int] = (2, 132, 199),
) -> bytes:
    """Phu luoi toa do chuan hoa [0..1000] + nhan so len anh (Visual Grid SoM)."""
    buf = bytearray(rgb_bytes)
    label_scale = 2 if min(width, height) >= 520 else 1

    for norm in range(step_norm, 1000, step_norm):
        px = int(round((norm / 1000.0) * (width - 1)))
        py = int(round((norm / 1000.0) * (height - 1)))
        alpha = 0.55 if norm == 500 else 0.35

        # Duong doc
        for y in range(height):
            _blend_pixel(buf, width, height, px, y, line_color, alpha)
        # Duong ngang
        for x in range(width):
            _blend_pixel(buf, width, height, x, py, line_color, alpha)

        if norm % 200 == 0:
            _draw_text_3x5(buf, width, height, px + 2, 3, str(norm), scale=label_scale)
            _draw_text_3x5(buf, width, height, 3, py + 2, str(norm), scale=label_scale)

    return bytes(buf)


def render_som_boxes_rgb(
    rgb_bytes: bytes,
    width: int,
    height: int,
    boxes: list[dict],
) -> bytes:
    """Ve khung Set-of-Mark [id] len anh chup thanh cong cu Paint."""
    buf = bytearray(rgb_bytes)
    palette = [
        (239, 68, 68),
        (16, 185, 129),
        (59, 130, 246),
        (245, 158, 11),
        (168, 85, 247),
    ]
    for idx, box in enumerate(boxes):
        color = palette[idx % len(palette)]
        x1 = max(0, int(box["left"]))
        y1 = max(0, int(box["top"]))
        x2 = min(width - 1, x1 + max(1, int(box["width"])))
        y2 = min(height - 1, y1 + max(1, int(box["height"])))
        for x in range(x1, x2 + 1):
            _blend_pixel(buf, width, height, x, y1, color, 0.95)
            _blend_pixel(buf, width, height, x, y2, color, 0.95)
        for y in range(y1, y2 + 1):
            _blend_pixel(buf, width, height, x1, y, color, 0.95)
            _blend_pixel(buf, width, height, x2, y, color, 0.95)
        _draw_text_3x5(
            buf,
            width,
            height,
            x1,
            max(0, y1 - 8),
            f"[{box['id']}]",
            fg=(255, 255, 255),
            bg=color,
            scale=1,
        )
    return bytes(buf)


def extract_dominant_palette(
    rgb_bytes: bytes,
    width: int,
    height: int,
    max_colors: int = 8,
    include_white: bool = False,
) -> list[dict]:
    """Trich xuat bang mau RGB chu dao bang luong tu hoa bucket va gom cum mau gan nhau."""
    if not rgb_bytes or width <= 0 or height <= 0:
        return []

    total_pixels = width * height
    stride = max(1, int(math.sqrt(total_pixels / 4000)))
    buckets: dict[tuple[int, int, int], list[int]] = {}
    sampled = 0

    for y in range(0, height, stride):
        row_off = y * width * 3
        for x in range(0, width, stride):
            idx = row_off + x * 3
            r, g, b = rgb_bytes[idx], rgb_bytes[idx + 1], rgb_bytes[idx + 2]
            sampled += 1
            if not include_white and r >= 245 and g >= 245 and b >= 245:
                continue
            key = (r >> 4, g >> 4, b >> 4)
            entry = buckets.get(key)
            if entry is None:
                buckets[key] = [1, r, g, b]
            else:
                entry[0] += 1
                entry[1] += r
                entry[2] += g
                entry[3] += b

    if sampled == 0 or not buckets:
        return []

    clusters = []
    for count, sr, sg, sb in sorted(buckets.values(), key=lambda v: v[0], reverse=True):
        cr, cg, cb = sr // count, sg // count, sb // count
        merged = False
        for c in clusters:
            dr = c["rgb"][0] - cr
            dg = c["rgb"][1] - cg
            db = c["rgb"][2] - cb
            if (dr * dr + dg * dg + db * db) < 42 * 42:
                total = c["count"] + count
                c["rgb"] = [
                    (c["rgb"][0] * c["count"] + cr * count) // total,
                    (c["rgb"][1] * c["count"] + cg * count) // total,
                    (c["rgb"][2] * c["count"] + cb * count) // total,
                ]
                c["count"] = total
                merged = True
                break
        if not merged:
            clusters.append({"rgb": [cr, cg, cb], "count": count})

    clusters.sort(key=lambda c: c["count"], reverse=True)
    return [
        {
            "rgb": c["rgb"],
            "pct": round((c["count"] / sampled) * 100.0, 1),
        }
        for c in clusters[:max_colors]
    ]


def _downsample_rgb(rgb_bytes: bytes, w: int, h: int, target_n: int = 64) -> list[tuple[int, int, int]]:
    out = []
    for ty in range(target_n):
        sy = min(h - 1, int((ty + 0.5) * h / target_n))
        row_off = sy * w * 3
        for tx in range(target_n):
            sx = min(w - 1, int((tx + 0.5) * w / target_n))
            idx = row_off + sx * 3
            out.append((rgb_bytes[idx], rgb_bytes[idx + 1], rgb_bytes[idx + 2]))
    return out


def compute_canvas_diff(
    ref_rgb: bytes,
    ref_w: int,
    ref_h: int,
    cur_rgb: bytes,
    cur_w: int,
    cur_h: int,
    grid_n: int = 4,
) -> dict:
    """
    So sanh UI Delta giua anh mau va Canvas hien tai tren luoi chuan hoa 64x64.
    Tra ve do tuong dong (%) va cac o luoi sai lech cao nhat.
    """
    sample_n = 64
    ref_s = _downsample_rgb(ref_rgb, ref_w, ref_h, sample_n)
    cur_s = _downsample_rgb(cur_rgb, cur_w, cur_h, sample_n)

    total_diff = 0.0
    non_white_cur = 0
    non_white_ref = 0
    cell_size = sample_n // grid_n
    cell_diffs = [[0.0 for _ in range(grid_n)] for _ in range(grid_n)]
    cell_counts = [[0 for _ in range(grid_n)] for _ in range(grid_n)]

    for y in range(sample_n):
        gy = min(grid_n - 1, y // cell_size)
        for x in range(sample_n):
            gx = min(grid_n - 1, x // cell_size)
            i = y * sample_n + x
            r1, g1, b1 = ref_s[i]
            r2, g2, b2 = cur_s[i]

            if r1 < 245 or g1 < 245 or b1 < 245:
                non_white_ref += 1
            if r2 < 245 or g2 < 245 or b2 < 245:
                non_white_cur += 1

            dist = (abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) / (3.0 * 255.0)
            total_diff += dist
            cell_diffs[gy][gx] += dist
            cell_counts[gy][gx] += 1

    total_samples = sample_n * sample_n
    similarity_pct = round(max(0.0, 100.0 * (1.0 - total_diff / total_samples)), 1)
    ref_cov_pct = round((non_white_ref / total_samples) * 100.0, 1)
    cur_cov_pct = round((non_white_cur / total_samples) * 100.0, 1)

    hotspots = []
    for gy in range(grid_n):
        for gx in range(grid_n):
            cnt = max(1, cell_counts[gy][gx])
            err_pct = round((cell_diffs[gy][gx] / cnt) * 100.0, 1)
            if err_pct >= 12.0:
                x0 = int((gx / grid_n) * 1000)
                y0 = int((gy / grid_n) * 1000)
                x1 = int(((gx + 1) / grid_n) * 1000)
                y1 = int(((gy + 1) / grid_n) * 1000)
                hotspots.append(
                    {
                        "region": f"x:{x0}..{x1}, y:{y0}..{y1}",
                        "error_pct": err_pct,
                    }
                )

    hotspots.sort(key=lambda h: h["error_pct"], reverse=True)
    return {
        "similarity_pct": similarity_pct,
        "ref_non_white_pct": ref_cov_pct,
        "cur_non_white_pct": cur_cov_pct,
        "hotspots": hotspots[:5],
    }


def scale_rgb_to_max_dim(
    rgb_bytes: bytes, width: int, height: int, max_dim: int = 1120
) -> tuple[bytes, int, int]:
    """Thu nho buffer RGB xuong max(width, height) <= max_dim bang nearest-row sampling toc do cao."""
    if width <= 0 or height <= 0 or max(width, height) <= max_dim:
        return rgb_bytes, width, height

    scale = max_dim / float(max(width, height))
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))

    src_xs = [min(width - 1, int(x * width / new_w)) * 3 for x in range(new_w)]
    out = bytearray(new_w * new_h * 3)
    src_mv = memoryview(rgb_bytes)
    dst_pos = 0
    row_stride = width * 3

    for y in range(new_h):
        sy = min(height - 1, int(y * height / new_h))
        row_start = sy * row_stride
        row = src_mv[row_start : row_start + row_stride]
        for sx in src_xs:
            out[dst_pos : dst_pos + 3] = row[sx : sx + 3]
            dst_pos += 3

    return bytes(out), new_w, new_h


def compute_screen_signature(
    rgb_bytes: bytes,
    width: int,
    height: int,
    grid_w: int = 32,
    grid_h: int = 18,
) -> list[tuple[int, int, int]]:
    """Tao chu ky anh nhe 32x18 de theo doi UI Delta & Zero-Token Idle Monitor."""
    if not rgb_bytes or width <= 0 or height <= 0:
        return []
    sig = []
    for gy in range(grid_h):
        sy = min(height - 1, int((gy + 0.5) * height / grid_h))
        row_off = sy * width * 3
        for gx in range(grid_w):
            sx = min(width - 1, int((gx + 0.5) * width / grid_w))
            idx = row_off + sx * 3
            sig.append(
                (
                    rgb_bytes[idx] >> 2,
                    rgb_bytes[idx + 1] >> 2,
                    rgb_bytes[idx + 2] >> 2,
                )
            )
    return sig


def compute_signature_diff_pct(
    sig_a: list[tuple[int, int, int]],
    sig_b: list[tuple[int, int, int]],
) -> float:
    """Tinh % thay doi pixel giua hai chu ky man hinh (0.0 = giong het)."""
    if not sig_a or not sig_b or len(sig_a) != len(sig_b):
        return 100.0
    diff_sum = 0.0
    max_val = 63.0 * 3.0
    for (r1, g1, b1), (r2, g2, b2) in zip(sig_a, sig_b):
        diff_sum += (abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) / max_val
    return round((diff_sum / len(sig_a)) * 100.0, 2)

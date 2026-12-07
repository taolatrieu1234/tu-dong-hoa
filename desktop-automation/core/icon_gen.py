import os
import struct
import zlib


def _make_png_bytes(size: int) -> bytes:
    """Tao anh PNG vuong RGBA (bieu tuong but ve AI) bang stdlib."""
    rows = []
    cx = cy = (size - 1) / 2.0
    r_outer = size * 0.46
    r_inner = size * 0.23
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            dx, dy = x - cx, y - cy
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= r_inner:
                # Tam trang xanh ngoc
                row.extend((224, 247, 255, 255))
            elif dist <= r_outer:
                # Nen gradient xanh duong -> tim
                t = (x + y) / (2.0 * max(1, size - 1))
                r = int(56 + (139 - 56) * t)
                g = int(189 + (92 - 189) * t)
                b = int(248 + (246 - 248) * t)
                row.extend((r, g, b, 255))
            else:
                row.extend((0, 0, 0, 0))
        rows.append(bytes(row))

    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack("!I", len(data))
            + tag
            + data
            + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def generate_app_ico(output_path: str, sizes=(16, 32, 48)) -> str:
    """Tao file .ico hop le chua nhieu kich thuoc PNG cho Windows Shortcut."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    images = [_make_png_bytes(s) for s in sizes]

    # ICONDIR: reserved(2)=0, type(2)=1 (ICO), count(2)
    header = struct.pack("<HHH", 0, 1, len(images))
    entries = bytearray()
    offset = 6 + 16 * len(images)

    for size, png_data in zip(sizes, images):
        dim = 0 if size >= 256 else size
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dim,
                dim,
                0,
                0,
                1,
                32,
                len(png_data),
                offset,
            )
        )
        offset += len(png_data)

    with open(output_path, "wb") as f:
        f.write(header)
        f.write(bytes(entries))
        for png_data in images:
            f.write(png_data)

    return output_path


if __name__ == "__main__":
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ico_file = os.path.join(here, "assets", "app.ico")
    generate_app_ico(ico_file)
    print("Generated:", ico_file)

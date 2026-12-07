from collections import deque
import math

COLOR_BLACK = (0, 0, 0)
COLOR_WHITE = (255, 255, 255)


def crop_rgb_normalized(
    rgb_bytes: bytes,
    width: int,
    height: int,
    norm_box: list[int] | tuple[int, int, int, int],
) -> tuple[bytes, int, int]:
    """Cat vung tranh chinh theo toa do chuan hoa [x1, y1, x2, y2] trong 0..1000."""
    x1 = max(0, min(width - 2, int(round((norm_box[0] / 1000.0) * width))))
    y1 = max(0, min(height - 2, int(round((norm_box[1] / 1000.0) * height))))
    x2 = max(x1 + 2, min(width, int(round((norm_box[2] / 1000.0) * width))))
    y2 = max(y1 + 2, min(height, int(round((norm_box[3] / 1000.0) * height))))
    if x1 == 0 and y1 == 0 and x2 == width and y2 == height:
        return rgb_bytes, width, height

    new_w = x2 - x1
    new_h = y2 - y1
    out = bytearray(new_w * new_h * 3)
    src_stride = width * 3
    dst_stride = new_w * 3
    for ry in range(new_h):
        src_off = (y1 + ry) * src_stride + x1 * 3
        dst_off = ry * dst_stride
        out[dst_off : dst_off + dst_stride] = rgb_bytes[src_off : src_off + dst_stride]
    return bytes(out), new_w, new_h


def downsample_preserving_outlines(
    rgb_bytes: bytes, width: int, height: int, max_side: int = 240
) -> tuple[bytes, list[int], int, int]:
    """
    Thu nho anh theo o (Box Downscale) dong thoi bao toan net vien den manh
    de khong bi dut thanh net gach ngang nhu Nearest-Neighbor.
    Tra ve: (avg_rgb_bytes, dark_outline_mask, nw, nh)
    """
    scale = min(1.0, max_side / max(1, width, height))
    nw = max(16, int(round(width * scale)))
    nh = max(16, int(round(height * scale)))

    out_rgb = bytearray(nw * nh * 3)
    dark_mask = [0] * (nw * nh)

    for gy in range(nh):
        y0 = int(gy * height / nh)
        y1 = max(y0 + 1, min(height, int((gy + 1) * height / nh)))
        for gx in range(nw):
            x0 = int(gx * width / nw)
            x1 = max(x0 + 1, min(width, int((gx + 1) * width / nw)))

            sr = sg = sb = 0
            cnt = 0
            dark_hits = 0
            min_lum = 255.0

            for sy in range(y0, y1):
                row_off = sy * width * 3
                for sx in range(x0, x1):
                    idx = row_off + sx * 3
                    r, g, b = rgb_bytes[idx], rgb_bytes[idx + 1], rgb_bytes[idx + 2]
                    sr += r
                    sg += g
                    sb += b
                    cnt += 1
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    spread = max(r, g, b) - min(r, g, b)
                    if lum < min_lum:
                        min_lum = lum
                    if max(r, g, b) < 92 and spread < 48:
                        dark_hits += 1

            gi = gy * nw + gx
            out_off = gi * 3
            out_rgb[out_off] = sr // cnt
            out_rgb[out_off + 1] = sg // cnt
            out_rgb[out_off + 2] = sb // cnt

            if dark_hits > 0 and (dark_hits / cnt >= 0.15 or min_lum < 65):
                dark_mask[gi] = 1

    # Lap khe ho 1px (Gap Bridging) tren mat na net den de duong cong lien mach
    bridged = list(dark_mask)
    for y in range(1, nh - 1):
        row = y * nw
        for x in range(1, nw - 1):
            idx = row + x
            if dark_mask[idx]:
                continue
            # Khe ngang, doc, hoac cheo bi dut 1px
            if (
                (dark_mask[idx - 1] and dark_mask[idx + 1])
                or (dark_mask[idx - nw] and dark_mask[idx + nw])
                or (dark_mask[idx - nw - 1] and dark_mask[idx + nw + 1])
                or (dark_mask[idx - nw + 1] and dark_mask[idx + nw - 1])
            ):
                bridged[idx] = 1

    return bytes(out_rgb), bridged, nw, nh


def _nearest_palette_color(
    r: int, g: int, b: int, palette_rgbs: list[tuple[int, int, int]]
) -> tuple[int, int, int]:
    best = palette_rgbs[0]
    best_d2 = 10**9
    for pr, pg, pb in palette_rgbs:
        d2 = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best = (pr, pg, pb)
    return best


def quantize_to_paint_grid(
    rgb_bytes: bytes,
    dark_mask: list[int],
    width: int,
    height: int,
    palette_rgbs: list[tuple[int, int, int]],
) -> tuple[list[int], list[tuple[int, int, int]]]:
    """
    Anh xa tung pixel thanh chi so mau trong bang mau thuc te cua Paint:
    0 = Black, 1 = White, 2.. = Cac mau phi-trang.
    QUAN TRONG: Pixel mau nhat (pastel nhu xanh troi, mau da) KHONG bao gio bi ep nham ve White.
    """
    non_bw_palette = []
    for c in palette_rgbs or []:
        tup = (int(c[0]), int(c[1]), int(c[2]))
        if tup == COLOR_BLACK or tup == COLOR_WHITE:
            continue
        if max(tup) < 35 and (max(tup) - min(tup)) < 20:
            continue
        if min(tup) > 240 and (max(tup) - min(tup)) < 15:
            continue
        if tup not in non_bw_palette:
            non_bw_palette.append(tup)

    if not non_bw_palette:
        non_bw_palette.extend(
            [
                (153, 217, 234),
                (239, 228, 176),
                (255, 127, 39),
                (237, 28, 36),
                (34, 177, 76),
                (63, 72, 204),
                (255, 242, 0),
                (185, 122, 87),
            ]
        )

    unique_palette = [COLOR_BLACK, COLOR_WHITE] + non_bw_palette
    color_to_idx = {c: i for i, c in enumerate(unique_palette)}
    grid = [1] * (width * height)

    for i in range(width * height):
        if dark_mask[i]:
            grid[i] = 0
            continue
        off = i * 3
        r, g, b = rgb_bytes[off], rgb_bytes[off + 1], rgb_bytes[off + 2]
        spread = max(r, g, b) - min(r, g, b)

        if max(r, g, b) < 82 and spread < 45:
            grid[i] = 0
        elif min(r, g, b) > 232 and spread < 22:
            grid[i] = 1
        else:
            # Chi chon trong bang mau phi-trang/den de mau pastel khong mat vao nen trang
            snapped = _nearest_palette_color(r, g, b, non_bw_palette)
            grid[i] = color_to_idx[snapped]

    # Loc nhieu 3x3 cho vung mau, giu nguyen net den (0)
    cleaned = list(grid)
    for y in range(1, height - 1):
        row = y * width
        for x in range(1, width - 1):
            idx = row + x
            if grid[idx] == 0:
                continue
            counts: dict[int, int] = {}
            for dy in (-1, 0, 1):
                nrow = (y + dy) * width
                for dx in (-1, 0, 1):
                    v = grid[nrow + x + dx]
                    if v != 0:
                        counts[v] = counts.get(v, 0) + 1
            if counts:
                best_c = max(counts.items(), key=lambda kv: kv[1])[0]
                if counts[best_c] >= 5:
                    cleaned[idx] = best_c

    return cleaned, unique_palette


def _find_connected_components(
    grid: list[int], width: int, height: int, target_predicate
) -> list[dict]:
    visited = bytearray(width * height)
    comps = []

    for sy in range(height):
        for sx in range(width):
            start = sy * width + sx
            if visited[start] or not target_predicate(grid[start]):
                continue
            c_idx = grid[start]
            q = deque([(sx, sy)])
            visited[start] = 1
            pixels = []
            touches_border = False

            while q:
                x, y = q.popleft()
                pixels.append((x, y))
                if x == 0 or y == 0 or x == width - 1 or y == height - 1:
                    touches_border = True
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < width and 0 <= ny < height:
                        ni = ny * width + nx
                        if not visited[ni] and grid[ni] == c_idx:
                            visited[ni] = 1
                            q.append((nx, ny))

            comps.append(
                {
                    "color_idx": c_idx,
                    "pixels": pixels,
                    "area": len(pixels),
                    "touches_border": touches_border,
                }
            )
    return comps


def _pole_of_inaccessibility(
    pixels: list[tuple[int, int]], width: int, height: int
) -> tuple[int, int, int]:
    mask = bytearray(width * height)
    for x, y in pixels:
        mask[y * width + x] = 1

    inf = width + height
    dist = [0] * (width * height)
    for x, y in pixels:
        dist[y * width + x] = inf

    for y in range(height):
        row = y * width
        for x in range(width):
            idx = row + x
            if not mask[idx]:
                continue
            d = dist[idx]
            if x == 0 or y == 0 or x == width - 1 or y == height - 1:
                d = 1
            if x > 0:
                d = min(d, dist[idx - 1] + 1)
            if y > 0:
                d = min(d, dist[idx - width] + 1)
            dist[idx] = d

    best_d = -1
    best_pt = pixels[0]
    for y in range(height - 1, -1, -1):
        row = y * width
        for x in range(width - 1, -1, -1):
            idx = row + x
            if not mask[idx]:
                continue
            d = dist[idx]
            if x < width - 1:
                d = min(d, dist[idx + 1] + 1)
            if y < height - 1:
                d = min(d, dist[idx + width] + 1)
            dist[idx] = d
            if d > best_d:
                best_d = d
                best_pt = (x, y)

    return best_pt[0], best_pt[1], best_d


def _build_scanline_strips(
    pixels: list[tuple[int, int]], width: int, height: int, step_y: int = 1
) -> list[list[list[int]]]:
    by_row: dict[int, list[int]] = {}
    for x, y in pixels:
        by_row.setdefault(y, []).append(x)

    strips = []
    sorted_ys = sorted(by_row.keys())
    for y in sorted_ys:
        if step_y > 1 and y % step_y != 0 and y != sorted_ys[-1]:
            continue
        xs = sorted(by_row[y])
        if not xs:
            continue
        start_x = prev_x = xs[0]
        for x in xs[1:]:
            if x == prev_x + 1:
                prev_x = x
            else:
                strips.append(
                    [
                        [_to_norm(start_x, width), _to_norm(y, height)],
                        [_to_norm(prev_x, width), _to_norm(y, height)],
                    ]
                )
                start_x = prev_x = x
        strips.append(
            [
                [_to_norm(start_x, width), _to_norm(y, height)],
                [_to_norm(prev_x, width), _to_norm(y, height)],
            ]
        )
    return strips


def _trace_region_outer_contour(
    pixels: list[tuple[int, int]], width: int, height: int
) -> list[tuple[int, int]]:
    mask = bytearray(width * height)
    min_y = height
    start_x = width
    for x, y in pixels:
        mask[y * width + x] = 1
        if y < min_y or (y == min_y and x < start_x):
            min_y = y
            start_x = x

    if len(pixels) <= 4:
        return [(start_x, min_y)]

    dirs = [(0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1)]
    contour = [(start_x, min_y)]
    cx, cy = start_x, min_y
    backtrack_dir = 6
    max_steps = len(pixels) * 4 + 32

    for _ in range(max_steps):
        found_next = False
        for offset in range(8):
            d = (backtrack_dir + 1 + offset) % 8
            nx, ny = cx + dirs[d][0], cy + dirs[d][1]
            if 0 <= nx < width and 0 <= ny < height and mask[ny * width + nx]:
                contour.append((nx, ny))
                backtrack_dir = (d + 4) % 8
                cx, cy = nx, ny
                found_next = True
                break
        if not found_next:
            break
        if cx == start_x and cy == min_y and len(contour) > 3:
            break

    return contour


def douglas_peucker(
    points: list[tuple[float, float]], epsilon: float
) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return points

    x1, y1 = points[0]
    x2, y2 = points[-1]
    dx, dy = x2 - x1, y2 - y1
    denom = math.hypot(dx, dy)

    max_dist = -1.0
    max_idx = 0
    for i in range(1, len(points) - 1):
        px, py = points[i]
        if denom < 1e-6:
            dist = math.hypot(px - x1, py - y1)
        else:
            dist = abs(dy * px - dx * py + x2 * y1 - y2 * x1) / denom
        if dist > max_dist:
            max_dist = dist
            max_idx = i

    if max_dist > epsilon:
        left = douglas_peucker(points[: max_idx + 1], epsilon)
        right = douglas_peucker(points[max_idx:], epsilon)
        return left[:-1] + right
    return [points[0], points[-1]]


def _zhang_suen_thinning(binary: list[int], width: int, height: int) -> list[int]:
    img = list(binary)
    changed = True
    iters = 0
    while changed and iters < 25:
        changed = False
        iters += 1
        for step in (0, 1):
            to_clear = []
            for y in range(1, height - 1):
                r_prev = (y - 1) * width
                r_cur = y * width
                r_next = (y + 1) * width
                for x in range(1, width - 1):
                    if img[r_cur + x] == 0:
                        continue
                    p2 = img[r_prev + x]
                    p3 = img[r_prev + x + 1]
                    p4 = img[r_cur + x + 1]
                    p5 = img[r_next + x + 1]
                    p6 = img[r_next + x]
                    p7 = img[r_next + x - 1]
                    p8 = img[r_cur + x - 1]
                    p9 = img[r_prev + x - 1]

                    neighbors = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
                    if neighbors < 2 or neighbors > 6:
                        continue
                    seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
                    transitions = sum(
                        1 for k in range(8) if seq[k] == 0 and seq[k + 1] == 1
                    )
                    if transitions != 1:
                        continue
                    if step == 0:
                        if p2 * p4 * p6 != 0 or p4 * p6 * p8 != 0:
                            continue
                    else:
                        if p2 * p4 * p8 != 0 or p2 * p6 * p8 != 0:
                            continue
                    to_clear.append(r_cur + x)

            if to_clear:
                changed = True
                for idx in to_clear:
                    img[idx] = 0
    return img


def _trace_skeleton_paths(skel: list[int], width: int, height: int) -> list[list[tuple[int, int]]]:
    active = set()
    for y in range(height):
        row = y * width
        for x in range(width):
            if skel[row + x]:
                active.add((x, y))

    if not active:
        return []

    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for x, y in active:
        nbs = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                pt = (x + dx, y + dy)
                if pt in active:
                    nbs.append(pt)
        adj[(x, y)] = nbs

    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    paths: list[list[tuple[int, int]]] = []

    def mark_edge(a, b):
        visited_edges.add((a, b))
        visited_edges.add((b, a))

    ordered_nodes = sorted(active, key=lambda p: (len(adj[p]) == 2, p[1], p[0]))

    for start in ordered_nodes:
        for nb in adj[start]:
            if (start, nb) in visited_edges:
                continue
            path = [start, nb]
            mark_edge(start, nb)
            prev, cur = start, nb

            while True:
                candidates = [
                    nxt for nxt in adj[cur] if nxt != prev and (cur, nxt) not in visited_edges
                ]
                if not candidates:
                    break
                vx, vy = cur[0] - prev[0], cur[1] - prev[1]
                best_nxt = max(
                    candidates,
                    key=lambda nxt: (nxt[0] - cur[0]) * vx + (nxt[1] - cur[1]) * vy,
                )
                mark_edge(cur, best_nxt)
                path.append(best_nxt)
                prev, cur = cur, best_nxt
                if cur == start:
                    break

            if len(path) >= 2:
                paths.append(path)

    return paths


def _order_paths_nearest_neighbor(paths: list[list[list[int]]]) -> list[list[list[int]]]:
    if len(paths) <= 1:
        return paths
    remaining = list(paths)
    ordered = [remaining.pop(0)]
    while remaining:
        last_pt = ordered[-1][-1]
        best_i = 0
        best_d2 = float("inf")
        flip = False
        for i, p in enumerate(remaining):
            d_start = (p[0][0] - last_pt[0]) ** 2 + (p[0][1] - last_pt[1]) ** 2
            d_end = (p[-1][0] - last_pt[0]) ** 2 + (p[-1][1] - last_pt[1]) ** 2
            if d_start < best_d2:
                best_d2 = d_start
                best_i = i
                flip = False
            if d_end < best_d2:
                best_d2 = d_end
                best_i = i
                flip = True
        chosen = remaining.pop(best_i)
        if flip:
            chosen = list(reversed(chosen))
        ordered.append(chosen)
    return ordered


def _to_norm(px: float, total: int) -> int:
    return max(8, min(992, int(round((px / max(1, total - 1)) * 980.0 + 10.0))))


def vectorize_image_to_layers(
    rgb_bytes: bytes,
    width: int,
    height: int,
    palette_rgbs: list[tuple[int, int, int]] | None = None,
    detail_mode: str = "hybrid_cv",
) -> dict:
    """
    Chuyen anh mau thanh ke hoach nhieu Layer lien mach va chinh xac tung pixel.
    """
    work_side = 280 if detail_mode == "detailed" else 220
    w_rgb, dark_mask, ww, wh = downsample_preserving_outlines(
        rgb_bytes, width, height, max_side=work_side
    )
    grid, palette = quantize_to_paint_grid(
        w_rgb, dark_mask, ww, wh, palette_rgbs or []
    )
    total_px = ww * wh

    color_comps = _find_connected_components(grid, ww, wh, lambda c: c != 0)

    bg_color_idx = 1
    bg_area_by_color: dict[int, int] = {}
    for comp in color_comps:
        if comp["touches_border"]:
            ci = comp["color_idx"]
            bg_area_by_color[ci] = bg_area_by_color.get(ci, 0) + comp["area"]
    if bg_area_by_color:
        best_bg_ci, best_bg_area = max(bg_area_by_color.items(), key=lambda kv: kv[1])
        if best_bg_area >= total_px * 0.12:
            bg_color_idx = best_bg_ci

    layers = []

    if bg_color_idx != 1:
        bg_rgb = list(palette[bg_color_idx])
        layers.append(
            {
                "index": 0,
                "name": "Layer 0: Tô màu nền",
                "purpose": "Đổ màu nền chủ đạo",
                "operations": [
                    {
                        "tool": "fill",
                        "size": "medium",
                        "colorRgb": bg_rgb,
                        "points": [[35, 35]],
                        "expectedPct": 95.0,
                        "note": "Tô màu nền toàn trang",
                    }
                ],
            }
        )

    major_ops = []
    highlight_ops = []
    min_region_area = max(16, int(total_px * 0.001))

    non_bg_comps = [
        c
        for c in color_comps
        if c["color_idx"] != bg_color_idx and c["area"] >= min_region_area
    ]
    non_bg_comps.sort(key=lambda c: c["area"], reverse=True)

    for comp in non_bg_comps[:20]:
        rgb_color = list(palette[comp["color_idx"]])
        area_pct = (comp["area"] / total_px) * 100.0
        cx, cy, max_dist = _pole_of_inaccessibility(comp["pixels"], ww, wh)
        strips = _build_scanline_strips(comp["pixels"], ww, wh, step_y=2)

        if area_pct >= 1.2 and max_dist >= 5:
            contour = _trace_region_outer_contour(comp["pixels"], ww, wh)
            simp = douglas_peucker([(float(p[0]), float(p[1])) for p in contour], epsilon=1.1)
            norm_contour = [[_to_norm(p[0], ww), _to_norm(p[1], wh)] for p in simp]
            if len(norm_contour) >= 3 and norm_contour[0] != norm_contour[-1]:
                norm_contour.append(list(norm_contour[0]))

            major_ops.append(
                {
                    "tool": "brush",
                    "size": "medium",
                    "colorRgb": [0, 0, 0],
                    "points": norm_contour,
                    "note": "Đóng viền mảng màu",
                }
            )
            major_ops.append(
                {
                    "tool": "fill",
                    "size": "medium",
                    "colorRgb": rgb_color,
                    "points": [[_to_norm(cx, ww), _to_norm(cy, wh)]],
                    "expectedPct": round(area_pct, 1),
                    "fallbackStrips": strips,
                    "note": "Tô màu mảng kín",
                }
            )
        else:
            for seg in _build_scanline_strips(comp["pixels"], ww, wh, step_y=1):
                highlight_ops.append(
                    {
                        "tool": "brush",
                        "size": "medium",
                        "colorRgb": rgb_color,
                        "points": seg,
                        "note": "Tô điểm nhấn",
                    }
                )

    if major_ops:
        layers.append(
            {
                "index": len(layers),
                "name": "Layer 1: Mảng màu chính",
                "purpose": "Vẽ viền kín và tô các mảng màu lớn",
                "operations": major_ops,
            }
        )

    if highlight_ops:
        layers.append(
            {
                "index": len(layers),
                "name": "Layer 2: Mảng màu chi tiết & vùng sáng",
                "purpose": "Tô vùng mắt, nước mắt, chi tiết nhỏ",
                "operations": highlight_ops,
            }
        )

    black_binary = [1 if v == 0 else 0 for v in grid]
    black_comps = _find_connected_components(grid, ww, wh, lambda c: c == 0)
    solid_black_ops = []

    for bc in black_comps:
        if bc["area"] >= 22:
            _bx, _by, b_dist = _pole_of_inaccessibility(bc["pixels"], ww, wh)
            if b_dist >= 3:
                for seg in _build_scanline_strips(bc["pixels"], ww, wh, step_y=1):
                    solid_black_ops.append(
                        {
                            "tool": "brush",
                            "size": "medium",
                            "colorRgb": [0, 0, 0],
                            "points": seg,
                            "note": "Tô mảng đen đặc",
                        }
                    )

    skel = _zhang_suen_thinning(black_binary, ww, wh)
    raw_paths = _trace_skeleton_paths(skel, ww, wh)

    eps = 0.8 if detail_mode == "detailed" else 1.0
    norm_paths = []
    for path in raw_paths:
        span = math.hypot(path[-1][0] - path[0][0], path[-1][1] - path[0][1])
        if len(path) < 3 and span < 2.2:
            continue
        simp = douglas_peucker([(float(p[0]), float(p[1])) for p in path], epsilon=eps)
        npts = [[_to_norm(p[0], ww), _to_norm(p[1], wh)] for p in simp]
        if len(npts) >= 2:
            norm_paths.append(npts)

    ordered_paths = _order_paths_nearest_neighbor(norm_paths)
    outline_ops = solid_black_ops + [
        {
            "tool": "brush",
            "size": "medium",
            "colorRgb": [0, 0, 0],
            "points": pts,
            "note": "Nét viền & chi tiết đen",
        }
        for pts in ordered_paths
    ]

    if outline_ops:
        layers.append(
            {
                "index": len(layers),
                "name": "Layer cuối: Đường viền & chi tiết nét đen",
                "purpose": "Vẽ lại toàn bộ đường viền, nếp nhăn và biểu cảm từ ảnh mẫu",
                "operations": outline_ops,
            }
        )

    return {
        "summary": (
            f"Vector hóa chính xác ảnh mẫu thành {len(layers)} Layer "
            f"({sum(len(l['operations']) for l in layers)} thao tác)"
        ),
        "layers": layers,
        "work_grid_size": (ww, wh),
    }


def extract_residual_correction_ops(
    ref_rgb: bytes,
    ref_w: int,
    ref_h: int,
    cur_rgb: bytes,
    cur_w: int,
    cur_h: int,
    palette_rgbs: list[tuple[int, int, int]] | None = None,
    max_ops: int = 80,
) -> list[dict]:
    """
    Thuật toán Residual Verification (Vẽ bù sai khác):
    So sánh ảnh mẫu với Canvas thật hiện tại trên lưới 160px để tìm:
    1) Các mảng màu còn thiếu (tô bù bằng Scanline Brush an toàn, không bao giờ tràn).
    2) Các nét đen bị đứt hoặc thiếu (chỉ vẽ bù những nét đen chưa có trên Canvas trong bán kính 2px).
    """
    side = 160
    rw_rgb, r_dark, ww, wh = downsample_preserving_outlines(
        ref_rgb, ref_w, ref_h, max_side=side
    )
    ref_grid, palette = quantize_to_paint_grid(
        rw_rgb, r_dark, ww, wh, palette_rgbs or []
    )

    # Thu nho Canvas hien tai ve dung luoi ww x wh de so sanh tung pixel
    cw_rgb, c_dark, cw, ch = downsample_preserving_outlines(
        cur_rgb, cur_w, cur_h, max_side=side
    )
    if (cw, ch) != (ww, wh):
        # Resize chuan khop (ww, wh)
        aligned = bytearray(ww * wh * 3)
        aligned_dark = [0] * (ww * wh)
        for y in range(wh):
            sy = min(ch - 1, int((y + 0.5) * ch / wh))
            for x in range(ww):
                sx = min(cw - 1, int((x + 0.5) * cw / ww))
                si = sy * cw + sx
                di = y * ww + x
                aligned[di * 3 : di * 3 + 3] = cw_rgb[si * 3 : si * 3 + 3]
                aligned_dark[di] = c_dark[si]
        cur_grid, _ = quantize_to_paint_grid(
            bytes(aligned), aligned_dark, ww, wh, palette_rgbs or []
        )
    else:
        cur_grid, _ = quantize_to_paint_grid(
            cw_rgb, c_dark, ww, wh, palette_rgbs or []
        )

    ops: list[dict] = []

    # 1. Tim cac vung mau bi thieu (ref != 0 va khac biet ro voi cur)
    missing_color_grid = [0] * (ww * wh)
    for i in range(ww * wh):
        ri = ref_grid[i]
        ci = cur_grid[i]
        if ri != 0 and ri != ci:
            r1, g1, b1 = palette[ri]
            r2, g2, b2 = palette[ci]
            if (abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) >= 75:
                missing_color_grid[i] = ri

    missing_comps = _find_connected_components(
        missing_color_grid, ww, wh, lambda v: v != 0
    )
    missing_comps.sort(key=lambda c: c["area"], reverse=True)
    min_patch_area = max(18, int(ww * wh * 0.002))

    for comp in missing_comps[:6]:
        if comp["area"] < min_patch_area:
            continue
        rgb_color = list(palette[comp["color_idx"]])
        strips = _build_scanline_strips(comp["pixels"], ww, wh, step_y=2)
        for seg in strips:
            if len(ops) >= max_ops // 2:
                break
            ops.append(
                {
                    "tool": "brush",
                    "size": "medium",
                    "colorRgb": rgb_color,
                    "points": seg,
                    "note": "Tô bù vùng màu còn thiếu",
                }
            )

    # 2. Tim cac net den bi dut hoac chua ve tren Canvas (kiem tra ban kinh 2px)
    missing_black = [0] * (ww * wh)
    for y in range(wh):
        for x in range(ww):
            idx = y * ww + x
            if ref_grid[idx] != 0:
                continue
            has_black_near = False
            for dy in range(-2, 3):
                ny = y + dy
                if ny < 0 or ny >= wh:
                    continue
                nrow = ny * ww
                for dx in range(-2, 3):
                    nx = x + dx
                    if 0 <= nx < ww and cur_grid[nrow + nx] == 0:
                        has_black_near = True
                        break
                if has_black_near:
                    break
            if not has_black_near:
                missing_black[idx] = 1

    skel = _zhang_suen_thinning(missing_black, ww, wh)
    raw_paths = _trace_skeleton_paths(skel, ww, wh)
    norm_paths = []
    for path in raw_paths:
        span = math.hypot(path[-1][0] - path[0][0], path[-1][1] - path[0][1])
        if len(path) < 3 and span < 2.2:
            continue
        simp = douglas_peucker([(float(p[0]), float(p[1])) for p in path], epsilon=0.9)
        npts = [[_to_norm(p[0], ww), _to_norm(p[1], wh)] for p in simp]
        if len(npts) >= 2:
            norm_paths.append(npts)

    for pts in _order_paths_nearest_neighbor(norm_paths):
        if len(ops) >= max_ops:
            break
        ops.append(
            {
                "tool": "brush",
                "size": "medium",
                "colorRgb": [0, 0, 0],
                "points": pts,
                "note": "Vẽ bù nét đen còn thiếu",
            }
        )

    return ops

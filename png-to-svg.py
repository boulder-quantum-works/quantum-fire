import sys
from collections import deque
from pathlib import Path
from PIL import Image, ImageFilter


def trace_boundary(grid: list[list[int]], h: int, w: int) -> list[list[tuple[float, float]]]:
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def add_edge(p1: tuple[int, int], p2: tuple[int, int]) -> None:
        edges.setdefault(p1, []).append(p2)

    for y in range(h):
        for x in range(w):
            if grid[y][x] == 1:
                if y == 0 or grid[y - 1][x] == 0:
                    add_edge((x, y), (x + 1, y))
                if x == w - 1 or grid[y][x + 1] == 0:
                    add_edge((x + 1, y), (x + 1, y + 1))
                if y == h - 1 or grid[y + 1][x] == 0:
                    add_edge((x + 1, y + 1), (x, y + 1))
                if x == 0 or grid[y][x - 1] == 0:
                    add_edge((x, y + 1), (x, y))

    loops: list[list[tuple[float, float]]] = []
    while edges:
        start = next(iter(edges))
        curr = start
        loop = [curr]
        while True:
            nxt_list = edges.get(curr)
            if not nxt_list:
                break
            nxt = nxt_list.pop()
            if not nxt_list:
                del edges[curr]
            curr = nxt
            if curr == start:
                break
            loop.append(curr)
        if len(loop) >= 4:
            loops.append([(float(px), float(py)) for px, py in loop])
    return loops


def chaikin_smooth(pts: list[tuple[float, float]], iterations: int = 3) -> list[tuple[float, float]]:
    for _ in range(iterations):
        n = len(pts)
        new_pts = []
        for i in range(n):
            p0 = pts[i]
            p1 = pts[(i + 1) % n]
            new_pts.append((0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]))
            new_pts.append((0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]))
        pts = new_pts
    return pts


def rdp_simplify(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) < 3:
        return pts

    def perp_dist(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx == 0 and dy == 0:
            return ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5
        t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
        proj = (a[0] + t * dx, a[1] + t * dy)
        return ((p[0] - proj[0]) ** 2 + (p[1] - proj[1]) ** 2) ** 0.5

    max_d = 0.0
    idx = 0
    for i in range(1, len(pts) - 1):
        d = perp_dist(pts[i], pts[0], pts[-1])
        if d > max_d:
            max_d = d
            idx = i
    if max_d > eps:
        left = rdp_simplify(pts[: idx + 1], eps)
        right = rdp_simplify(pts[idx:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def png_to_svg(png_path: Path, svg_path: Path) -> None:
    rgba = Image.open(png_path).convert("RGBA")
    # Pad with a 4px white border so edge-touching logos never leak during border flood-fill
    padded = Image.new("RGBA", (rgba.width + 8, rgba.height + 8), (255, 255, 255, 255))
    padded.paste(rgba, (4, 4), rgba)
    img = padded.convert("L")

    max_dim = 600
    if max(img.size) > max_dim:
        scale = max_dim / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.Resampling.LANCZOS)

    img = img.filter(ImageFilter.GaussianBlur(radius=1.2))
    w, h = img.size
    px = img.load()

    # 0 = white/light, 1 = dark/black
    raw = [[1 if px[x, y] < 128 else 0 for x in range(w)] for y in range(h)]

    # Flood-fill outer light background from borders with 2 so inner white letters stay 0
    q = deque()
    for x in range(w):
        if raw[0][x] == 0:
            raw[0][x] = 2
            q.append((x, 0))
        if raw[h - 1][x] == 0:
            raw[h - 1][x] = 2
            q.append((x, h - 1))
    for y in range(h):
        if raw[y][0] == 0:
            raw[y][0] = 2
            q.append((0, y))
        if raw[y][w - 1] == 0:
            raw[y][w - 1] = 2
            q.append((w - 1, y))

    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < w and 0 <= ny < h and raw[ny][nx] == 0:
                raw[ny][nx] = 2
                q.append((nx, ny))

    # Foreground: 1 = black blob (excluding inner white letter holes which are 0)
    fg = [[1 if raw[y][x] == 1 else 0 for x in range(w)] for y in range(h)]
    loops = trace_boundary(fg, h, w)

    path_parts = []
    for loop in loops:
        if len(loop) < 12:
            continue
        smoothed = chaikin_smooth(loop, iterations=3)
        simplified = rdp_simplify(smoothed + [smoothed[0]], eps=0.65)[:-1]
        if len(simplified) < 3:
            continue
        pts = [f"{x:.2f},{y:.2f}" for x, y in simplified]
        path_parts.append("M " + " L ".join(pts) + " Z")

    svg_text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
        f'  <path fill="#000000" fill-rule="evenodd" d="{" ".join(path_parts)}" />\n'
        '</svg>\n'
    )
    svg_path.write_text(svg_text, encoding="utf-8")
    print(f"Saved clean vector SVG: {svg_path}")


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("wurrm.png")
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".svg")
    png_to_svg(src, dst)

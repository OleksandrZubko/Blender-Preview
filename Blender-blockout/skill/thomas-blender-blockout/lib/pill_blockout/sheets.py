"""Contact sheets, lens picker sheets and the top-down plan.

Drawn with what ships inside Blender: numpy for the pixels, OpenImageIO for the files and
Blender's own text drawing (blf) for the labels. Nothing has to be installed.
"""
import math
import os
import numpy as np
from . import geom as g

SHOT_COLOURS = [(230, 60, 60), (40, 120, 235), (20, 160, 80), (235, 150, 0), (150, 70, 220),
                (0, 170, 190), (220, 60, 160), (120, 120, 40)]


# ------------------------------------------------------------------ files
def read_image(path):
    """An image file as a (height, width, 3) uint8 array. Read straight from disk every time:
    the check frames keep their names from build to build, so nothing may be cached."""
    import OpenImageIO as oiio
    inp = oiio.ImageInput.open(path)
    if inp is None:
        raise RuntimeError(f"cannot read {path}: {oiio.geterror()}")
    try:
        px = inp.read_image(0, 0, 0, 3, oiio.UINT8)
    finally:
        inp.close()
    px = np.asarray(px, dtype=np.uint8)
    if px.ndim == 2:
        px = px[:, :, None]
    if px.shape[2] < 3:
        px = np.repeat(px[:, :, :1], 3, axis=2)
    return np.ascontiguousarray(px[:, :, :3])


def write_image(arr, path, quality=90):
    import OpenImageIO as oiio
    h, w = arr.shape[:2]
    spec = oiio.ImageSpec(w, h, 3, "uint8")
    if path.lower().endswith((".jpg", ".jpeg")):
        spec.attribute("Compression", f"jpeg:{quality}")
    buf = oiio.ImageBuf(spec)
    buf.set_pixels(oiio.ROI(0, w, 0, h), np.ascontiguousarray(arr[:, :, :3], dtype=np.uint8))
    if not buf.write(path):
        raise RuntimeError(f"cannot write {path}: {buf.geterror()}")
    return path


def resized(arr, w, h):
    import OpenImageIO as oiio
    sh, sw = arr.shape[:2]
    if (sw, sh) == (w, h):
        return arr
    buf = oiio.ImageBuf(oiio.ImageSpec(sw, sh, 3, "uint8"))
    buf.set_pixels(oiio.ROI(0, sw, 0, sh), np.ascontiguousarray(arr, dtype=np.uint8))
    out = oiio.ImageBufAlgo.resize(buf, roi=oiio.ROI(0, w, 0, h))
    return np.asarray(out.get_pixels(oiio.UINT8), dtype=np.uint8)[:, :, :3]


def text_width(text, size):
    import blf
    blf.size(0, size)
    return blf.dimensions(0, text)[0]


# ------------------------------------------------------------------ canvas
class Canvas:
    """A small drawing surface. Pixel coordinates run from the top left, like the picture."""

    def __init__(self, w, h, bg=(24, 24, 24)):
        self.w, self.h = int(w), int(h)
        self.a = np.empty((self.h, self.w, 3), np.uint8)
        self.a[:] = bg
        self.texts = []

    def _box(self, x0, y0, x1, y1):
        x0, y0 = max(0, int(math.floor(x0))), max(0, int(math.floor(y0)))
        x1, y1 = min(self.w, int(math.ceil(x1))), min(self.h, int(math.ceil(y1)))
        return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None

    def _grid(self, b):
        x0, y0, x1, y1 = b
        ys, xs = np.mgrid[y0:y1, x0:x1]
        return xs + 0.5, ys + 0.5, self.a[y0:y1, x0:x1]

    def rect(self, box, fill=None, outline=None, width=1):
        x0, y0, x1, y1 = box
        if fill is not None:
            b = self._box(x0, y0, x1, y1)
            if b:
                self.a[b[1]:b[3], b[0]:b[2]] = fill
        if outline is not None:
            w = width
            for bx in ((x0, y0, x1, y0 + w), (x0, y1 - w, x1, y1), (x0, y0, x0 + w, y1), (x1 - w, y0, x1, y1)):
                b = self._box(*bx)
                if b:
                    self.a[b[1]:b[3], b[0]:b[2]] = outline

    def paste(self, arr, x, y):
        x, y = int(x), int(y)
        h, w = arr.shape[:2]
        b = self._box(x, y, x + w, y + h)
        if b:
            self.a[b[1]:b[3], b[0]:b[2]] = arr[b[1] - y:b[3] - y, b[0] - x:b[2] - x]

    def polygon(self, pts, fill=None, outline=None, width=1):
        if fill is not None:
            b = self._box(min(p[0] for p in pts), min(p[1] for p in pts),
                          max(p[0] for p in pts) + 1, max(p[1] for p in pts) + 1)
            if b:
                px, py, view = self._grid(b)
                inside = np.zeros(px.shape, bool)
                for i in range(len(pts)):
                    (xa, ya), (xb, yb) = pts[i], pts[(i + 1) % len(pts)]
                    if ya == yb:
                        continue
                    cross = (ya > py) != (yb > py)
                    inside ^= cross & (px < (xb - xa) * (py - ya) / (yb - ya) + xa)
                view[inside] = fill
        if outline is not None:
            self.line(list(pts) + [pts[0]], outline, width)

    def line(self, pts, fill, width=1):
        """A polyline. Points closer than a pixel and a half to the last one drawn are skipped."""
        if len(pts) < 2:
            return
        r = max(width / 2.0, 0.6)
        keep = [pts[0]]
        for p in pts[1:-1]:
            if abs(p[0] - keep[-1][0]) + abs(p[1] - keep[-1][1]) >= 1.5:
                keep.append(p)
        keep.append(pts[-1])
        for (xa, ya), (xb, yb) in zip(keep, keep[1:]):
            b = self._box(min(xa, xb) - r - 1, min(ya, yb) - r - 1, max(xa, xb) + r + 1, max(ya, yb) + r + 1)
            if not b:
                continue
            px, py, view = self._grid(b)
            dx, dy = xb - xa, yb - ya
            ll = dx * dx + dy * dy
            u = np.clip(((px - xa) * dx + (py - ya) * dy) / ll, 0.0, 1.0) if ll > 1e-9 else 0.0
            view[(px - (xa + u * dx)) ** 2 + (py - (ya + u * dy)) ** 2 <= r * r] = fill

    def ellipse(self, cx, cy, r, fill=None, outline=None, width=1):
        b = self._box(cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1)
        if not b:
            return
        px, py, view = self._grid(b)
        d2 = (px - cx) ** 2 + (py - cy) ** 2
        if fill is not None:
            view[d2 <= r * r] = fill
        if outline is not None:
            view[(d2 <= r * r) & (d2 >= (r - width) ** 2)] = outline

    def text(self, xy, text, size=17, fill=(255, 255, 255), bg=None):
        """Text with its top left corner at xy. With bg it sits on a filled label."""
        x, y = xy
        if bg is not None:
            self.rect((x - 4, y - 3, x + text_width(text, size) + 5, y + size * 1.25 + 3), fill=bg)
        self.texts.append((float(x), float(y), str(text), int(size), fill))

    def save(self, path, quality=90):
        if not self.texts:
            return write_image(self.a, path, quality)
        import blf
        import imbuf
        tmp = f"{path}.{os.getpid()}.tmp.png"
        write_image(self.a, tmp)
        ib = imbuf.load(tmp)
        with blf.bind_imbuf(0, ib):
            for x, y, text, size, fill in self.texts:
                blf.size(0, size)
                blf.color(0, fill[0] / 255.0, fill[1] / 255.0, fill[2] / 255.0, 1.0)
                blf.position(0, x, self.h - (y + size * 0.95), 0)      # blf counts from the bottom, baseline first
                blf.draw_buffer(0, text)
        imbuf.write(ib, filepath=tmp)
        ib.free()
        if path.lower().endswith(".png"):
            os.replace(tmp, path)
        else:
            write_image(read_image(tmp), path, quality)
            os.remove(tmp)
        return path


# ------------------------------------------------------------------ sheets
def check_frames(solved, spacing=1.25):
    """Frames to look at: both sides of every cut plus evenly spaced holds."""
    fps, picks = solved["fps"], []
    for sh in solved["shots"]:
        f0, f1 = sh["f0"], sh["f1"]
        n = max(2, int(math.ceil((f1 - f0) / (spacing * fps))) + 1)
        if f1 - f0 >= fps // 2:
            n = max(n, 3)
        fr = {int(round(f0 + (f1 - f0) * i / (n - 1))) for i in range(n)}
        fr |= {f for f in (int(round(float(t) * fps)) + 1 for t in solved.get("check_at") or []) if f0 <= f <= f1}
        picks += [(f, sh) for f in sorted(fr)]         # `check_at` in the shot file adds moments that must be looked at
    return picks


def contact_sheets(solved, frame_dir, out_dir, cols=4, tile_w=480, per_sheet=16, prefix="sheet"):
    picks = check_frames(solved)
    fps = solved["fps"]
    paths = []
    for si in range(0, len(picks), per_sheet):
        chunk = picks[si:si + per_sheet]
        first = read_image(os.path.join(frame_dir, f"f_{chunk[0][0]:04d}.jpg"))
        th = int(round(tile_w * first.shape[0] / first.shape[1]))
        c = min(cols, len(chunk))
        rows = int(math.ceil(len(chunk) / c))
        pad, head = 6, 30
        sheet = Canvas(c * (tile_w + pad) + pad, rows * (th + head + pad) + pad, (24, 24, 24))
        for i, (f, sh) in enumerate(chunk):
            x = pad + (i % c) * (tile_w + pad)
            y = pad + (i // c) * (th + head + pad)
            sheet.paste(resized(read_image(os.path.join(frame_dir, f"f_{f:04d}.jpg")), tile_w, th), x, y + head)
            focal = sh["cam"]["focal"][min(f - sh["f0"], len(sh["cam"]["focal"]) - 1)]
            col = SHOT_COLOURS[(sh["index"] - 1) % len(SHOT_COLOURS)]
            sheet.rect((x, y, x + tile_w, y + head - 2), fill=col)
            tag = "cut in" if f == sh["f0"] and sh["index"] > 1 else "last" if f == sh["f1"] else ""
            sheet.text((x + 6, y + 5), f"S{sh['index']} {sh['name']}  {(f - 1) / fps:.2f} s  f{f}  {focal:.0f} mm  {tag}", 17)
        p = os.path.join(out_dir, f"{prefix}_{si // per_sheet + 1}.jpg")
        sheet.save(p, quality=90)
        paths.append(p)
    return paths


def lens_sheet(frame_dir, lenses, current, out_path, title, cols=4, tile_w=640):
    ims = [(L, read_image(os.path.join(frame_dir, f"lens_{int(L):03d}.jpg"))) for L in lenses]
    th = int(round(tile_w * ims[0][1].shape[0] / ims[0][1].shape[1]))
    c = min(cols, len(ims))
    rows = int(math.ceil(len(ims) / c))
    pad, top = 6, 40
    sheet = Canvas(c * (tile_w + pad) + pad, top + rows * (th + pad) + pad, (24, 24, 24))
    sheet.text((pad + 4, 8), title, 22)
    for i, (L, im) in enumerate(ims):
        x = pad + (i % c) * (tile_w + pad)
        y = top + (i // c) * (th + pad)
        sheet.paste(resized(im, tile_w, th), x, y)
        mark = abs(L - current) < 0.5
        sheet.text((x + 12, y + 10), f"{int(L)} mm" + ("  (in the shot file)" if mark else ""), 26,
                   bg=(200, 40, 40) if mark else (0, 0, 0))
    sheet.save(out_path, quality=90)
    return out_path


def plan(solved, out_path, width=1700):
    """Top-down drawing: set in grey, stand-in paths in their colours, one camera path per shot."""
    pts = []
    for c in solved["cast"]:
        pts += [(p[0], p[1]) for p in c["pos"][::6]]
    for sh in solved["shots"]:
        pts += [(p[0], p[1]) for p in sh["cam"]["pos"][::4]]
    if not pts:
        pts = [(0, 0)]
    x0, x1 = min(p[0] for p in pts) - 3.5, max(p[0] for p in pts) + 3.5
    y0, y1 = min(p[1] for p in pts) - 3.5, max(p[1] for p in pts) + 3.5
    if (x1 - x0) < 0.6 * (y1 - y0):
        m = (0.6 * (y1 - y0) - (x1 - x0)) / 2
        x0 -= m
        x1 += m
    k = width / (x1 - x0)
    H = int((y1 - y0) * k)
    foot = 62
    im = Canvas(width, H + foot, (188, 192, 198))
    X = lambda x: (x - x0) * k
    Y = lambda y: H - (y - y0) * k
    solids = sorted([s for s in solved["solids"] if "roof" not in s["tags"]], key=lambda s: s["c"][2] + s["s"][2] / 2)
    for s in solids:
        hx, hy = s["s"][0] / 2, s["s"][1] / 2
        cs = [g.rot_z((sx * hx, sy * hy, 0), s.get("yaw", 0.0)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        poly = [(X(s["c"][0] + c[0]), Y(s["c"][1] + c[1])) for c in cs]
        top = s["c"][2] + s["s"][2] / 2
        v = int(255 * min(0.92, s["shade"] + (0.18 if top > 1.0 else 0.0) + 0.25))
        im.polygon(poly, fill=(v, v, v), outline=(90, 90, 90) if top > 0.5 else None)
    for c in solved["cast"]:
        col = tuple(int(255 * x) for x in c["colors"][0])
        line = [(X(p[0]), Y(p[1])) for p in c["pos"]]
        if c["moving"]:
            im.line(line, col, 4)
        r = max(5, c["radius"] * k) if c["kind"] == "pill" else max(5, 0.25 * k)
        a, b = line[0], line[-1]
        im.ellipse(a[0], a[1], r, outline=col, width=3)
        im.ellipse(b[0], b[1], r, fill=col, outline=(0, 0, 0))
        hd = g.compass_dir(c["head"][-1])
        im.line([(b[0], b[1]), (b[0] + hd[0] * r * 2.2, b[1] - hd[1] * r * 2.2)], (0, 0, 0), 3)
        im.text((b[0] + r + 4, b[1] - 8), c["id"], 16, bg=(40, 40, 40))
    for sh in solved["shots"]:
        col = SHOT_COLOURS[(sh["index"] - 1) % len(SHOT_COLOURS)]
        cam = sh["cam"]
        line = [(X(p[0]), Y(p[1])) for p in cam["pos"]]
        if len(line) > 1:
            im.line(line, col, 3)
        for idx, solid in ((0, True), (len(line) - 1, False)):
            px, py = line[idx]
            f = cam["fwd"][idx]
            hf, _ = g.fov(cam["focal"][idx], sh["sensor"], solved["aspect"])
            base = math.atan2(f[1], f[0])
            L = 2.2 * k
            for sgn in (-1, 1):
                a = base + sgn * hf / 2
                im.line([(px, py), (px + math.cos(a) * L, py - math.sin(a) * L)], col, 2 if solid else 1)
            r = 7
            if solid:
                im.rect((px - r, py - r, px + r, py + r), fill=col, outline=(0, 0, 0))
            else:
                im.rect((px - r, py - r, px + r, py + r), outline=col, width=2)
        im.text((line[0][0] + 10, line[0][1] + 10), f"S{sh['index']} {sh['lens']} mm", 16, bg=col)
    im.rect((0, H, width, H + foot), fill=(24, 24, 24))
    bar = min(5.0 * k, width - 120)
    im.line([(20, H + 18), (20 + bar, H + 18)], (255, 255, 255), 3)
    im.text((28 + bar, H + 7), "5 m" if bar == 5.0 * k else f"{bar / k:.1f} m", 16)
    im.text((20, H + 32), f"{solved['name']}   north is up   filled square = camera start, open square = camera end, "
            "ring = stand-in start, disc = stand-in end", 16)
    im.save(out_path)
    return out_path

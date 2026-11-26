"""
Предпросмотр моделей блоков/предметов Minecraft без запуска игры: программный рендер
элементов модели (ортографическая камера, затенение граней как в игре) в PNG.

    from mcassets.render import render_model, sheet
    imgs = [render_model(r"...\\resources", "mymod:block/lamp", az=a) for a in (35, 145, 215)]
    sheet(imgs, "preview3d.png", labels=["спереди-слева", "сзади", "спереди-справа"])

Поддерживает: parent (наследование textures/elements), #ссылки на текстуры, uv и rotation
граней, rotation элементов (origin/axis/angle), y/x-поворот blockstate. Не поддерживает:
display, tint (рисуется серым как есть; можно передать tints={индекс: '#rrggbb'}).
Painter's algorithm: при пересекающихся элементах возможны мелкие артефакты сортировки.
"""
import json
import math
import os

from PIL import Image, ImageDraw, ImageFont

SHADE = {"up": 1.0, "down": 0.5, "north": 0.8, "south": 0.8, "east": 0.6, "west": 0.6}


def _load_model(res, mid, depth=0):
    ns, path = mid.split(":", 1) if ":" in mid else ("minecraft", mid)
    f = os.path.join(res, "assets", ns, "models", *path.split("/")) + ".json"
    if not os.path.isfile(f):
        return {"textures": {}, "elements": None}
    with open(f, encoding="utf-8") as fh:
        m = json.load(fh)
    tex = dict(m.get("textures", {}))
    els = m.get("elements")
    if "parent" in m and depth < 8:
        p = _load_model(res, m["parent"], depth + 1)
        merged = dict(p["textures"])
        merged.update(tex)
        tex = merged
        if els is None:
            els = p["elements"]
    return {"textures": tex, "elements": els}


def _texture(res, ref, textures, cache):
    seen = 0
    while ref.startswith("#") and seen < 10:
        ref = textures.get(ref[1:], "")
        seen += 1
    if not ref or ref.startswith("#"):
        return None
    if ref in cache:
        return cache[ref]
    ns, path = ref.split(":", 1) if ":" in ref else ("minecraft", ref)
    f = os.path.join(res, "assets", ns, "textures", *path.split("/")) + ".png"
    img = Image.open(f).convert("RGBA") if os.path.isfile(f) else None
    if img is not None and img.height > img.width:  # анимация: первый кадр
        img = img.crop((0, 0, img.width, img.width))
    cache[ref] = img
    return img


def _rot(p, origin, axis, angle):
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    x, y, z = (p[0] - origin[0], p[1] - origin[1], p[2] - origin[2])
    if axis == "x":
        y, z = y * c - z * s, y * s + z * c
    elif axis == "y":
        x, z = x * c + z * s, -x * s + z * c
    else:
        x, y = x * c - y * s, x * s + y * c
    return (x + origin[0], y + origin[1], z + origin[2])


def _corners(face, f, t):
    x0, y0, z0 = f
    x1, y1, z1 = t
    return {
        "north": [(x1, y1, z0), (x0, y1, z0), (x0, y0, z0), (x1, y0, z0)],
        "south": [(x0, y1, z1), (x1, y1, z1), (x1, y0, z1), (x0, y0, z1)],
        "east": [(x1, y1, z1), (x1, y1, z0), (x1, y0, z0), (x1, y0, z1)],
        "west": [(x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (x0, y0, z0)],
        "up": [(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)],
        "down": [(x0, y0, z1), (x1, y0, z1), (x1, y0, z0), (x0, y0, z0)],
    }[face]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    l = math.sqrt(_dot(a, a)) or 1
    return (a[0] / l, a[1] / l, a[2] / l)


def render_model(res, model_id, az=35, el=30, size=256, y_rot=0, x_rot=0, tints=None, bg=(40, 40, 46, 255),
                 lit=True):
    """
    az — азимут камеры (0 = смотрим на северную грань, 90 = с востока, 180 = с юга);
    el — угол сверху. y_rot/x_rot — поворот как в blockstate. Возвращает PIL.Image size×size.
    """
    m = _load_model(res, model_id)
    els = m["elements"] or []
    cache = {}
    d = (math.sin(math.radians(az)) * math.cos(math.radians(el)), math.sin(math.radians(el)),
         -math.cos(math.radians(az)) * math.cos(math.radians(el)))
    fwd = (-d[0], -d[1], -d[2])
    right = _norm(_cross(fwd, (0, 1, 0)))
    up = _cross(right, fwd)

    polys = []
    for e in els:
        f, t = e["from"], e["to"]
        rot = e.get("rotation")
        for face, spec in e.get("faces", {}).items():
            cs = _corners(face, f, t)
            if rot:
                cs = [_rot(p, rot.get("origin", [8, 8, 8]), rot["axis"], rot.get("angle", 0)) for p in cs]
            if x_rot:
                cs = [_rot(p, (8, 8, 8), "x", -x_rot) for p in cs]
            if y_rot:
                cs = [_rot(p, (8, 8, 8), "y", -y_rot) for p in cs]
            n = _norm(_cross(_sub(cs[1], cs[0]), _sub(cs[3], cs[0])))
            # грань смотрит наружу: (TR-TL)×(BL-TL) направлен внутрь для нашего порядка обхода
            n = (-n[0], -n[1], -n[2])
            if _dot(n, d) <= 1e-6:
                continue
            img = _texture(res, spec.get("texture", ""), m["textures"], cache)
            if img is None:
                continue
            uv = spec.get("uv") or [0, 0, 16, 16]
            fr = spec.get("rotation", 0) // 90
            # освещение по нормали (как в игре: верх светлее, бока темнее)
            shade = 0.5 + 0.5 * max(0, n[1]) + 0.3 * abs(n[2]) + 0.1 * abs(n[0]) if n[1] >= 0 else 0.5
            shade = min(1.0, shade) if lit else 1.0
            if e.get("light_emission") or spec.get("emissivity"):
                shade = 1.0
            depth = sum(_dot(p, d) for p in cs) / 4
            polys.append((depth, cs, img, uv, fr, shade, spec.get("tintindex")))

    # Z-буфер: каждая грань в ортографии — параллелограмм, экран↔(a,b) связаны аффинно,
    # поэтому для каждого пикселя рамки решаем 2×2 и берём ближайшую грань.
    import numpy as np
    ss = 2  # суперсэмплинг — края ровнее
    W = size * ss
    scale = W / 30.0
    color = np.zeros((W, W, 3), dtype=np.float32)
    color[:] = np.array(bg[:3], dtype=np.float32)
    zbuf = np.full((W, W), -1e9, dtype=np.float32)

    def proj(p):
        q = (p[0] - 8, p[1] - 8, p[2] - 8)
        return (W / 2 + _dot(q, right) * scale, W / 2 - _dot(q, up) * scale, _dot(q, d))

    for depth, cs, img, uv, fr, shade, tidx in polys:
        tw, th = img.width, img.height
        u0, v0, u1, v1 = uv[0] * tw / 16, uv[1] * th / 16, uv[2] * tw / 16, uv[3] * th / 16
        quad = cs[-fr:] + cs[:-fr] if fr else cs
        tl, tr, br, bl = [proj(p) for p in quad]
        ex = (tr[0] - tl[0], tr[1] - tl[1])
        ey = (bl[0] - tl[0], bl[1] - tl[1])
        det = ex[0] * ey[1] - ex[1] * ey[0]
        if abs(det) < 1e-6:
            continue
        xs = [tl[0], tr[0], br[0], bl[0]]
        ys = [tl[1], tr[1], br[1], bl[1]]
        x0, x1 = max(0, int(min(xs))), min(W - 1, int(max(xs)) + 1)
        y0, y1 = max(0, int(min(ys))), min(W - 1, int(max(ys)) + 1)
        if x0 > x1 or y0 > y1:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        px_, py_ = gx - tl[0], gy - tl[1]
        a = (px_ * ey[1] - py_ * ey[0]) / det
        b = (ex[0] * py_ - ex[1] * px_) / det
        inside = (a >= 0) & (a <= 1) & (b >= 0) & (b <= 1)
        if not inside.any():
            continue
        z = tl[2] + a * (tr[2] - tl[2]) + b * (bl[2] - tl[2]) + 0.002  # чуть вперёд — оверлеи
        tex = np.asarray(img, dtype=np.float32)
        tu = np.clip(np.floor(u0 + a * (u1 - u0) - (1e-4 if u1 >= u0 else -1e-4)), 0, tw - 1).astype(int)
        tv = np.clip(np.floor(v0 + b * (v1 - v0) - (1e-4 if v1 >= v0 else -1e-4)), 0, th - 1).astype(int)
        if u1 < u0:
            tu = np.clip(np.floor(u0 + a * (u1 - u0) - 1e-4), 0, tw - 1).astype(int)
        if v1 < v0:
            tv = np.clip(np.floor(v0 + b * (v1 - v0) - 1e-4), 0, th - 1).astype(int)
        texel = tex[tv, tu]
        mask = inside & (texel[..., 3] >= 16)
        sub_z = zbuf[y0:y1 + 1, x0:x1 + 1]
        mask &= z > sub_z
        if not mask.any():
            continue
        rgb = texel[..., :3] * shade
        if tidx is not None and tints and tidx in tints:
            tc = tints[tidx].lstrip("#")
            rgb = rgb * np.array([int(tc[i:i + 2], 16) / 255 for i in (0, 2, 4)], dtype=np.float32)
        sub_c = color[y0:y1 + 1, x0:x1 + 1]
        sub_c[mask] = rgb[mask]
        sub_z[mask] = z[mask]

    out = Image.fromarray(np.clip(color, 0, 255).astype("uint8"), "RGB").resize((size, size), Image.LANCZOS)
    return out.convert("RGBA")


def sheet(images, out, labels=None, columns=4):
    """Склеить несколько рендеров в один лист с подписями."""
    w, h = images[0].size
    rows = (len(images) + columns - 1) // columns
    cols = min(columns, len(images))
    lab = 18 if labels else 0
    canvas = Image.new("RGBA", (cols * w, rows * (h + lab)), (28, 28, 32, 255))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("arial.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    for i, img in enumerate(images):
        x, y = (i % cols) * w, (i // cols) * (h + lab)
        canvas.paste(img, (x, y))
        if labels:
            draw.text((x + 4, y + h + 2), labels[i], fill=(230, 200, 120), font=font)
    canvas.save(out)
    return out

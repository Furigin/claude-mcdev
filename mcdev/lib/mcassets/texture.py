"""
Пиксель-арт для модов: спрайты из ASCII-сетки, заливки с шумом, контур, тонировка серых масок,
и превью-лист (увеличенные текстуры на шахматке с подписями) — чтобы посмотреть результат глазами.

    from mcassets.texture import *
    img = ascii_sprite('''
        ....kk..
        ...kLLk.
        ..kLMMk.
        .kMMDk..
        kDDk....
    ''', {"k": "#1b1b1b", "L": "#e8e8f0", "M": "#a8a8b8", "D": "#6a6a7a"}, size=16)
    save(img, assets / "textures/item/thing.png")
    preview([img], out="preview.png")   # потом Read preview.png
"""
import os
import random

from PIL import Image, ImageDraw

TRANSPARENT = (0, 0, 0, 0)


def rgba(c, a=255):
    """'#rrggbb' | '#rrggbbaa' | (r,g,b) | (r,g,b,a) → (r,g,b,a)."""
    if isinstance(c, str):
        c = c.lstrip("#")
        if len(c) == 6:
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (a,)
        if len(c) == 8:
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4, 6))
        raise ValueError(c)
    return tuple(c) + ((a,) if len(c) == 3 else ())


def shade(c, f):
    """Оттенок: f < 1 темнее, f > 1 светлее (альфа сохраняется)."""
    r, g, b, a = rgba(c)
    return (max(0, min(255, int(r * f))), max(0, min(255, int(g * f))), max(0, min(255, int(b * f))), a)


def ramp(base, steps=5, lo=0.55, hi=1.35):
    """Палитра-лесенка от тёмного к светлому вокруг базового цвета (для объёма)."""
    return [shade(base, lo + (hi - lo) * i / (steps - 1)) for i in range(steps)]


def new(w=16, h=None, fill=TRANSPARENT):
    return Image.new("RGBA", (w, h or w), rgba(fill) if fill != TRANSPARENT else fill)


def ascii_sprite(art, palette, size=None, offset=(0, 0)):
    """
    Спрайт из текстовой сетки: символ → цвет из palette, '.' и ' ' внутри строки — прозрачно.
    Отступы слева убираются автоматически. size — итоговый холст (спрайт кладётся по offset).
    """
    lines = [l.rstrip() for l in art.strip("\n").splitlines()]
    lines = [l for l in lines if l.strip()]
    indent = min(len(l) - len(l.lstrip()) for l in lines)
    lines = [l[indent:] for l in lines]
    w = max(len(l) for l in lines)
    h = len(lines)
    img = new(size or max(w, h), size or max(w, h)) if size else new(w, h)
    px = img.load()
    for y, row in enumerate(lines):
        for x, ch in enumerate(row):
            if ch in ". " or ch not in palette:
                continue
            px[x + offset[0], y + offset[1]] = rgba(palette[ch])
    return img


def noise_fill(img, color, seed=1, spread=0.06, mask=None):
    """Залить цветом с лёгким шумом яркости (без «пластика»). mask — залить только непрозрачное mask."""
    rnd = random.Random(seed)
    px = img.load()
    mp = mask.load() if mask is not None else None
    for y in range(img.height):
        for x in range(img.width):
            if mp is not None and mp[x, y][3] == 0:
                continue
            px[x, y] = shade(color, 1 + rnd.uniform(-spread, spread))
    return img


def outline(img, color="#000000", diagonal=False):
    """Контур в 1 px вокруг непрозрачных пикселей (снаружи)."""
    src = img.copy()
    s = src.load()
    px = img.load()
    c = rgba(color)
    dirs = [(1, 0), (-1, 0), (0, 1), (0, -1)] + ([(1, 1), (-1, -1), (1, -1), (-1, 1)] if diagonal else [])
    for y in range(img.height):
        for x in range(img.width):
            if s[x, y][3] != 0:
                continue
            for dx, dy in dirs:
                nx, ny = x + dx, y + dy
                if 0 <= nx < img.width and 0 <= ny < img.height and s[nx, ny][3] != 0:
                    px[x, y] = c
                    break
    return img


def gradient(img, top, bottom, mask=None, horizontal=False):
    """Вертикальный (или горизонтальный) градиент по непрозрачным пикселям mask (или всему холсту)."""
    a, b = rgba(top), rgba(bottom)
    px = img.load()
    mp = (mask or img).load()
    n = (img.width if horizontal else img.height) - 1 or 1
    for y in range(img.height):
        for x in range(img.width):
            if mask is not None and mp[x, y][3] == 0:
                continue
            t = (x if horizontal else y) / n
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(4))
    return img


def tint(gray, color):
    """Тонировать серую маску цветом (яркость пикселя × цвет), альфа сохраняется — как палитры тримов."""
    c = rgba(color)
    out = gray.copy()
    px = out.load()
    for y in range(out.height):
        for x in range(out.width):
            r, g, b, a = px[x, y]
            if a:
                l = (r + g + b) / 765
                px[x, y] = (int(c[0] * l), int(c[1] * l), int(c[2] * l), a)
    return out


def palette_swap(img, mapping):
    """Заменить цвета по словарю {'#старый': '#новый'} (перекраска вариантов предмета)."""
    m = {rgba(k)[:3]: rgba(v) for k, v in mapping.items()}
    out = img.copy()
    px = out.load()
    for y in range(out.height):
        for x in range(out.width):
            p = px[x, y]
            if p[3] and p[:3] in m:
                px[x, y] = m[p[:3]][:3] + (p[3],)
    return out


def rect(img, x0, y0, x1, y1, color, fill=True):
    d = ImageDraw.Draw(img)
    (d.rectangle if fill else d.rectangle)([x0, y0, x1, y1], fill=rgba(color) if fill else None,
                                          outline=None if fill else rgba(color))
    return img


def line(img, x0, y0, x1, y1, color):
    ImageDraw.Draw(img).line([x0, y0, x1, y1], fill=rgba(color))
    return img


def save(img, path):
    path = str(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img.save(path)
    return path


def preview(items, out="preview.png", scale=8, columns=6, labels=None):
    """
    Лист предпросмотра: текстуры увеличены без сглаживания на шахматке, с подписями.
    items — Image или пути к PNG. Потом открыть out Read-тулом (картинка видна модели).
    """
    imgs, names = [], []
    for i, it in enumerate(items):
        if isinstance(it, (str, os.PathLike)):
            imgs.append(Image.open(it).convert("RGBA"))
            names.append(os.path.basename(str(it)))
        else:
            imgs.append(it.convert("RGBA"))
            names.append(labels[i] if labels else str(i))
    if labels:
        names = labels
    cw = max(im.width for im in imgs) * scale
    ch = max(im.height for im in imgs) * scale
    cols = max(1, min(columns, len(imgs)))
    rows = (len(imgs) + cols - 1) // cols
    pad, lab = 6, 14
    sheet = Image.new("RGBA", (cols * (cw + pad) + pad, rows * (ch + pad + lab) + pad), (40, 40, 46, 255))
    d = ImageDraw.Draw(sheet)
    for i, im in enumerate(imgs):
        x = pad + (i % cols) * (cw + pad)
        y = pad + (i // cols) * (ch + pad + lab)
        cell = Image.new("RGBA", (cw, ch))
        cd = ImageDraw.Draw(cell)
        s = max(4, scale)
        for yy in range(0, ch, s):
            for xx in range(0, cw, s):
                cd.rectangle([xx, yy, xx + s - 1, yy + s - 1],
                             fill=(200, 200, 200, 255) if (xx // s + yy // s) % 2 else (160, 160, 160, 255))
        big = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        cell.alpha_composite(big, (0, 0))
        sheet.alpha_composite(cell, (x, y))
        d.text((x, y + ch + 1), names[i][:24], fill=(255, 230, 120, 255))
    sheet.save(out)
    return out

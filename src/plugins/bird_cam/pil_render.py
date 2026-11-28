"""Draw Bird Cam layouts directly with Pillow instead of screenshotting HTML in Chromium.

Chromium takes 15-20 s per render on a Pi Zero 2 W; Pillow takes well under a second.
Each function mirrors the matching template in render/ (positions are the same CSS
percentages), so the HTML templates remain the reference and the fallback.
"""
import math
import os
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from utils.app_utils import resolve_path

FONT_DIR = resolve_path(os.path.join("static", "fonts"))
CSS_BASE_FONT_PX = 16  # browser default font size the templates' em units are relative to


def _font(filename, size):
    return ImageFont.truetype(os.path.join(FONT_DIR, filename), size)


def _cover(img, width, height):
    """CSS background-size: cover; background-position: top center."""
    scale = max(width / img.width, height / img.height)
    size = (math.ceil(img.width * scale), math.ceil(img.height * scale))
    img = img.resize(size, Image.BILINEAR)  # closest to Chromium's background scaling
    left = (img.width - width) // 2
    return img.crop((left, 0, left + width, height))


def _contain_no_upscale(img, box_w, box_h):
    """<img> with max-width/max-height: 100%: shrink to fit the box, never enlarge."""
    scale = min(1.0, box_w / img.width, box_h / img.height)
    if scale < 1.0:
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                         Image.LANCZOS)
    return img


def _baseline_offset(font, line_height):
    """Distance from the top of a CSS line box to the text baseline (half-leading model)."""
    ascent, descent = font.getmetrics()
    content = ascent + descent
    return (line_height - content) / 2 + ascent


_ADVANCE_SCALE = 10


def _advance(font, ch, _cache={}):
    """Advance width of `ch` as Chromium on the Pi lays it out: the exact (unhinted) width
    rounded up to a whole pixel (matches its measured widths to within 1 px for every
    printable character). Pillow's own getlength rounds differently, which adds up to
    several pixels per line and changes where a long bird name is cut off."""
    key = (font.path, font.size, ch)
    if key not in _cache:
        big = _font_at(font.path, font.size * _ADVANCE_SCALE)
        exact = big.getlength(ch) / _ADVANCE_SCALE
        hinted = font.getlength(ch)
        # Some glyphs (Dogica's '…') measure nonsensically at the large size: trust the real size.
        _cache[key] = hinted if abs(exact - hinted) > 2 else math.ceil(exact - 1e-6)
    return _cache[key]


def _font_at(path, size, _cache={}):
    if (path, size) not in _cache:
        _cache[(path, size)] = ImageFont.truetype(path, size)
    return _cache[(path, size)]


def _width(font, text):
    return sum(_advance(font, ch) for ch in text)


def _draw_runs_with_ellipsis(draw, x, baseline, runs, max_width, ellipsis_font, fill):
    """Draw (text, font) runs on one line; like CSS `white-space: nowrap; text-overflow:
    ellipsis`, cut at the last character that leaves room for '…' if the line is too wide."""
    if sum(_width(font, text) for text, font in runs) > max_width:
        room = max_width - _advance(ellipsis_font, "…")
        cut, used = [], 0.0
        for text, font in runs:
            kept = ""
            for ch in text:
                if used + _advance(font, ch) > room:
                    break
                kept += ch
                used += _advance(font, ch)
            cut.append((kept, font))
            if kept != text:
                break
        runs = cut + [("…", ellipsis_font)]
    for text, font in runs:
        for ch in text:
            draw.text((round(x), baseline), ch, font=font, fill=fill, anchor="ls")
            x += _advance(font, ch)


def render_pokemon(dimensions, background_path, bird_image_bytes, bird_name):
    """Mirror of render/pokemon.html."""
    w, h = dimensions
    canvas = Image.new("RGB", (w, h), "#b0b0a0")

    with Image.open(background_path) as bg:
        canvas.paste(_cover(bg.convert("RGB"), w, h), (0, 0))

    # .bird-zone: top 2%, right 3%, 42% x 52%; photo centred inside, never upscaled.
    if bird_image_bytes:
        with Image.open(BytesIO(bird_image_bytes)) as src:
            bird = src.convert("RGBA")
        zone_w, zone_h = 0.42 * w, 0.52 * h
        zone_x, zone_y = w - 0.03 * w - zone_w, 0.02 * h
        bird = _contain_no_upscale(bird, zone_w, zone_h)
        px = round(zone_x + (zone_w - bird.width) / 2)
        py = round(zone_y + (zone_h - bird.height) / 2)
        canvas.paste(bird, (px, py), bird)

    # .dialog-box: inset 8px, top at 68% + 5px, white, padding 2% / 5% of the width.
    box_top = 0.68 * h + 5
    box = (8, box_top, w - 8, h - 8)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((box[0], round(box[1]), box[2] - 1, box[3] - 1), fill="#ffffff")

    pad_v, pad_h = 0.02 * w, 0.05 * w
    size = 2.1 * CSS_BASE_FONT_PX
    line_h = 1.65 * size
    regular = _font("dogicapixel.ttf", size)
    bold = _font("dogicapixelbold.ttf", size)

    inner_h = (box[3] - box[1]) - 2 * pad_v
    top = box[1] + pad_v + (inner_h - 2 * line_h) / 2  # flex column, justify-content: center
    left = box[0] + pad_h
    max_w = (box[2] - box[0]) - 2 * pad_h
    lines = [
        [("Wild ", regular), (bird_name or "???", bold)],
        [("appeared!", regular)],
    ]
    for i, runs in enumerate(lines):
        baseline = top + i * line_h + _baseline_offset(regular, line_h)
        _draw_runs_with_ellipsis(draw, left, round(baseline), runs, max_w, regular, "#181818")
    return canvas

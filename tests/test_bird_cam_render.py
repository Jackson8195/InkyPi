"""Bird Cam's Pillow renderer (used instead of Chromium for the pokemon theme)."""
import os
import sys
from io import BytesIO

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from plugins.bird_cam import pil_render  # noqa: E402

BG = os.path.join(os.path.dirname(__file__), "..", "src", "plugins", "bird_cam", "render", "pokemontemplate.png")


def _png(size, color):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_renders_at_display_size_with_and_without_photo():
    for data in (_png((640, 360), "green"), None):
        img = pil_render.render_pokemon((800, 480), BG, data, "Blue Jay")
        assert img.size == (800, 480) and img.mode == "RGB"


def test_photo_is_centred_in_zone_and_not_upscaled():
    img = pil_render.render_pokemon((800, 480), BG, _png((100, 50), (255, 0, 0)), "Blue Jay")
    # zone: x 440..776, y 9.6..259.2 -> 100x50 photo centred at (608, 134)
    assert img.getpixel((608, 134)) == (255, 0, 0)
    assert img.getpixel((555, 134)) != (255, 0, 0)  # 53 px left of centre: outside a 100 px photo


def test_long_names_are_cut_with_an_ellipsis():
    font = pil_render._font("dogicapixelbold.ttf", 33.6)
    regular = pil_render._font("dogicapixel.ttf", 33.6)
    drawn = []

    class FakeDraw:
        def text(self, xy, text, **kw):
            drawn.append(text)

    pil_render._draw_runs_with_ellipsis(
        FakeDraw(), 52, 380, [("Wild ", regular), ("Red-breasted Nuthatch", font)], 704, regular, "#000")
    # Matches Chromium's cut on the Pi: "Wild Red-breasted Nut…"
    assert "".join(drawn) == "Wild Red-breasted Nut…"


def test_transparent_png_keeps_its_transparency():
    from plugins.bird_cam.bird_cam import _resize_image_bytes
    src = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    src.paste((200, 0, 0, 255), (150, 150, 250, 250))
    buf = BytesIO(); src.save(buf, format="PNG")

    data, mime = _resize_image_bytes(buf.getvalue(), (800, 480))
    assert mime == "image/png"
    out = pil_render.render_pokemon((800, 480), BG, data, "Blue Jay")
    template = pil_render.render_pokemon((800, 480), BG, None, "Blue Jay")
    # Corner of the 400x400 image (zone centre 608,134 -> image spans 483..733 at 250 px): template shows through.
    assert out.getpixel((490, 20)) == template.getpixel((490, 20))
    assert out.getpixel((608, 134)) == (200, 0, 0)

    jpeg, mime = _resize_image_bytes(buf.getvalue(), (800, 480), output_format="JPEG")
    with Image.open(BytesIO(jpeg)) as im:
        assert min(im.convert("RGB").getpixel((5, 5))) > 240  # white, not black

"""Bird Cam reuses a styled image for the same photo + settings instead of calling Replicate again."""
import os
import sys
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from plugins.bird_cam import bird_cam  # noqa: E402
from plugins.bird_cam.bird_cam import BirdCam, _ai_cache_key, _ai_cache_load, _ai_cache_save  # noqa: E402

from io import BytesIO  # noqa: E402
from PIL import Image  # noqa: E402


def _jpg(color):
    buf = BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_key_changes_with_photo_and_settings():
    a, b = _jpg("red"), _jpg("blue")
    base = _ai_cache_key(a, model="flux-2-pro", prompt="p", quality=None, size=[800, 480])
    assert base == _ai_cache_key(a, model="flux-2-pro", prompt="p", quality=None, size=[800, 480])
    assert base != _ai_cache_key(b, model="flux-2-pro", prompt="p", quality=None, size=[800, 480])
    assert base != _ai_cache_key(a, model="gpt-image-2", prompt="p", quality=None, size=[800, 480])
    assert base != _ai_cache_key(a, model="flux-2-pro", prompt="q", quality=None, size=[800, 480])


def test_cache_round_trip_and_trim(tmp_path, monkeypatch):
    monkeypatch.setattr(bird_cam, "_AI_CACHE_MAX_ENTRIES", 2)
    assert _ai_cache_load("missing", str(tmp_path)) is None
    for i in range(3):
        _ai_cache_save(f"k{i}", b"x%d" % i, "image/png", str(tmp_path))
        os.utime(tmp_path / f"k{i}.img", (i, i))
    _ai_cache_save("k3", b"x3", "image/jpeg", str(tmp_path))
    assert _ai_cache_load("k3", str(tmp_path)) == (b"x3", "image/jpeg")
    assert len(list(tmp_path.glob("*.img"))) == 2


def _run(plugin, photo):
    def fake_get(url, params=None, timeout=None):
        if url.endswith("/api/stats"):
            return SimpleNamespace(status_code=200, json=lambda: {}, raise_for_status=lambda: None)
        if url.endswith("/api/bird_counts_raw"):
            return SimpleNamespace(status_code=200, json=lambda: {})
        if url.endswith("/api/best_image"):
            return SimpleNamespace(status_code=200, json=lambda: {"filename": "img-BlueJay_90_1.jpg", "bird": "Blue Jay"})
        return SimpleNamespace(status_code=200, content=photo)

    device = mock.Mock()
    device.get_resolution.return_value = (800, 480)
    device.get_config.return_value = "horizontal"
    device.load_env_key.return_value = "token"
    settings = {"host": "1.2.3.4", "ai_enhance": "true", "theme": "pokemon"}
    with mock.patch.object(bird_cam.requests, "get", side_effect=fake_get), \
         mock.patch.object(bird_cam, "read_witty_status", return_value={}), \
         mock.patch.object(bird_cam, "get_total_runtime", return_value=0), \
         mock.patch.object(bird_cam, "get_battery_uptime", return_value=0):
        return plugin.generate_image(settings, device)


def test_same_photo_twice_calls_replicate_once(tmp_path, monkeypatch):
    monkeypatch.setattr(bird_cam, "AI_CACHE_DIR", str(tmp_path))
    plugin = BirdCam.__new__(BirdCam)
    plugin.render_dir = os.path.join(os.path.dirname(bird_cam.__file__), "render")
    styled = _jpg("green")
    with mock.patch.object(BirdCam, "apply_ai_style", return_value=(styled, "image/jpeg")) as ai:
        _run(plugin, _jpg("red"))
        _run(plugin, _jpg("red"))
        assert ai.call_count == 1
        _run(plugin, _jpg("blue"))
        assert ai.call_count == 2

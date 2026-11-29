from plugins.base_plugin.base_plugin import BasePlugin
from plugins.bird_cam import pil_render
from utils.uptime_tracker import get_total_runtime, get_battery_uptime, read_witty_status, vin_to_percent
from PIL import Image
from io import BytesIO
import replicate
import requests
import logging
import base64
import hashlib
import json
import time
import re
import os

logger = logging.getLogger(__name__)

THEMES = ['field_notes', 'night_watch', 'minimal', 'pokemon']

_MAX_AI_INPUT_SIZE = (768, 768)

# Styled results kept on disk (survives Witty Pi power cycles) so the same photo with the
# same AI settings is never sent to Replicate twice.
AI_CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "config", "bird_cam_ai_cache")
_AI_CACHE_MAX_ENTRIES = 20


def _ai_cache_key(img_bytes, **params):
    h = hashlib.sha256(img_bytes)
    h.update(json.dumps(params, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _ai_cache_load(key, cache_dir=None):
    path = os.path.join(cache_dir or AI_CACHE_DIR, key)
    try:
        with open(path + ".json", encoding="utf-8") as f:
            mime = json.load(f)["mime"]
        with open(path + ".img", "rb") as f:
            data = f.read()
    except (OSError, ValueError, KeyError):
        return None
    os.utime(path + ".img")  # mark as recently used
    return data, mime


def _ai_cache_save(key, data, mime, cache_dir=None):
    cache_dir = cache_dir or AI_CACHE_DIR
    try:
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, key)
        with open(path + ".img", "wb") as f:
            f.write(data)
        with open(path + ".json", "w", encoding="utf-8") as f:
            json.dump({"mime": mime}, f)
        images = sorted(
            (e for e in os.scandir(cache_dir) if e.name.endswith(".img")),
            key=lambda e: e.stat().st_mtime, reverse=True,
        )
        for old in images[_AI_CACHE_MAX_ENTRIES:]:
            for ext in (".img", ".json"):
                try:
                    os.remove(old.path[:-4] + ext)
                except OSError:
                    pass
    except OSError as e:
        logger.warning("BirdCam AI: could not write cache: %s", e)


def _resize_image_bytes(img_bytes, max_size, output_format=None, flatten_alpha=False, jpeg_quality=85):
    with Image.open(BytesIO(img_bytes)) as img:
        image = img.copy()

    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")

    image.thumbnail(max_size, Image.LANCZOS)

    if flatten_alpha and "A" in image.getbands():
        flattened = Image.new("RGB", image.size, "white")
        flattened.paste(image, mask=image.getchannel("A"))
        image = flattened

    image_format = output_format or ("PNG" if "A" in image.getbands() else "JPEG")
    if image.mode == "RGBA" and image_format != "PNG":
        # JPEG has no alpha: put transparent areas on white (a plain convert turns them black).
        flattened = Image.new("RGB", image.size, "white")
        flattened.paste(image, mask=image.getchannel("A"))
        image = flattened
    mime = "image/png" if image_format == "PNG" else "image/jpeg"

    buffer = BytesIO()
    save_kwargs = {"format": image_format}
    if image_format == "JPEG":
        save_kwargs.update({"quality": jpeg_quality, "subsampling": 0})
    image.save(buffer, **save_kwargs)
    return buffer.getvalue(), mime


class BirdCam(BasePlugin):

    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        template_params['themes'] = THEMES
        template_params['master_bird_list'] = self._load_master_bird_list()
        return template_params

    def _load_master_bird_list(self):
        path = os.path.join(os.path.dirname(__file__), 'bird_list', 'inat_bird_labels.txt')
        birds = []
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                m = re.search(r'\(([^)]+)\)$', line.strip())
                if m:
                    birds.append(m.group(1))
        return sorted(birds)

    def generate_image(self, settings, device_config):
        host = settings.get('host', '').strip()
        port = settings.get('port', '5000').strip() or '5000'
        ai_enhance = settings.get('ai_enhance') == 'true'
        theme = settings.get('theme', 'field_notes')

        if not host:
            raise RuntimeError("Bird cam host IP is required.")

        base_url = f"http://{host}:{port}"
        logger.info(
            "BirdCam: starting generate_image host=%s port=%s theme=%s ai_enhance=%s",
            host, port, theme, ai_enhance,
        )

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        try:
            stats_resp = requests.get(f"{base_url}/api/stats", timeout=5)
            stats_resp.raise_for_status()
            stats = stats_resp.json()
        except requests.exceptions.ConnectionError:
            raise RuntimeError(f"Cannot reach bird cam at {host}:{port}. Check host and network.")
        except requests.exceptions.Timeout:
            raise RuntimeError("Bird cam request timed out. Check host and network.")
        except requests.exceptions.RequestException as e:
            logger.error(f"Bird cam /api/stats failed: {e}")
            raise RuntimeError("Failed to fetch bird cam stats, please check logs.")

        counts = {}
        top_birds = []
        try:
            counts_resp = requests.get(f"{base_url}/api/bird_counts_raw", timeout=5)
            if counts_resp.status_code == 200:
                counts = counts_resp.json()
                top_birds = sorted(counts.items(), key=lambda x: x[1], reverse=True)[:5]
        except requests.exceptions.RequestException as e:
            logger.error(f"Bird cam /api/bird_counts_raw failed: {e}")

        filter_mode = settings.get('filterMode', 'all')
        visitor_mode = settings.get('visitor_mode', 'highest_score')
        bird_filters = settings.get('bird_filter[]', [])
        if isinstance(bird_filters, str):
            bird_filters = [bird_filters] if bird_filters else []
        if filter_mode == 'all':
            # The settings form saves both species lists whatever the mode; "any bird" must ignore them.
            bird_filters = []

        bird_excludes = settings.get('bird_exclude[]', [])
        if isinstance(bird_excludes, str):
            bird_excludes = [bird_excludes] if bird_excludes else []

        if filter_mode == 'exclude' and bird_excludes and counts:
            exclude_set = set(bird_excludes)
            bird_filters = [b for b in counts.keys() if b not in exclude_set]

        latest_bird = None
        bird_score = None
        img_b64 = None
        img_bytes = None
        img_bytes_raw = None
        filename = None

        specific_filename = settings.get('specific_filename', '').strip()
        if filter_mode == 'specific_photo' and specific_filename:
            filename = specific_filename
            # Parse bird name and score from img-BirdName_score_timestamp.ext
            base = filename.rsplit('.', 1)[0]
            if base.startswith('img-'):
                base = base[4:]
            parts = base.split('_')
            if len(parts) >= 2:
                raw_name = parts[0]
                try:
                    bird_score = int(parts[1])
                except ValueError:
                    pass
                latest_bird = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', raw_name)
            logger.info("BirdCam: specific photo filename=%s bird=%s score=%s", filename, latest_bird, bird_score)
            try:
                img_resp = requests.get(f"{base_url}/images/{filename}", timeout=10)
                if img_resp.status_code == 200:
                    img_bytes_raw = img_resp.content
                    img_bytes, mime = _resize_image_bytes(img_bytes_raw, dimensions)
                    img_b64 = f"data:{mime};base64,{base64.b64encode(img_bytes).decode()}"
            except requests.exceptions.RequestException as e:
                logger.error(f"Bird cam specific image fetch failed: {e}")
        else:
            try:
                params = [('birds[]', b) for b in bird_filters] if bird_filters else []
                image_endpoint = "/api/latest_image" if visitor_mode == 'most_recent' else "/api/best_image"
                latest_resp = requests.get(f"{base_url}{image_endpoint}", params=params, timeout=5)
                if latest_resp.status_code == 200:
                    latest_data = latest_resp.json()
                    filename = latest_data.get('filename')
                    latest_bird = latest_data.get('bird')
                    if filename:
                        parts = filename.rsplit('_', 2)
                        if len(parts) == 3:
                            try:
                                bird_score = int(parts[1])
                            except ValueError:
                                pass
                    logger.info("BirdCam: latest image filename=%s bird=%s score=%s", filename, latest_bird, bird_score)
                    if filename:
                        img_resp = requests.get(f"{base_url}/images/{filename}", timeout=10)
                        if img_resp.status_code == 200:
                            img_bytes_raw = img_resp.content
                            img_bytes, mime = _resize_image_bytes(img_bytes_raw, dimensions)
                            img_b64 = f"data:{mime};base64,{base64.b64encode(img_bytes).decode()}"
            except requests.exceptions.RequestException as e:
                logger.error(f"Bird cam image fetch failed: {e}")

        ai_style = settings.get('ai_style', 'colored pencil').strip() or 'colored pencil'
        ai_model = settings.get('ai_model', 'flux-2-pro')
        ai_quality = settings.get('ai_quality', 'medium')
        if ai_enhance and img_bytes_raw:
            api_key = device_config.load_env_key("REPLICATE_API_TOKEN")
            if api_key:
                try:
                    started_at = time.monotonic()
                    ai_prompt_suffix = settings.get('ai_prompt_suffix', '').strip()
                    pokemon_prompt = (
                        "Depict this bird as a pokemon sprite. "
                        "Keep its composition as much as possible but alter the colors to show high contrast. "
                        "Do not alter its position or features. "
                        "Remove the background and make it white."
                    ) if theme == 'pokemon' else None
                    prompt = BirdCam.build_ai_prompt(ai_style, ai_prompt_suffix, pokemon_prompt)
                    cache_key = _ai_cache_key(
                        img_bytes_raw, model=ai_model, prompt=prompt,
                        quality=ai_quality if ai_model == "gpt-image-2" else None,
                        size=list(dimensions),
                    )
                    cached = _ai_cache_load(cache_key)
                    if cached:
                        img_bytes, mime = cached
                        logger.info("BirdCam AI: same photo and settings as before (%s); reusing cached result, no Replicate call", filename)
                    else:
                        img_bytes, mime = BirdCam.apply_ai_style(
                            api_key, img_bytes_raw, ai_style,
                            bird_name=latest_bird, output_size=dimensions,
                            ai_model=ai_model, prompt_suffix=ai_prompt_suffix,
                            base_prompt=pokemon_prompt, quality=ai_quality,
                        )
                        _ai_cache_save(cache_key, img_bytes, mime)
                        logger.info("BirdCam: AI styling completed in %.2fs", time.monotonic() - started_at)
                    img_b64 = f"data:{mime};base64,{base64.b64encode(img_bytes).decode()}"
                except Exception as e:
                    logger.error(f"AI image enhancement failed: {e}")
            else:
                logger.warning("AI enhancement enabled but REPLICATE_API_TOKEN not configured.")

        witty_status = read_witty_status()
        vin = witty_status.get('vin')

        if theme not in THEMES:
            theme = 'field_notes'

        template_params = {
            "stats": stats,
            "bird_name": latest_bird,
            "bird_score": bird_score,
            "img_b64": img_b64,
            "filter_active": bool(bird_filters) or filter_mode == 'specific_photo',
            "bird_filters": bird_filters,
            "battery_percent": vin_to_percent(vin) if vin else 0,
            "battery_voltage": vin if vin else None,
            "total_uptime": get_total_runtime(),
            "battery_uptime": get_battery_uptime(),
            "filename": filename,
            "top_birds": top_birds,
            "theme": theme,
            "visitor_mode": visitor_mode,
            "plugin_settings": settings,
        }

        logger.info("BirdCam: rendering HTML image bird=%s has_img=%s theme=%s", latest_bird, bool(img_b64), theme)

        if theme == 'pokemon':
            bg_path = os.path.join(self.render_dir, 'pokemontemplate.png')
            # Pillow draws this layout in well under a second; Chromium takes 15-20 s on a Pi Zero.
            try:
                started_at = time.monotonic()
                image = pil_render.render_pokemon(
                    dimensions, bg_path, img_bytes if img_b64 else None, latest_bird)
                logger.info("BirdCam: drew pokemon theme with Pillow in %.2fs", time.monotonic() - started_at)
                return image
            except Exception:
                logger.exception("BirdCam: Pillow render failed; falling back to Chromium")
            template_params['bg_image_path'] = bg_path
            return self.render_image(dimensions, "pokemon.html", None, template_params)

        return self.render_image(dimensions, "bird_cam.html", "bird_cam.css", template_params)

    @staticmethod
    def build_ai_prompt(style, prompt_suffix="", base_prompt=None):
        bg_instruction = "Change the background to blank white #FFFFFF"
        prompt = base_prompt or (
            f"Draw the bird exactly as is but in the style of {style}. "
            f"{bg_instruction} while keeping the bird and the feeder perch in the exact same position. "
            f"The bird should be preserved exactly as is relative to its position in the image and feeder. "
            f"Preserve colors of the bird, its plumage should be accurate to the real life source image. "
            f"Use high detail, it should be a professional looking portrait."
        )
        if prompt_suffix:
            prompt = f"{prompt} {prompt_suffix}"
        return prompt

    @staticmethod
    def apply_ai_style(api_key, img_bytes, style, bird_name=None, output_size=None, ai_model="flux-2-pro", prompt_suffix="", base_prompt=None, quality="medium"):
        logger.info("BirdCam AI: starting model=%s style=%s quality=%s bird=%s input_bytes=%s", ai_model, style, quality, bird_name, len(img_bytes))

        prepared_bytes, _ = _resize_image_bytes(img_bytes, _MAX_AI_INPUT_SIZE, output_format="JPEG", jpeg_quality=90)

        buf = BytesIO(prepared_bytes)
        buf.name = "bird.jpg"
        prompt = BirdCam.build_ai_prompt(style, prompt_suffix, base_prompt)
        client = replicate.Client(api_token=api_key)
        if ai_model == "flux-kontext-pro":
            target = output_size or _MAX_AI_INPUT_SIZE
            logger.info("BirdCam AI: sending request to flux-kontext-pro prompt=%r target=%s", prompt, target)
            output = client.run(
                "black-forest-labs/flux-kontext-pro",
                input={
                    "prompt": prompt,
                    "input_image": buf,
                    "aspect_ratio": "match_input_image",
                    "output_width": target[0],
                    "output_height": target[1],
                    "output_format": "jpg",
                    "safety_tolerance": 2,
                    "prompt_upsampling": False,
                },
            )
            logger.info("BirdCam AI: Replicate flux-kontext-pro completed")
        elif ai_model == "gpt-image-2":
            w, h = output_size if output_size else (1024, 1024)
            if w > 1024 or h > 1024:
                size = "1536x1024" if w >= h else "1024x1536"
            else:
                size = "1024x1024"
            logger.info("BirdCam AI: sending request to gpt-image-2 prompt=%r size=%s quality=%s", prompt, size, quality)
            output = client.run(
                "openai/gpt-image-2",
                input={
                    "prompt": prompt,
                    "input_images": [buf],
                    "size": size,
                    "output_format": "png",
                    "output_compression": 90,
                    "background": "auto",
                    "quality": quality,
                },
            )
            logger.info("BirdCam AI: Replicate gpt-image-2 completed")
        else:
            logger.info("BirdCam AI: sending request to flux-2-pro prompt=%r", prompt)
            output = client.run(
                "black-forest-labs/flux-2-pro",
                input={
                    "prompt": prompt,
                    "input_images": [buf],
                    "aspect_ratio": "match_input_image",
                    "resolution": "match_input_image",
                    "output_format": "jpg",
                    "output_quality": 90,
                    "safety_tolerance": 2,
                },
            )
            logger.info("BirdCam AI: Replicate flux-2-pro completed")
        result_url = str(output[0]) if isinstance(output, list) else str(output)
        styled_resp = requests.get(result_url, timeout=60)
        styled_resp.raise_for_status()
        styled_bytes = styled_resp.content
        logger.info("BirdCam AI: downloaded result bytes=%s", len(styled_bytes))
        if output_size:
            return _resize_image_bytes(styled_bytes, output_size)
        return _resize_image_bytes(styled_bytes, _MAX_AI_INPUT_SIZE)

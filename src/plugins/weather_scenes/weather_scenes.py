"""Weather Scenes: the weather plugin's data drawn over a poster-style scene
that matches the current conditions (sunny, partly cloudy, cloudy, rain,
thunderstorm, snow, clear night, cloudy night).

Data fetching is inherited from the Weather plugin; everything about layout
is computed here and drawn by render/weather_scenes.html. The design uses
only the Spectra 6 inks (black, white, red, yellow, blue, green) plus
regular dot patterns, so nothing gets dithered on the panel.
"""
import logging
import math
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path

import pytz
import requests
from PIL import Image, ImageFont

from plugins.weather.weather import Weather, OPEN_METEO_UNIT_PARAMS, WEATHER_URL
from utils.uptime_tracker import load_state, read_witty_status, vin_to_percent

logger = logging.getLogger(__name__)

DESIGN_W, DESIGN_H = 800, 480

# If the Pi's clock disagrees with the weather server's clock by more than this,
# show the server's time instead (the Witty Pi RTC can leave the Pi an hour off).
CLOCK_SKEW_LIMIT = timedelta(minutes=2)

OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={long}"
    "&hourly=temperature_2m,apparent_temperature,precipitation_probability"
    "&daily=weathercode,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&current_weather=true&timezone=auto&forecast_days=5"
)

# Forecast icon for each condition category (always the daytime version).
DAY_ICON = {
    "clear": "clear-day", "partly": "pc-day", "cloudy": "cloudy", "fog": "cloudy",
    "rain": "rain", "storm": "storm", "snow": "snow",
}

FONT_DIR = Path(__file__).resolve().parent / "fonts"
RSVG_TIMEOUT_S = 60

FONT_FILES = [
    ("Barlow", 500, "Barlow-Medium.ttf"),
    ("Barlow", 600, "Barlow-SemiBold.ttf"),
    ("Barlow", 700, "Barlow-Bold.ttf"),
    ("Barlow Condensed", 600, "BarlowCondensed-SemiBold.ttf"),
    ("Barlow Condensed", 700, "BarlowCondensed-Bold.ttf"),
    ("Barlow Condensed", 800, "BarlowCondensed-ExtraBold.ttf"),
]


# ── Conditions ──────────────────────────────────────────────────────────────

def owm_condition(wid, is_day=True):
    """OpenWeatherMap condition id -> (category, short label)."""
    if 200 <= wid < 300:
        return "storm", "Thunderstorms"
    if 300 <= wid < 400:
        return "rain", "Drizzle"
    if wid == 511:
        return "rain", "Freezing rain"
    if 500 <= wid < 520:
        return "rain", "Rain"
    if 520 <= wid < 600:
        return "rain", "Showers"
    if 600 <= wid < 700:
        return "snow", "Snow"
    if 700 <= wid < 800:
        return "fog", {701: "Mist", 711: "Smoke", 721: "Haze", 741: "Fog"}.get(wid, "Hazy")
    if wid == 800:
        return "clear", "Sunny" if is_day else "Clear"
    if wid == 801:
        return "partly", "Mostly sunny" if is_day else "Mostly clear"
    if wid == 802:
        return "partly", "Partly cloudy"
    if wid == 803:
        return "cloudy", "Mostly cloudy"
    return "cloudy", "Overcast"


def wmo_condition(code, is_day=True):
    """Open-Meteo (WMO) weather code -> (category, short label)."""
    if code == 0:
        return "clear", "Sunny" if is_day else "Clear"
    if code == 1:
        return "partly", "Mostly sunny" if is_day else "Mostly clear"
    if code == 2:
        return "partly", "Partly cloudy"
    if code == 3:
        return "cloudy", "Overcast"
    if code in (45, 48):
        return "fog", "Fog"
    if 51 <= code <= 57:
        return "rain", "Drizzle"
    if code in (66, 67):
        return "rain", "Freezing rain"
    if 61 <= code <= 65:
        return "rain", "Rain"
    if 71 <= code <= 77:
        return "snow", "Snow"
    if 80 <= code <= 82:
        return "rain", "Showers"
    if code in (85, 86):
        return "snow", "Snow showers"
    if code >= 95:
        return "storm", "Thunderstorms"
    return "cloudy", "Cloudy"


def scene_for(category, is_day):
    if category in ("storm", "rain", "snow"):
        return category
    if category == "clear":
        return "sunny" if is_day else "night"
    if category == "partly":
        return "partly" if is_day else "night_cloudy"
    return "cloudy" if is_day else "night_cloudy"  # cloudy, fog


# ── Formatting ──────────────────────────────────────────────────────────────

def clock(dt, time_format, with_ampm=True):
    if time_format == "24h":
        return f"{dt.hour:02d}:{dt.minute:02d}"
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d}" + ((" AM" if dt.hour < 12 else " PM") if with_ampm else "")


def hour_label(dt, time_format):
    if time_format == "24h":
        return f"{dt.hour:02d}"
    return f"{dt.hour % 12 or 12}{'A' if dt.hour < 12 else 'P'}"


def pop_label(pop):
    return "dry" if pop < 10 else f"{pop}%"


def short_duration(seconds):
    """'6d 3h', '4h 12m' or '18m' — compact enough for one line on the update card."""
    seconds = max(0, int(seconds))
    d, h, m = seconds // 86400, (seconds % 86400) // 3600, (seconds % 3600) // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


@lru_cache(maxsize=None)
def _font(file_name, size):
    return ImageFont.truetype(str(FONT_DIR / file_name), size)


def text_width(text, file_name, size, letter_spacing=0.0):
    return _font(file_name, size).getlength(text) + letter_spacing * len(text)


def svg_layout(d, battery):
    """Sizes the SVG can't work out itself: the location line's ellipsis and the
    update card's width (in the HTML version the card sizes itself to its widest line)."""
    loc = (d["title"] or "").upper()
    if text_width(loc, "Barlow-Bold.ttf", 13, 2) > 252:
        while loc and text_width(loc + "…", "Barlow-Bold.ttf", 13, 2) > 252:
            loc = loc[:-1]
        loc = loc.rstrip() + "…"

    up_parts = []
    if battery.get("uptime"):
        up_parts.append(f"Uptime {battery['uptime']}")
    if battery.get("since_charge"):
        up_parts.append(f"Charged {battery['since_charge']} ago")
    up = " · ".join(up_parts)
    date_line = d["date"] + (f" · next ~{d['next']}" if d.get("next") else "")

    pct_w = text_width(battery["pct"], "BarlowCondensed-Bold.ttf", 18)
    inner = max(text_width("UPDATED", "Barlow-Bold.ttf", 12, 2),
                text_width(d["time"], "BarlowCondensed-ExtraBold.ttf", 44),
                text_width(date_line, "Barlow-SemiBold.ttf", 14),
                text_width(up, "Barlow-SemiBold.ttf", 13) if up else 0,
                76 + 7 + pct_w)
    stamp_w = round(inner + 32, 1)
    return {"loc": loc, "up": up,
            "stamp_w": stamp_w, "stamp_x": round(778 - stamp_w, 1),
            "stamp_h": 142.3 if up else 124,
            "batt_x": round(762 - pct_w - 7 - 76, 1)}


def battery_view(percent):
    """10-segment battery bar on the dark update card: red ≤20%, yellow ≤50%, green above."""
    if percent is None:
        return {"pct": "—", "segments": [{"x": f1(3 + i * 6.6), "fill": "none"} for i in range(10)]}
    filled = max(1, min(10, round(percent / 10))) if percent > 0 else 0
    color = "#C62828" if percent <= 20 else "#F2C200" if percent <= 50 else "#2E7D32"
    return {"pct": f"{percent}%",
            "segments": [{"x": f1(3 + i * 6.6), "fill": color if i < filled else "none"} for i in range(10)]}


# ── Scene geometry ──────────────────────────────────────────────────────────

def f1(v):
    return f"{v:.1f}"


def sun_rays(cx, cy, n, radius=1000):
    rays = []
    for k in range(0, n, 2):
        a0, a1 = k * 2 * math.pi / n, (k + 1) * 2 * math.pi / n
        rays.append(f"{cx},{cy} {f1(cx + radius * math.cos(a0))},{f1(cy + radius * math.sin(a0))} "
                    f"{f1(cx + radius * math.cos(a1))},{f1(cy + radius * math.sin(a1))}")
    return rays


def rolling_hills():
    s = math.sin
    far = lambda x: 238 + 10 * s(x / 130 + 0.5) + 4 * s(x / 47)
    mid = lambda x: 266 + 12 * s(x / 110 + 2) + 5 * s(x / 53 + 1)
    near = lambda x: 296 + 9 * s(x / 95 + 4) + 4 * s(x / 31)

    def ridge(f):
        return [(x, f(x)) for x in range(0, 801, 8)]

    def area(pts):
        return "M" + " L".join(f"{x} {f1(y)}" for x, y in pts) + " V480 H0 Z"

    def along(pts, dy):
        return "M" + " L".join(f"{x} {f1(y + dy)}" for x, y in pts)

    def tufts_on(f, step, size):
        d, x = [], 6
        while x < 796:
            y, h = f(x) + 1, size + ((x * 3) % 3) * 2
            d.append(f"M{x} {f1(y)} l-3 {f1(-h * .8)} M{x} {f1(y)} l0 {f1(-h)} M{x} {f1(y)} l3 {f1(-h * .8)}")
            x += step + ((x * 7) % 5)
        return " ".join(d)

    trees = []
    for x, r in ((352, 13), (380, 9), (640, 12), (664, 8)):
        base, th = mid(x) + 3, 9
        cy, rr = base - th - r * 0.7, r - 1.5
        trees.append({"x": x, "r": r, "cy": f1(cy), "tx": x - 2, "ty": f1(base - th), "th": th,
                      "shade": f"M{f1(x - rr)} {f1(cy)} A{rr} {rr} 0 0 0 {f1(x + rr)} {f1(cy)} Z"})
    flowers = []
    for i in range(46):
        x = (i * 97) % 790 + 5
        flowers.append({"x": x, "y": f1(near(x) + 6 + (i * 13) % 9), "c": "#F2C200" if i % 3 else "#fff"})
    near_pts = ridge(near)
    return {"far": area(ridge(far)), "mid": area(ridge(mid)), "near": area(near_pts),
            "rim": along(near_pts, 4), "mid_tufts": tufts_on(mid, 18, 4), "tufts": tufts_on(near, 10, 6),
            "trees": trees, "flowers": flowers}


def streaks(count, xmul, ymul, top, lens, slant, colors=("#fff",), widths=(2.5,)):
    out = []
    for i in range(count):
        x = (i * xmul) % 860 - 20
        y = top + (i * ymul) % (480 - top)
        ln = lens[i % len(lens)]
        out.append({"x1": x, "y1": y, "x2": f1(x - ln * slant), "y2": y + ln,
                    "c": colors[i % len(colors)], "w": widths[i % len(widths)]})
    return out


def sparkle(x, y, r):
    q = r * 0.25
    return (f"M{x} {y - r} L{f1(x + q)} {f1(y - q)} L{x + r} {y} L{f1(x + q)} {f1(y + q)} "
            f"L{x} {y + r} L{f1(x - q)} {f1(y + q)} L{x - r} {y} L{f1(x - q)} {f1(y - q)} Z")


def scene_geometry(scene):
    g = {}
    if scene in ("sunny", "partly", "cloudy"):
        g["hills"] = rolling_hills()
    if scene == "sunny":
        g["rays"] = sun_rays(470, 140, 28)
    elif scene == "partly":
        g["rays"] = sun_rays(455, 118, 24)
    elif scene == "rain":
        g["streaks"] = streaks(110, 53, 97, 120, (18, 24, 30, 36), 0.35, widths=(3.5, 2.5, 2.5))
    elif scene == "storm":
        g["streaks"] = streaks(90, 59, 89, 110, (20, 28, 36), 0.4, colors=("#fff", "#1E4FA3"))
    elif scene in ("night", "night_cloudy"):
        g["dots"] = [{"x": (i * 137) % 800, "y": (i * 71) % 300, "r": 2.2 if i % 5 == 0 else 1.3} for i in range(70)]
        g["sparkles"] = [sparkle(*p) for p in ((352, 60, 14), (650, 210, 16), (720, 150, 9),
                                                (400, 250, 10), (610, 30, 8), (540, 280, 12))]
    elif scene == "snow":
        g["flakes"] = [{"x": (i * 149) % 820 - 10, "y": (i * 83) % 440 + 10, "s": 14 + (i % 4) * 6} for i in range(34)]
        g["dots"] = [{"x": (i * 211) % 800, "y": (i * 61) % 470, "r": 3 if i % 3 == 0 else 2} for i in range(60)]
    return g


def hourly_chart(temps, pops, labels):
    """Geometry for the 12-hour chart in the bottom panel (436×122 box)."""
    w, h, pl, pr, pt, pb = 436, 122, 18, 18, 26, 22
    n = len(temps)
    iw, ih = w - pl - pr, h - pt - pb
    t_min, t_max = min(temps), max(temps)
    span = max(10, t_max - t_min + 4)
    lo = (t_min + t_max) / 2 - span / 2
    x = lambda i: pl + i * iw / (n - 1)
    y = lambda t: pt + ih - (t - lo) / span * ih
    step = iw / (n - 1)
    bw, base = step * 0.55, pt + ih
    return {
        "line": "M" + " L".join(f"{f1(x(i))} {f1(y(t))}" for i, t in enumerate(temps)),
        "bars": [{"x": f1(x(i) - bw / 2), "y": f1(base - p / 100 * ih * 0.8), "w": f1(bw), "h": f1(p / 100 * ih * 0.8)}
                 for i, p in enumerate(pops)],
        "labels": [{"x": f1(x(i)), "y": f1(y(temps[i])), "ty": f1(y(temps[i]) - 10), "t": f"{temps[i]}°", "h": labels[i]}
                   for i in range(0, n, 3)],
    }


# ── Plugin ──────────────────────────────────────────────────────────────────

class WeatherScenes(Weather):

    def generate_image(self, settings, device_config):
        lat, long = settings.get("latitude"), settings.get("longitude")
        if not lat or not long:
            raise RuntimeError("Latitude and Longitude are required.")
        units = settings.get("units")
        if units not in ("metric", "imperial", "standard"):
            raise RuntimeError("Units are required.")

        self._clock_skew = timedelta(0)
        provider = settings.get("weatherProvider", "OpenWeatherMap")
        device_tz = pytz.timezone(device_config.get_config("timezone", default="America/New_York"))
        time_format = device_config.get_config("time_format", default="12h")
        title = settings.get("customTitle", "")

        try:
            if provider == "OpenWeatherMap":
                api_key = device_config.load_env_key("OPEN_WEATHER_MAP_SECRET")
                if not api_key:
                    raise RuntimeError("Open Weather Map API Key not configured.")
                raw = self.get_weather_data(api_key, units, lat, long)
                if settings.get("titleSelection", "location") == "location":
                    title = self.get_location(api_key, lat, long)
                use_location_tz = settings.get("weatherTimeZone", "locationTimeZone") == "locationTimeZone"
                tz = self.parse_timezone(raw) if use_location_tz else device_tz
                model = self.model_from_owm(raw, tz, time_format)
            elif provider == "OpenMeteo":
                raw = self.get_scene_open_meteo(lat, long, units)
                model = self.model_from_open_meteo(raw, time_format)
            else:
                raise RuntimeError(f"Unknown weather provider: {provider}")
        except Exception as e:
            logger.exception(f"{provider} request failed: {e}")
            raise RuntimeError(f"{provider} request failure, please check logs.")

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        params = self.template_params(model, title, device_tz, time_format, dimensions)
        image = self.render_svg(dimensions, params)
        if image is None:
            logger.info("Falling back to Chromium rendering")
            image = self.render_image(dimensions, "weather_scenes.html", None, params)
        if not image:
            raise RuntimeError("Failed to take screenshot, please check logs.")
        return image

    # ── Fast rendering ──────────────────────────────────────────────────────

    def render_svg(self, dimensions, params):
        """Draw the design with rsvg-convert (~1–2 s on a Pi Zero 2 W, vs ~33 s for
        headless Chromium). Returns None if rsvg-convert is missing or fails."""
        exe = shutil.which("rsvg-convert")
        if not exe:
            logger.info("rsvg-convert not installed (apt install librsvg2-bin)")
            return None
        try:
            params = dict(params, L=svg_layout(params["d"], params["battery"]))
            svg = self.env.get_template("weather_scenes.svg").render(params)
            with tempfile.TemporaryDirectory(prefix="weather_scenes_") as tmp:
                svg_path, png_path = os.path.join(tmp, "scene.svg"), os.path.join(tmp, "scene.png")
                with open(svg_path, "w", encoding="utf-8") as f:
                    f.write(svg)
                env = dict(os.environ, FONTCONFIG_FILE=self._fontconfig_file())
                result = subprocess.run(
                    [exe, "-w", str(dimensions[0]), "-h", str(dimensions[1]), "-b", "white",
                     "-o", png_path, svg_path],
                    env=env, capture_output=True, timeout=RSVG_TIMEOUT_S)
                if result.returncode != 0 or not os.path.exists(png_path):
                    logger.warning(f"rsvg-convert failed: {result.stderr.decode(errors='replace')[:500]}")
                    return None
                with Image.open(png_path) as img:
                    return img.convert("RGB")
        except Exception as e:
            logger.warning(f"SVG rendering failed: {e}")
            return None

    def _fontconfig_file(self):
        """A fontconfig file that adds the plugin's Barlow fonts to the system fonts,
        so rsvg-convert finds them without installing anything system-wide."""
        cache_dir = Path(tempfile.gettempdir()) / "weather_scenes_fontcache"
        conf = Path(tempfile.gettempdir()) / "weather_scenes_fonts.conf"
        body = ('<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n<fontconfig>\n'
                '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n'
                f'  <dir>{FONT_DIR}</dir>\n  <cachedir>{cache_dir}</cachedir>\n</fontconfig>\n')
        if not conf.exists() or conf.read_text() != body:
            conf.write_text(body)
        return str(conf)

    # ── Data → model ────────────────────────────────────────────────────────

    def _fetch_json(self, url, what):
        """GET a weather API and note how far the Pi's clock is from the server's."""
        response = requests.get(url, timeout=30)
        if not 200 <= response.status_code < 300:
            logger.error(f"Failed to retrieve {what}: {response.content}")
            raise RuntimeError(f"Failed to retrieve {what}.")
        try:
            server_now = parsedate_to_datetime(response.headers["Date"])
            skew = server_now - datetime.now(timezone.utc)
            if abs(skew) > CLOCK_SKEW_LIMIT:
                logger.warning(f"System clock is off by {skew} compared with the weather server; "
                               f"showing the server's time. Check NTP / Witty Pi RTC.")
                self._clock_skew = skew
        except Exception as e:
            logger.debug(f"No usable Date header from {what}: {e}")
        return response.json()

    def _utc_now(self):
        return datetime.now(timezone.utc) + getattr(self, "_clock_skew", timedelta(0))

    def get_weather_data(self, api_key, units, lat, long):
        return self._fetch_json(WEATHER_URL.format(lat=lat, long=long, units=units, api_key=api_key),
                                "OpenWeatherMap data")

    def get_scene_open_meteo(self, lat, long, units):
        url = OPEN_METEO_URL.format(lat=lat, long=long) + "&" + OPEN_METEO_UNIT_PARAMS[units]
        return self._fetch_json(url, "Open-Meteo weather data")

    def model_from_owm(self, raw, tz, time_format):
        cur = raw["current"]
        weather = cur["weather"][0]
        is_day = weather.get("icon", "d").endswith("d")
        category, label = owm_condition(weather["id"], is_day)
        today = raw["daily"][0]
        hours = raw["hourly"][:13]
        days = []
        for d in raw["daily"][1:4]:
            cat, lab = owm_condition(d["weather"][0]["id"])
            dt = datetime.fromtimestamp(d["dt"], tz=timezone.utc).astimezone(tz)
            days.append({"name": dt.strftime("%a").upper(), "icon": DAY_ICON[cat], "alt": lab,
                         "hi": round(d["temp"]["max"]), "lo": round(d["temp"]["min"]),
                         "rain": pop_label(round(d.get("pop", 0) * 100))})
        return {
            "temp": round(cur["temp"]), "feels": round(cur["feels_like"]),
            "hi": round(today["temp"]["max"]), "lo": round(today["temp"]["min"]),
            "category": category, "cond": label, "is_day": is_day,
            "hour_temps": [round(h["temp"]) for h in hours],
            "hour_pops": [round(h.get("pop", 0) * 100) for h in hours],
            "hour_labels": [hour_label(datetime.fromtimestamp(h["dt"], tz=timezone.utc).astimezone(tz), time_format)
                            for h in hours],
            "days": days,
        }

    def model_from_open_meteo(self, raw, time_format):
        cw = raw["current_weather"]
        is_day = bool(cw.get("is_day", 1))
        category, label = wmo_condition(cw.get("weathercode", 0), is_day)
        # Open-Meteo times are local to the location (timezone=auto) and have no offset.
        now_local = self._utc_now().replace(tzinfo=None) + timedelta(seconds=raw.get("utc_offset_seconds", 0))
        this_hour = now_local.replace(minute=0, second=0, microsecond=0)
        hourly = raw["hourly"]
        times = [datetime.fromisoformat(t) for t in hourly["time"]]
        start = next((i for i, t in enumerate(times) if t >= this_hour), 0)
        idx = range(start, min(start + 13, len(times)))
        daily = raw["daily"]
        days = []
        for i in range(1, min(4, len(daily["time"]))):
            cat, lab = wmo_condition(daily["weathercode"][i])
            days.append({"name": datetime.fromisoformat(daily["time"][i]).strftime("%a").upper(),
                         "icon": DAY_ICON[cat], "alt": lab,
                         "hi": round(daily["temperature_2m_max"][i]), "lo": round(daily["temperature_2m_min"][i]),
                         "rain": pop_label(round(daily.get("precipitation_probability_max", [0] * 5)[i] or 0))})
        return {
            "temp": round(cw["temperature"]),
            "feels": round(hourly["apparent_temperature"][start]),
            "hi": round(daily["temperature_2m_max"][0]), "lo": round(daily["temperature_2m_min"][0]),
            "category": category, "cond": label, "is_day": is_day,
            "hour_temps": [round(hourly["temperature_2m"][i]) for i in idx],
            "hour_pops": [round(hourly["precipitation_probability"][i] or 0) for i in idx],
            "hour_labels": [hour_label(times[i], time_format) for i in idx],
            "days": days,
        }

    # ── Model → template ────────────────────────────────────────────────────

    def template_params(self, model, title, device_tz, time_format, dimensions):
        skew = getattr(self, "_clock_skew", timedelta(0))
        now = self._utc_now().astimezone(device_tz)
        system_now_local = datetime.now(device_tz).replace(tzinfo=None)

        next_update, vin = None, None
        try:
            witty = read_witty_status()
            vin = witty.get("vin")
            next_boot = witty.get("next_startup")  # Pi wall-clock time, so shift it by the same skew
            if next_boot and next_boot > system_now_local:
                next_update = clock(next_boot + skew, time_format)
        except Exception as e:
            logger.warning(f"Could not read Witty Pi status: {e}")

        uptime, since_charge = None, None
        try:
            state = load_state()
            uptime = short_duration(state.get("total_runtime_seconds", 0))
            charged = state.get("battery_full_charge_time")
            if charged:
                charged_at = datetime.fromisoformat(charged)
                if charged_at.tzinfo is None:
                    charged_at = charged_at.replace(tzinfo=timezone.utc)
                # Both times come from the Pi's clock, so compare without the skew correction.
                since_charge = short_duration((datetime.now(timezone.utc) - charged_at).total_seconds())
        except Exception as e:
            logger.warning(f"Could not read uptime state: {e}")

        labels = list(model["hour_labels"])
        if labels:
            labels[0] = "NOW"
        scene = scene_for(model["category"], model["is_day"])
        font_dir = Path(self.get_plugin_dir("fonts"))
        return {
            "scene": scene,
            "fog": model["category"] == "fog",
            "g": scene_geometry(scene),
            "d": {
                "title": title, "temp": model["temp"], "feels": model["feels"],
                "hi": model["hi"], "lo": model["lo"], "cond": model["cond"],
                "time": clock(now, time_format),
                "date": f"{now.strftime('%a %b')} {now.day}",
                "next": next_update,
                "days": model["days"],
            },
            "battery": dict(battery_view(vin_to_percent(vin) if vin else None),
                            uptime=uptime, since_charge=since_charge),
            "chart": hourly_chart(model["hour_temps"], model["hour_pops"], labels),
            "fonts": [{"family": fam, "weight": w, "url": (font_dir / f).as_uri()} for fam, w, f in FONT_FILES],
            "scale": min(dimensions[0] / DESIGN_W, dimensions[1] / DESIGN_H),
        }

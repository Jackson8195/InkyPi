"""Landscapes for Weather Scenes themes.

The sky (sun, moon, clouds, rain, snow) belongs to the weather scene; the ground
below it belongs to the theme. Each theme is drawn here as a flat list of SVG
elements for one "mood" (lit, dull, wet, storm, snow, night), which
render/scenes/_ground.html writes out. Everything uses only the Spectra 6 inks
plus the dot patterns in render/scenes/_defs.html, so nothing dithers.

Positions are for the 800×480 design. The parts that show are the band between
the top cards and the bottom panel (y ≈ 220–310) and the gap between the cards
(x ≈ 320–615), so the detail is concentrated there.
"""
import math
import random

K, W, R, Y, B, G = "#111", "#fff", "#C62828", "#F2C200", "#1E4FA3", "#2E7D32"

THEMES = {"meadow": "Meadow", "chesapeake": "Chesapeake Bay"}
DEFAULT_THEME = "meadow"

SCENE_MOOD = {
    "sunny": "lit", "partly": "lit", "cloudy": "dull", "rain": "wet",
    "storm": "storm", "snow": "snow", "night": "night", "night_cloudy": "night",
}

# Where the sun or moon sits in each scene, for reflections on water.
SKY_LIGHT_X = {"sunny": 470, "partly": 455, "night": 500, "night_cloudy": 482}


def f1(v):
    return f"{v:.1f}"


def pts_path(pts, close=False):
    return "M" + " L".join(f"{f1(x)} {f1(y)}" for x, y in pts) + (" Z" if close else "")


class Art:
    """Collects SVG elements as {'tag', 'a': [(attr, value), ...]} for the template."""

    def __init__(self):
        self.els = []

    def add(self, tag, attrs, fill="none", stroke=None, w=None, **extra):
        if fill is None:
            return
        a = list(attrs) + [("fill", fill)]
        if stroke and w:
            a += [("stroke", stroke), ("stroke-width", f1(w)),
                  ("stroke-linejoin", "round"), ("stroke-linecap", "round")]
        a += [(k.replace("_", "-"), v) for k, v in extra.items()]
        self.els.append({"tag": tag, "a": a})

    def path(self, d, fill="none", stroke=None, w=None, **extra):
        self.add("path", [("d", d)], fill, stroke, w, **extra)

    def circle(self, x, y, r, fill, stroke=None, w=None, **extra):
        self.add("circle", [("cx", f1(x)), ("cy", f1(y)), ("r", f1(r))], fill, stroke, w, **extra)

    def ellipse(self, x, y, rx, ry, fill, stroke=None, w=None, **extra):
        self.add("ellipse", [("cx", f1(x)), ("cy", f1(y)), ("rx", f1(rx)), ("ry", f1(ry))], fill, stroke, w, **extra)

    def rect(self, x, y, w_, h, fill, stroke=None, w=None, **extra):
        self.add("rect", [("x", f1(x)), ("y", f1(y)), ("width", f1(w_)), ("height", f1(h))], fill, stroke, w, **extra)

    def line(self, x1, y1, x2, y2, stroke, w, **extra):
        if stroke:
            self.path(f"M{f1(x1)} {f1(y1)} L{f1(x2)} {f1(y2)}", "none", stroke, w, **extra)


def ground(theme, scene):
    mood = SCENE_MOOD.get(scene, "dull")
    builder = {"chesapeake": chesapeake}.get(theme, meadow)
    art = Art()
    builder(art, mood, scene)
    return art.els


# ── Shared pieces ───────────────────────────────────────────────────────────

def treeline(art, ridge, spans, rng, fill, stroke, top=(3, 6)):
    """A distant line of tree crowns sitting on a ridge (drawn before the ridge
    so the hill hides its base)."""
    for x0, x1 in spans:
        d, x = [f"M{x0} {f1(ridge(x0) + 4)}", f"L{x0} {f1(ridge(x0))}"], x0
        while x < x1:
            r = rng.uniform(*top)
            nx = min(x1, x + r * 1.6)
            d.append(f"A{f1(r)} {f1(r * rng.uniform(0.9, 1.3))} 0 0 1 {f1(nx)} {f1(ridge(nx) - rng.uniform(0, 2))}")
            x = nx
        d.append(f"L{x1} {f1(ridge(x1) + 4)} Z")
        art.path(" ".join(d), fill, stroke, 1.2)


def grass_tufts(art, ridge, x0, x1, step, size, rng, color, w=1.6):
    d, x = [], x0
    while x < x1:
        y, h = ridge(x) + 1, size * rng.uniform(0.7, 1.3)
        lean = rng.uniform(-1.5, 1.5)
        d.append(f"M{f1(x)} {f1(y)} l{f1(-3 + lean)} {f1(-h * .75)} M{f1(x)} {f1(y)} l{f1(lean)} {f1(-h)} "
                 f"M{f1(x)} {f1(y)} l{f1(3 + lean)} {f1(-h * .75)}")
        x += step * rng.uniform(0.7, 1.4)
    if d:
        art.path(" ".join(d), "none", color, w)


def deciduous(art, rng, x, base, h, p):
    """A broadleaf tree: tapered trunk with forked limbs and a crown of
    clustered leaf lobes, shaded on the lower right and lit on the upper left."""
    w = h * rng.uniform(0.74, 0.86)
    trunk_h, tw = h * 0.36, max(2.2, h * 0.065)
    crown_cy, rx, ry = base - trunk_h - (h - trunk_h) * 0.45, w / 2, (h - trunk_h) * 0.55
    fork = base - trunk_h * 0.75
    art.path(pts_path([(x - tw, base + 1), (x - tw * 0.55, fork), (x - w * 0.2, crown_cy + ry * 0.2),
                       (x - w * 0.12, crown_cy + ry * 0.35), (x, fork - 2), (x + w * 0.14, crown_cy + ry * 0.3),
                       (x + w * 0.22, crown_cy + ry * 0.18), (x + tw * 0.55, fork), (x + tw, base + 1)], True),
             p["trunk"], p["line"], 1)

    lobes = [(x, crown_cy, rx * 0.55)]
    n = 8
    for i in range(n):
        a = math.pi * (0.92 + 1.16 * i / (n - 1))  # sweep across the top of the crown
        lobes.append((x + rx * 0.66 * math.cos(a) + rng.uniform(-1.5, 1.5),
                      crown_cy + ry * 0.62 * math.sin(a) + rng.uniform(-1.5, 1.5),
                      rx * rng.uniform(0.36, 0.46)))
    for a in (0.2 * math.pi, 0.5 * math.pi, 0.8 * math.pi):  # under the crown
        lobes.append((x + rx * 0.5 * math.cos(a), crown_cy + ry * 0.45 * math.sin(a), rx * rng.uniform(0.32, 0.4)))

    for cx, cy, r in lobes:
        art.circle(cx, cy, r + 2.2, p["line"])
    for cx, cy, r in lobes:
        art.circle(cx, cy, r, p["leaf"])
    if p.get("leaf_shade"):
        for cx, cy, r in lobes:
            if cx >= x - rx * 0.2 or cy > crown_cy:
                art.circle(cx + r * 0.18, cy + r * 0.2, r * 0.72, p["leaf_shade"])
    if p.get("leaf_light"):
        for cx, cy, r in lobes:
            if cx < x + rx * 0.1 and cy < crown_cy + 2:
                art.circle(cx - r * 0.22, cy - r * 0.26, r * 0.5, p["leaf_light"])
    if p.get("leaf_tick"):
        d = []
        for _ in range(int(h / 3)):
            a, rr = rng.uniform(0, 2 * math.pi), rng.uniform(0.1, 0.8)
            tx, ty = x + math.cos(a) * rx * 0.8 * rr, crown_cy + math.sin(a) * ry * 0.8 * rr
            d.append(f"M{f1(tx)} {f1(ty)} q2 2.4 4 0")
        art.path(" ".join(d), "none", p["leaf_tick"], 1)


def bare_tree(art, rng, x, base, h, color):
    """A leafless tree for snow: recursive forking branches."""
    segs = []

    def grow(x0, y0, ang, ln, wd, depth):
        x1, y1 = x0 + ln * math.cos(ang), y0 + ln * math.sin(ang)
        segs.append((x0, y0, x1, y1, wd))
        if depth == 0:
            return
        for spread in (-rng.uniform(0.3, 0.6), rng.uniform(0.3, 0.6)):
            grow(x1, y1, ang + spread, ln * rng.uniform(0.66, 0.78), wd * 0.62, depth - 1)
        if depth > 2 and rng.random() < 0.5:
            grow(x1, y1, ang + rng.uniform(-0.15, 0.15), ln * 0.7, wd * 0.6, depth - 2)

    grow(x, base + 1, -math.pi / 2, h * 0.34, max(2.5, h * 0.08), 5)
    for x0, y0, x1, y1, wd in segs:
        art.line(x0, y0, x1, y1, color, max(0.8, wd))


def conifer(art, x, base, h, p):
    """A spruce: drooping tiers with a shaded right side (and snow on the tiers in snow)."""
    n = 4
    top = base - h
    left, tiers = [(x, top)], []
    for i in range(n):
        y_tip = top + h * 0.86 * (i + 1) / n
        hw = h * 0.34 * (i + 1.4) / (n + 0.4)
        tiers.append((hw, y_tip))
        left.append((x - hw, y_tip))
        if i < n - 1:
            left.append((x - hw * 0.45, y_tip - h * 0.05))
    trunk_top = top + h * 0.86
    art.rect(x - h * 0.04, trunk_top - 2, h * 0.08, base - trunk_top + 3, p["trunk"], p["line"], 1)
    right = [(2 * x - px, py) for px, py in reversed(left[1:])]
    art.path(pts_path(left + [(x, trunk_top - 1)] + right, True), p["pine"], p["line"], 2)
    if p.get("pine_shade"):
        art.path(pts_path([(x + 0.5, top + 3)] + [(2 * x - px - 1.5, py - 1) for px, py in left[1:]] +
                          [(x + 0.5, trunk_top - 2)], True), p["pine_shade"])
    if p.get("snowcap"):
        prev = (x, top)
        for hw, y_tip in tiers:
            for side in (-1, 1):
                art.line(prev[0] if side < 0 else 2 * x - prev[0], prev[1] + 1, x + side * hw * 0.92, y_tip - 1.2, W, 2.6)
            prev = (x - hw * 0.45, y_tip - h * 0.05)


# ── Meadow ──────────────────────────────────────────────────────────────────

MEADOW = {
    "lit": dict(far="url(#haze)", far_line=G, far_trees=G, mid="url(#sunlit)", line=K, rows=G, near=G, rim=Y,
                tufts=K, mid_tufts=G, leaf=G, leaf_shade="url(#leafshade)", leaf_light="url(#sunlit)", leaf_tick=K,
                pine=G, pine_shade="url(#leafshade)", trunk=K, barn=R, trim=W, roof=K, silo=W, window=W,
                fence=K, flowers=True),
    "dull": dict(far="url(#haze)", far_line=G, far_trees=G, mid="url(#dull)", line=K, rows=G, near=G,
                 tufts=K, mid_tufts=G, leaf=G, leaf_shade="url(#leafshade)", leaf_tick=K,
                 pine=G, pine_shade="url(#leafshade)", trunk=K, barn=R, trim=W, roof=K, silo=W, window=W,
                 fence=K, flowers=True),
    "snow": dict(far="url(#pale)", far_line=B, far_trees="url(#shade2)", mid=W, line=K, rows=B, near=W,
                 tufts=B, mid_tufts=B, bare=K, pine=G, pine_shade="url(#leafshade)", snowcap=True, trunk=K,
                 barn=R, trim=W, roof=W, silo=W, window=K, fence=K),
    "night": dict(far="url(#dusk-dense)", far_line=B, far_trees=K, mid=K, line=B, near=K,
                  tufts=B, leaf=K, pine=K, trunk=K, barn=K, trim=B, roof=K, silo=K, window=Y, fence=B),
}
MEADOW["wet"] = dict(MEADOW["dull"], flowers=False, puddles=True)
MEADOW["storm"] = dict(MEADOW["night"], far="url(#dusk)")


def meadow(art, mood, scene):
    p = MEADOW[mood]
    rng = random.Random(7)
    s = math.sin
    far = lambda x: 238 + 10 * s(x / 130 + 0.5) + 4 * s(x / 47)
    mid = lambda x: 266 + 12 * s(x / 110 + 2) + 5 * s(x / 53 + 1)
    near = lambda x: 296 + 9 * s(x / 95 + 4) + 4 * s(x / 31)
    xs = range(0, 801, 6)

    def area(f):
        return pts_path([(x, f(x)) for x in xs]) + " V480 H0 Z"

    # Far hills with a line of distant woods
    treeline(art, far, [(0, 130), (205, 300), (330, 410), (560, 640), (700, 800)], rng, p["far_trees"], p["far_line"])
    art.path(area(far), p["far"], p["far_line"], 2)

    # Middle hill: ploughed rows, a barn and silo, a copse on each side
    art.path(area(mid), p["mid"], p["line"], 2.5)
    if p.get("rows"):
        for k in range(1, 6):
            art.path(pts_path([(x, mid(x) + k * 5.5) for x in range(400, 541, 6)]), "none", p["rows"], 1.1,
                     stroke_dasharray="5 3" if mood == "snow" else "none")
    if p.get("mid_tufts"):
        grass_tufts(art, mid, 6, 796, 20, 4, rng, p["mid_tufts"], 1.4)

    bx = 556
    yb = max(mid(x) for x in range(bx - 2, bx + 52)) + 3
    eave = yb - 17
    art.path(pts_path([(bx, eave), (bx + 34, eave), (bx + 34, yb), (bx, yb)], True), p["barn"], p["line"], 1.8)
    for dx in range(4, 34, 4):  # board siding
        art.line(bx + dx, eave + 2, bx + dx, yb - 1, p["line"] if mood != "night" else None, 0.6)
    art.rect(bx + 11, yb - 12, 12, 12, p["barn"], p["trim"], 1.5)
    art.path(f"M{bx + 11} {f1(yb - 12)} L{bx + 23} {f1(yb)} M{bx + 23} {f1(yb - 12)} L{bx + 11} {f1(yb)}", "none", p["trim"], 1.1)
    art.rect(bx + 14, eave - 7, 6, 4.5, p["window"], p["line"], 1)
    art.path(pts_path([(bx - 3, eave + 1), (bx + 5, eave - 9), (bx + 17, eave - 14), (bx + 29, eave - 9), (bx + 37, eave + 1)]),
             p["roof"], p["line"], 1.8)
    sx = bx + 42
    art.path(f"M{sx} {f1(yb)} V{f1(yb - 30)} A6 6 0 0 1 {sx + 12} {f1(yb - 30)} V{f1(yb)} Z", p["silo"], p["line"], 1.8)
    for dy in (8, 15, 22):
        art.line(sx + 1, yb - dy, sx + 11, yb - dy, p["far_line"], 0.9)

    trees = [("pine", 322, 40), ("leaf", 348, 46), ("leaf", 378, 34), ("pine", 398, 26),
             ("pine", 612, 28), ("leaf", 646, 42), ("leaf", 676, 30), ("pine", 700, 36)]
    for kind, x, h in trees:
        base = mid(x) + 3
        if kind == "pine":
            conifer(art, x, base, h, p)
        elif p.get("bare"):
            bare_tree(art, rng, x, base, h, p["bare"])
        else:
            deciduous(art, rng, x, base, h, p)

    # Near hill: fence, grass, flowers, one big tree framing the right edge
    art.path(area(near), p["near"], p["line"], 2.5)
    if p.get("rim"):
        art.path(pts_path([(x, near(x) + 4) for x in xs]), "none", p["rim"], 3)
    posts = list(range(452, 801, 23))
    for x in posts:
        art.line(x, near(x) + 3, x, near(x) - 13, p["fence"], 2.4)
    for dy in (10, 5):
        art.path(pts_path([(x, near(x) - dy) for x in posts]), "none", p["fence"], 1.4)
    grass_tufts(art, near, 6, 796, 10, 6, rng, p["tufts"], 1.8)
    if p.get("flowers"):
        for i in range(46):
            x = (i * 97) % 790 + 5
            art.circle(x, near(x) + 6 + (i * 13) % 9, 2.3, Y if i % 3 else W, K, 0.8)
    if p.get("puddles"):
        for x, rx in ((120, 26), (300, 34), (520, 22)):
            y = near(x) + 9
            art.ellipse(x, y, rx, 4, B, W, 2)
            art.path(f"M{x - rx * 0.4} {f1(y - 1)} q4 -3 8 0", "none", W, 1.4)
    big = (750, near(750) + 4, 74)
    if p.get("bare"):
        bare_tree(art, rng, *big, p["bare"])
    else:
        deciduous(art, rng, *big, p)


# ── Chesapeake Bay ──────────────────────────────────────────────────────────

CHESAPEAKE = {
    "lit": dict(water="url(#water)", hi=W, lo=K, glint=Y, shore=G, shore_line=K, span=K, span2=B,
                sail=W, hull=R, house=W, house_shade="url(#shade)", roof=R, marsh="url(#sunlit)", blade=G,
                blade2=Y, piling=K, gulls=K, floats=True),
    "dull": dict(water="url(#shade2)", hi=W, lo=B, shore=G, shore_line=K, span=K, span2=B,
                 sail=W, hull=R, house=W, house_shade="url(#shade)", roof=R, marsh="url(#dull)", blade=G,
                 blade2=K, piling=K, gulls=K, floats=True),
    "wet": dict(water="url(#slate)", hi=W, lo=K, shore=K, shore_line=K, span=K, span2=K,
                house=W, house_shade="url(#shade)", roof=R, marsh="url(#dull)", blade=G, blade2=K, piling=K),
    "storm": dict(water="url(#dusk-dense)", hi=W, lo=B, shore=K, shore_line=B, span=W, span2=B, lights=True,
                  house=W, house_shade="url(#shade2)", roof=R, marsh=K, blade=B, blade2=B, piling=K, beam=True,
                  caps=True),
    "snow": dict(water="url(#water)", hi=W, lo=K, shore=W, shore_line=K, span=K, span2=B,
                 house=W, house_shade="url(#shade)", roof=W, marsh=W, blade=B, blade2=K, piling=K, gulls=K),
    "night": dict(water=K, hi=B, lo=B, glint=Y, shore=K, shore_line=B, span=B, span2=B, lights=True,
                  sail=K, sail_line=B, hull=K, house=K, house_line=B, roof=K, marsh=K, blade=B, blade2=B,
                  piling=K, piling_line=B, beam=True),
}

HY = 250  # horizon (far shore / water line)
TOWERS = (395, 555)
TOWER_TOP = 146
ANCHORS = (315, 635)


def bay_deck(x):
    if ANCHORS[0] <= x <= ANCHORS[1]:
        return 202 + 5 * ((x - 475) / 160) ** 2
    if x < ANCHORS[0]:
        return 207 + (ANCHORS[0] - x) / ANCHORS[0] * 29
    return 207 + (x - ANCHORS[1]) / (800 - ANCHORS[1]) * 27


def bay_bridge(art, dx, dy, color, scale, lights, water_y):
    """One span of the Chesapeake Bay Bridge: long trestle approaches on paired
    piers, deck-truss sections, and the suspension span with two braced towers."""
    deck = lambda x: bay_deck(x - dx) + dy
    tt = TOWER_TOP + dy
    towers = [t + dx for t in TOWERS]
    anchors = [a + dx for a in ANCHORS]
    mid_x = (towers[0] + towers[1]) / 2
    sw = lambda v: v * scale

    # Approach piers
    for x in list(range(4 + dx, anchors[0] - 8, 22)) + list(range(anchors[1] + 22, 806, 22)):
        top = deck(x) + 3
        art.line(x - 2, top, x - 2, water_y, color, sw(1.3))
        art.line(x + 2, top, x + 2, water_y, color, sw(1.3))
        art.line(x - 4, top, x + 4, top, color, sw(2))
    # Main towers
    for t in towers:
        d0 = deck(t)
        art.rect(t - 11, water_y - 5, 22, 7, color)
        art.line(t - 5, tt, t - 8, water_y - 5, color, sw(3.2))
        art.line(t + 5, tt, t + 8, water_y - 5, color, sw(3.2))
        art.line(t - 6.5, tt + 1, t + 6.5, tt + 1, color, sw(3.5))
        brace = [(tt + 4, d0 - 26), (d0 - 26, d0 - 4)]
        for y0, y1 in brace:
            f = lambda y: 5 + 3 * (y - tt) / (water_y - 5 - tt)
            art.line(t - f(y0), y0, t + f(y1), y1, color, sw(1.3))
            art.line(t + f(y0), y0, t - f(y1), y1, color, sw(1.3))
            art.line(t - f(y1), y1, t + f(y1), y1, color, sw(2))
        art.line(t - 7, d0 + 12, t + 7, d0 + 12, color, sw(2))
    # Main cable and suspenders
    low = deck(mid_x) - 3
    half = (towers[1] - towers[0]) / 2
    cable = lambda x: low + (tt + 2 - low) * ((x - mid_x) / half) ** 2
    art.path(pts_path([(x, cable(x)) for x in range(towers[0], towers[1] + 1, 4)]), "none", color, sw(2))
    for x in range(towers[0] + 6, towers[1] - 4, 6):
        art.line(x, cable(x) + 1, x, deck(x) - 1, color, sw(0.8))
    side_cables = []
    for t, a in ((towers[0], anchors[0]), (towers[1], anchors[1])):
        ya = deck(a) - 1
        side = lambda u, t=t, a=a, ya=ya: (t + (a - t) * u, tt + 2 + (ya - tt - 2) * u + 7 * 4 * u * (1 - u) * (1 - u))
        pts = [side(i / 16) for i in range(17)]
        side_cables.append(pts)
        art.path(pts_path(pts), "none", color, sw(2))
        for x, y in pts[2:-1]:
            art.line(x, y + 1, x, deck(x) - 1, color, sw(0.8))
    # Deck, girder and the truss spans either side of the channel
    art.path(pts_path([(x, deck(x)) for x in range(-6, 807, 6)]), "none", color, sw(3.4))
    art.path(pts_path([(x, deck(x) + 4) for x in range(-6, 807, 6)]), "none", color, sw(1.1))
    for x0, x1 in ((anchors[0] - 120, anchors[0] + 4), (anchors[1] - 4, anchors[1] + 100)):
        zig = [(x, deck(x) + (1 if i % 2 == 0 else 9)) for i, x in enumerate(range(x0, x1 + 1, 5))]
        art.path(pts_path(zig), "none", color, sw(1))
        art.path(pts_path([(x, deck(x) + 9) for x in range(x0, x1 + 1, 5)]), "none", color, sw(1.4))
    if lights:
        for x in range(10, 800, 16):
            art.circle(x, deck(x) - 2.5, sw(1.4), Y)
        for x in range(towers[0] + 10, towers[1] - 6, 11):
            art.circle(x, cable(x), sw(1.3), Y)
        for pts in side_cables:
            for x, y in pts[2:-1:3]:
                art.circle(x, y, sw(1.3), Y)
        for t in towers:
            art.circle(t, tt - 3, sw(2.6), R)


def sailboat(art, x, wy, s, p):
    line = p.get("sail_line", K)
    art.path(f"M{f1(x - 15 * s)} {f1(wy - 5 * s)} L{f1(x + 17 * s)} {f1(wy - 5 * s)} "
             f"L{f1(x + 12 * s)} {f1(wy)} L{f1(x - 11 * s)} {f1(wy)} Z", p["hull"], line, 1.5)
    art.line(x, wy - 5 * s, x, wy - 50 * s, line, 1.6)
    art.path(f"M{f1(x + 1.5)} {f1(wy - 48 * s)} Q{f1(x + 15 * s)} {f1(wy - 26 * s)} {f1(x + 21 * s)} {f1(wy - 8 * s)} "
             f"L{f1(x + 1.5)} {f1(wy - 8 * s)} Z", p["sail"], line, 1.5)
    art.path(f"M{f1(x - 1.5)} {f1(wy - 45 * s)} Q{f1(x - 9 * s)} {f1(wy - 24 * s)} {f1(x - 16 * s)} {f1(wy - 7 * s)} "
             f"L{f1(x - 1.5)} {f1(wy - 7 * s)} Z", p["sail"], line, 1.5)
    art.line(x + 1.5, wy - 8 * s, x + 22 * s, wy - 8 * s, line, 1.4)
    if s > 0.6:  # sail seams
        for k in (0.3, 0.55, 0.78):
            yk = wy - 48 * s + (40 * s) * k
            art.line(x + 2.5, yk, x + 2.5 + 19 * s * k ** 0.8, yk + 3, line, 0.6)
    for k, ln in ((0, 26), (5, 18)):
        art.line(x - 14 * s - ln * s, wy + 2 + k * s * 0.4, x - 12 * s, wy + 1 + k * s * 0.2, p["hi"], 1.4)
    art.line(x - 9 * s, wy + 3, x + 10 * s, wy + 3, p["lo"], 1.2)


def screwpile_lighthouse(art, x, wy, p):
    """A hexagonal cottage lighthouse on screwpile legs, like Thomas Point Shoal."""
    line = p.get("house_line", K)
    plat = wy - 18
    for dx in (-20, -10, 0, 10, 20):
        art.line(x + dx * 0.85, plat, x + dx, wy + 2, line if p["house"] != K else B, 1.6)
    art.path(f"M{x - 17} {f1(plat + 2)} L{x - 6} {f1(wy - 2)} L{x + 6} {f1(plat + 2)} L{x + 17} {f1(wy - 2)}",
             "none", line if p["house"] != K else B, 0.9)
    for dx in (-20, -10, 0, 10, 20):
        art.line(x + dx, wy + 4, x + dx, wy + 12, p["lo"], 1.2, stroke_dasharray="2 2")
    art.rect(x - 27, plat - 4, 54, 4, line)
    art.line(x - 26, plat - 10, x + 26, plat - 10, line, 1)
    for dx in range(-25, 27, 5):
        art.line(x + dx, plat - 10, x + dx, plat - 4, line, 0.8)
    top, bot = plat - 26, plat - 4
    art.path(pts_path([(x - 21, top + 2), (x - 11, top), (x - 11, bot), (x - 21, bot - 1)], True), p["house_shade"] if p["house"] != K else K, line, 1.4)
    art.path(pts_path([(x + 21, top + 2), (x + 11, top), (x + 11, bot), (x + 21, bot - 1)], True), p["house"], line, 1.4)
    art.rect(x - 11, top, 22, bot - top, p["house"], line, 1.4)
    win = Y if p.get("lights") else K
    for wx in (x - 6, x + 3):
        art.rect(wx, top + 6, 3.5, 6, win)
    art.rect(x - 17.5, top + 7, 2.5, 5, win)
    art.path(pts_path([(x - 24, top + 2), (x + 24, top + 2), (x + 9, top - 12), (x - 9, top - 12)], True), p["roof"], line, 1.5)
    art.rect(x - 9, top - 14, 18, 2.5, line)
    lamp = Y if p.get("lights") or p["house"] != K else K
    art.rect(x - 5, top - 24, 10, 10, lamp, line if p["house"] != K else B, 1.4)
    art.line(x, top - 24, x, top - 14, line if p["house"] != K else B, 0.8)
    art.path(f"M{x - 6.5} {f1(top - 23.5)} Q{x} {f1(top - 32)} {x + 6.5} {f1(top - 23.5)} Z", line if p["house"] != K else B)
    art.circle(x, top - 31, 1.6, line if p["house"] != K else B)
    if p.get("beam"):
        art.path(pts_path([(x - 4, top - 19), (x - 190, top - 44), (x - 190, top + 2)], True), "url(#flash)")
    return top - 19


def chesapeake(art, mood, scene):
    p = CHESAPEAKE[mood]
    rng = random.Random(11)
    near_y, far_y = HY + 4, HY + 1

    # Eastern Shore treeline on the horizon, then the water
    shore = lambda x: HY - 1 + 1.2 * math.sin(x / 37)
    treeline(art, shore, [(0, 210), (250, 520), (560, 800)], rng, p["shore"], p["shore_line"], top=(2, 4))
    art.rect(0, HY, 800, 480 - HY, p["water"])
    art.line(0, HY, 800, HY, p["shore_line"], 1.2)

    # Ripples (longer and further apart toward the viewer) and the sun/moon path
    gx = SKY_LIGHT_X.get(scene) if p.get("glint") else None
    y, gap = HY + 3, 2.2
    while y < 316:
        depth = (y - HY) / 60
        x = rng.uniform(-20, 10)
        while x < 800:
            ln = rng.uniform(4, 12) * (1 + depth * 2.2)
            if rng.random() < 0.55:
                art.line(x, y, x + ln, y, p["hi"] if rng.random() < 0.6 else p["lo"], 0.8 + depth * 1.4)
            x += ln + rng.uniform(6, 22) * (1 + depth)
        if gx is not None:
            half = 14 + (y - HY) * 1.1
            for _ in range(3):
                cx, ln = gx + rng.uniform(-half, half), rng.uniform(5, 14) * (1 + depth)
                art.line(cx - ln / 2, y + 0.8, cx + ln / 2, y + 0.8, p["glint"], 1.2 + depth * 1.4)
        if p.get("caps") and y > HY + 10:
            for _ in range(5):
                cx = rng.uniform(0, 800)
                art.path(f"M{f1(cx)} {f1(y)} l5 -3 l5 3", "none", W, 1.4)
        y += gap
        gap *= 1.16

    # The twin spans (the far one first, fainter and offset), with tower reflections
    bay_bridge(art, 22, -6, p["span2"], 0.65, p.get("lights"), far_y)
    bay_bridge(art, 0, 0, p["span"], 1.0, p.get("lights"), near_y)
    for t in TOWERS:
        for dx in (-6, 6):
            art.line(t + dx, near_y + 4, t + dx * 1.2, near_y + 34, Y if p.get("lights") else p["lo"], 1.6, stroke_dasharray="3 4")

    if p.get("gulls"):
        for gx_, gy, sz in ((338, 172, 1.0), (362, 184, 0.8), (606, 206, 0.9), (585, 190, 0.7)):
            art.path(f"M{gx_} {gy} q{f1(4 * sz)} {f1(-5 * sz)} {f1(8 * sz)} 0 q{f1(4 * sz)} {f1(-5 * sz)} {f1(8 * sz)} 0",
                     "none", p["gulls"], 1.6)

    if p.get("sail"):
        sailboat(art, 650, HY + 9, 0.42, p)
        sailboat(art, 262, HY + 26, 0.9, p)
    if p.get("floats"):
        for fx, fy in ((420, 284), (446, 296), (476, 289)):
            art.ellipse(fx, fy + 2, 6, 1.6, "none", W, 1)
            art.circle(fx, fy - 1, 2.6, R if fx != 446 else Y, K, 1)

    screwpile_lighthouse(art, 712, 292, p)

    # Foreground marsh with a few old pilings and a gull
    def bank(x):
        return 289 + 15 * (x / 236) ** 2 - 1.5 * math.sin(x / 9)
    marsh_pts = [(x, bank(x)) for x in range(0, 237, 4)]
    art.path(pts_path(marsh_pts) + " L236 316 L0 316 Z", p["marsh"], p["shore_line"] if mood in ("night", "storm") else K, 2)
    for blade, wd, hmin, hmax in ((p["blade"], 1.5, 9, 20), (p["blade2"], 1.1, 5, 13)):
        d = []
        for x in range(2, 232, 2):
            if rng.random() < 0.75:
                h = rng.uniform(hmin, hmax) * (1 - x / 400)
                d.append(f"M{x} {f1(bank(x) + 3)} q{f1(rng.uniform(-1, 1))} {f1(-h / 2)} {f1(rng.uniform(-5, 5))} {f1(-h)}")
        art.path(" ".join(d), "none", blade, wd)
    for px, top in ((168, 262), (186, 270), (202, 276)):
        art.rect(px - 3.5, top, 7, 316 - top, p["piling"], p.get("piling_line", K), 1.4)
        art.line(px - 1.5, top + 3, px - 1.5, 310, W if mood != "night" else B, 1)
        art.ellipse(px, top, 3.5, 1.4, W if mood != "night" else B, p.get("piling_line", K), 1)
        art.line(px - 4, top + 12, px + 4, top + 13, p.get("piling_line", K), 1.5)
    if mood not in ("night", "storm", "wet"):
        gx_, gy = 168, 262
        art.path(f"M{gx_ - 9} {gy - 6} Q{gx_ - 4} {gy - 13} {gx_ + 4} {gy - 11} L{gx_ + 7} {gy - 8} Q{gx_ + 2} {gy - 2} {gx_ - 9} {gy - 6} Z",
                 W, K, 1.3)
        art.path(f"M{gx_ - 8} {gy - 7} Q{gx_ - 3} {gy - 10} {gx_ + 3} {gy - 9} L{gx_ - 2} {gy - 6} Z", K)
        art.circle(gx_ + 4, gy - 13, 3.2, W, K, 1.3)
        art.path(f"M{gx_ + 7} {gy - 13} l4 0.8 l-4 1 Z", Y, K, 0.6)
        art.line(gx_ - 1, gy - 3, gx_ - 1, gy, K, 1)
        art.line(gx_ + 2, gy - 3, gx_ + 2, gy, K, 1)

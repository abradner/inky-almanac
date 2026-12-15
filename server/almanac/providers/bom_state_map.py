"""Where home falls on BOM's state-wide NSW warning map."""

import io
import math

# BOM's state-wide NSW warning map (severe weather, and the state severe
# thunderstorm warning) is one fixed template: 700 x 750, Mercator, the same
# extent every time. Fitted on 7 Dec 2026 to 15 town dots (Sydney 0.3 px,
# the rest within about 4 px; 1 px is about 1.75 km):
#   x = LON_A * lon + LON_B,  y = MERC_C * mercator(lat) + MERC_D
STATE_MAP_SIZE = (700, 750)
LON_A, LON_B = 52.771, -7421.42
MERC_C, MERC_D = -3042.34, -1485.08
# Two dots that pin the template: if either isn't where the fit puts it,
# this is some other map (a zoomed storm or flood map), and home can't be
# placed on it.
TEMPLATE_DOTS = ((-33.87, 151.21), (-31.95, 141.47))  # Sydney, Broken Hill
TOWN_DOT = (0, 0, 255)
LAND, SEA = (255, 242, 211), (219, 237, 255)
MARGIN_PX = 2  # the fit's error near the coast, plus a pixel


def _mercator(lat):
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def map_xy(lat, lon):
    """Where (lat, lon) falls on BOM's state warning map, in pixels."""
    return LON_A * lon + LON_B, MERC_C * _mercator(lat) + MERC_D


def _warm(p):
    """A warning area's fill (yellow today; a storm map's orange or red)."""
    return p[0] > 200 and p[2] < 100


def home_in_area(png, lat, lon):
    """True if home lies in the warning area on BOM's state warning map,
    False if outside it, None if this isn't that map (or home is off it).

    A warning's XML names whole forecast districts ("parts of ...
    Metropolitan"); only its map shows which parts. The town dots and labels
    drawn over the map hide what is under them, so the test widens past
    them: home is inside if warning colour lies within MARGIN_PX of the
    nearest pixel that is plain land, sea or warning."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(png)).convert("RGB")
    except Exception:
        return None
    if img.size != STATE_MAP_SIZE:
        return None
    px = img.load()
    w, h = img.size

    def near(x, y, r, test):
        return any(test(px[x + i, y + j]) for i in range(-r, r + 1) for j in range(-r, r + 1)
                   if 0 <= x + i < w and 0 <= y + j < h and i * i + j * j <= r * r)

    for t_lat, t_lon in TEMPLATE_DOTS:
        tx, ty = (round(v) for v in map_xy(t_lat, t_lon))
        if not near(tx, ty, 3, lambda p: p == TOWN_DOT):
            return None
    x, y = (round(v) for v in map_xy(lat, lon))
    if not (12 <= x < w - 12 and 12 <= y < h - 12):
        return None

    def plain(p):
        return p in (LAND, SEA) or _warm(p)

    r0 = next((r for r in range(0, 12) if near(x, y, r, plain)), None)
    if r0 is None:
        return None
    return near(x, y, r0 + MARGIN_PX, _warm)

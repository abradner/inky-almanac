"""Hazard and warning-map adapter: Bureau of Meteorology warnings for NSW.

Warnings come from BOM's public RSS, filtered to the areas that cover home
(Sydney Metropolitan, Hawkesbury-Nepean, ...). The map of the most specific
warning in force comes from its detailed warning page, which embeds the
threat-area map as a base64 PNG (there is no separate image URL).
"""

import base64
import hashlib
import io
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import replace

from ..domain import MapImage
from ..hazards import Hazard, category_of, wanted
from . import cache
from .base import HAZARD_TTL, CachedHazardFeed

BOM_WARNINGS_NSW = "https://reg.bom.gov.au/fwo/IDZ00054.warnings_nsw.xml"
MAP_CREDIT = "Map: Bureau of Meteorology"
MAP_STALE_AFTER = 10 * 60  # a storm map older than this is history, not a forecast



# How a BOM warning's category maps onto the poster's hazard kinds (its
# icon vocabulary). Anything else is "weather".
_KIND_OF = {"flood": "flood", "thunderstorm": "storm"}


def bom_hazards(rss_xml, cfg):
    """BOM NSW warnings that count for home, by the rules in `cfg`:

    - dropped if the title starts with a `bom_drop_prefixes` word (final,
      cancellation) or names a `bom_warning_ignore` word;
    - dropped if its category is in `warning_exclude`, whatever its area;
    - kept if its page is one of `bom_warning_products`, its category is in
      `warning_include`, or its title names one of `bom_warning_areas`.
    """
    out = []
    root = ET.fromstring(rss_xml)
    for item in root.iter("item"):
        raw = " ".join((item.findtext("title") or "").split())
        # "10/04:40 EDT Severe Thunderstorm Warning for ..." -> drop the stamp
        title = re.sub(r"^\d{1,2}/\d{2}:\d{2}\s+\w+\s+", "", raw)
        low = title.lower()
        link = (item.findtext("link") or "").strip()
        if low.startswith(cfg.bom_drop_prefixes) or any(i.lower() in low for i in cfg.bom_warning_ignore):
            continue
        category = category_of(title, cfg.warning_categories)
        near = any(p and p in link for p in cfg.bom_warning_products) or any(a.lower() in low for a in cfg.bom_warning_areas)
        if not wanted(category, near, cfg.warning_include, cfg.warning_exclude):
            continue
        parts = re.split(r"\s+for\s+", title, maxsplit=1)  # "Severe Thunderstorm Warning" | area
        name = parts[0].strip()
        area = re.sub(r"^(people in |the )", "", parts[1].strip()) if len(parts) > 1 else ""
        advice = any(w in name.lower() for w in cfg.bom_advice_words)
        specific = any(s in name.lower() for s in cfg.bom_specific) and "watch" not in name.lower()
        # The raw title carries the issue time, so a reissue is a new alert.
        out.append(Hazard(_KIND_OF.get(category, "weather"), "advice" if advice else "watch", name, None, "BOM",
                          specific=specific, ident="BOM:" + raw, url=link or None, detail=area, titled=True,
                          category=category))
    return out


def page_map(html):
    """(png bytes, issued text) from a BOM warning page, or (None, issued).

    BOM's detailed warning pages embed their threat-area map as a base64 PNG
    right in the page; there is no separate image URL to fetch."""
    issued = None
    if re.search(r"\bcancel(?:lation|led)\b", re.sub(r"<[^>]+>", " ", html[:20000]), re.I):
        return None, None  # a cancellation's map shows nothing current
    m = re.search(r"Issued at ([^<]+?)\.\s*<", html)
    if m:
        issued = " ".join(m.group(1).split())
        t = re.match(r"(\d{1,2}:\d{2} ?[ap]m)", issued)  # "5:13 pm Friday, 13 November 2026" -> "5:13 pm"
        issued = t.group(1) if t else issued
    found = re.findall(r"""<img[^>]+src=["']data:image/png;base64,([A-Za-z0-9+/=\s]+)["']""", html)
    if not found:
        return None, issued
    # The map is by far the largest embedded image (logos and icons are tiny).
    data = base64.b64decode(re.sub(r"\s", "", max(found, key=len)))
    return (data if valid_map_png(data) else None), issued


MAX_MAP_PIXELS = 4_000_000  # BOM maps are ~700x750; refuse anything absurd


def valid_map_png(data):
    """A complete, sane PNG: checked before it is cached, so a truncated or
    hostile image can never reach the renderer."""
    from PIL import Image

    if not data or not data.startswith(b"\x89PNG"):
        return False
    try:
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_MAP_PIXELS:
            return False
        img.verify()
        return True
    except Exception:
        return False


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


def check_rss(xml_text):
    if ET.fromstring(xml_text).find("channel") is None:
        raise ValueError("not an RSS document")


class BomWarnings(CachedHazardFeed):
    name = "BOM"
    cache_name = "bom-warnings.json"

    def fetch(self):
        return self.get_text(BOM_WARNINGS_NSW)

    def check(self, data):
        check_rss(data)

    def parse(self, data, now):
        return bom_hazards(data, self.cfg)


def load_warning_map(cfg, hazards, now, get_text):
    """The map of the most specific BOM warning in force, if its page has one.

    Every candidate is classified first (its map fetched, home placed on
    it), so a warning whose map leaves home out is demoted before the
    dismissal key is built, whichever warning's map is shown."""
    candidates = [h for h in hazards if h.source == "BOM" and h.specific and h.url]
    candidates.sort(key=lambda h: (0 if any(p in h.url for p in cfg.bom_map_first) else 1, h.rank))
    maps = []
    for h in candidates:
        # Keyed by this issue of the warning, not just its page: BOM reuses
        # product pages (IDN21035) across events, and an old storm track
        # must never sit under a new warning.
        key = hashlib.sha256((h.url + "|" + h.ident).encode()).hexdigest()[:12]

        def fetch(url=h.url):
            png, issued = page_map(get_text(url))
            inside = home_in_area(png, cfg.latitude, cfg.longitude) if png else None
            return {"png": base64.b64encode(png).decode() if png else None, "issued": issued, "inside": inside}

        data, _ = cache.cached(cfg, f"warnmap-{key}.json", fetch, now, ttl=HAZARD_TTL, stale_after=MAP_STALE_AFTER)
        if not (data and data.get("png")):
            continue
        png = base64.b64decode(data["png"])
        inside = data["inside"] if "inside" in data else home_in_area(png, cfg.latitude, cfg.longitude)
        if inside is False:
            # The warning names home's district, but its map leaves home
            # out: a notice (a small badge saying so), not a map.
            # (Hazards are frozen: swap this one in the caller's list.)
            hazards[hazards.index(h)] = replace(h, specific=False, outside=True)
            continue
        maps.append((h, png, data.get("issued") or ""))
    if not maps:
        return None
    h, png, issued = maps[0]
    return MapImage(png=png, title=h.where, area=h.detail, issued=issued, credit=MAP_CREDIT,
                    key=warning_key(hazards), captioned=True)


def warning_key(hazards):
    """What a dismissal is for: the names of the BOM warnings in force that
    cover home (or might). A reissue of the same warnings keeps it; a
    different warning, or a reissue that newly takes in home, changes it."""
    return "|".join(sorted({h.where for h in hazards if h.source == "BOM" and h.specific and h.url}))


class BomWarningMaps:
    """The WarningMapProvider for BOM warning pages."""

    name = "bom"

    def __init__(self, cfg, get_text=None):
        self.cfg = cfg
        self.get_text = get_text or (lambda url: cache.get_text(url, cfg.user_agent))

    def warning_map(self, hazards, now):
        return load_warning_map(self.cfg, hazards, now, self.get_text)

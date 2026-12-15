"""Warning-map adapter: the map embedded in a BOM warning's page.

The map of the most specific warning in force comes from its detailed
warning page, which embeds the threat-area map as a base64 PNG (there is no
separate image URL). Where home falls on it is bom_state_map.py.
"""

import base64
import hashlib
import io
import re
from dataclasses import replace

from ..domain import MapImage
from ..warning_rules import WarningRules
from . import cache
from .base import HAZARD_TTL
from .bom_state_map import home_in_area

MAP_CREDIT = "Map: Bureau of Meteorology"
MAP_STALE_AFTER = 10 * 60  # a storm map older than this is history, not a forecast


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


def load_warning_map(cfg, hazards, now, get_text, rules):
    """The map of the most specific BOM warning in force, if its page has one.

    Every candidate is classified first (its map fetched, home placed on
    it), so a warning whose map leaves home out is demoted before the
    dismissal key is built, whichever warning's map is shown."""
    candidates = [h for h in hazards if h.source == "BOM" and h.specific and h.url]
    candidates.sort(key=lambda h: (0 if any(p in h.url for p in rules.map_first) else 1, h.rank))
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
        return load_warning_map(self.cfg, hazards, now, self.get_text, WarningRules.from_config(self.cfg))

"""Hazard badges drawn over the picture, and the text they carry."""

from PIL import ImageDraw

from .. import conditions as cond_mod
from . import layout
from .fonts import BOLD
from .layout import H
from .text import fit_text
from ..palette import BLACK, GREEN, ORANGE, RED, WHITE, YELLOW


# AFDRS colours: (fill, text)
_FIRE = {
    "MODERATE": (GREEN, WHITE),
    "HIGH": (YELLOW, BLACK),
    "EXTREME": (ORANGE, BLACK),
    "CATASTROPHIC": (RED, WHITE),
}


# Australian Warning System colours: (fill, text)
_AWS = {"emergency": (RED, WHITE), "watch": (ORANGE, BLACK), "advice": (YELLOW, BLACK)}
_AWS_WORDS = {"emergency": "EMERGENCY", "watch": "WATCH AND ACT", "advice": "ADVICE"}
MAX_BADGES = 4


def hazard_text(h):
    if h.titled:  # e.g. "SEVERE THUNDERSTORM WARNING"
        return h.where.upper() + (" · HOME OUTSIDE AREA" if h.outside else "")
    where = h.where if h.km in (None, 0) else f"{h.where} {h.km:.0f} km"
    return f"{h.kind.upper()} · {_AWS_WORDS[h.level]} · {where}"


class Badge(tuple):
    """(text, fill, ink); .small marks a region-wide notice, drawn smaller."""

    small = False


def _badge(text, fill, ink, small=False):
    b = Badge((text, fill, ink))
    b.small = small
    return b


def badges_for(cond):
    """[(text, fill, ink)] for the conditions worth showing, most urgent first.

    Emergency warnings, then a total fire ban, then the other hazards by level
    and distance, then fire danger (only from HIGH: MODERATE is most of the
    season), then smoke. At most MAX_BADGES; the last says how many more."""
    out = []
    if cond is None:
        return out
    hazards = list(cond.hazards or [])
    shown = cond.warning.title if getattr(cond, "warning", None) else None
    for h in [h for h in hazards if h.level == "emergency"]:
        out.append(_badge(hazard_text(h), *_AWS["emergency"]))
    # Specific hazards before every broad notice, so a fire ban can never push
    # a nearby fire out of the (short, over a map) list.
    for h in [h for h in hazards if h.level != "emergency" and h.specific]:
        if h.titled:  # the warning system's colours don't apply to titled warnings
            if h.where != shown:  # the map and caption already say this one
                out.append(_badge(hazard_text(h), WHITE, RED))
        else:
            out.append(_badge(hazard_text(h), *_AWS[h.level]))
    if cond.unavailable:  # say so, rather than look like a quiet day
        out.append(_badge("NO LIVE HAZARD DATA: " + ", ".join(cond.unavailable), WHITE, BLACK, small=True))
    if cond.fire_ban:
        out.append(_badge("TOTAL FIRE BAN", RED, WHITE, small=True))
    for h in [h for h in hazards if h.level != "emergency" and not h.specific]:
        out.append(_badge(hazard_text(h), WHITE, BLACK, small=True))  # region-wide notices
    if cond.fire_rating and cond.fire_rating != "MODERATE":
        fill, ink = _FIRE[cond.fire_rating]
        out.append(_badge(f"FIRE DANGER  {cond.fire_rating}", fill, ink, small=True))
    if cond.aqi is not None:
        fill = RED if cond.aqi >= 151 else ORANGE
        # Category only: the exact number drifts every fetch and would force refreshes.
        out.append(_badge(f"AIR QUALITY {cond_mod.aqi_label(cond.aqi).upper()}", fill, WHITE if fill == RED else BLACK, small=True))
    cap = 2 if shown else MAX_BADGES  # over a map, keep most of it visible
    if len(out) > cap:
        extra = len(out) - (cap - 1)
        out = out[: cap - 1] + [_badge(f"+{extra} MORE · HAZARDS NEAR ME", WHITE, BLACK, small=True)]
    return out


def draw_badges(canvas, cond, x=12, y=12):
    """Pills over the photo's top-left corner, with a white halo so they read
    against any dithered background."""
    d = ImageDraw.Draw(canvas)
    if getattr(cond, "warning", None):
        y = H - 12 - 2 * 34  # over a map, sit at the bottom-left, clear of its title
    for badge in badges_for(cond):
        text, fill, ink = badge
        f = BOLD(12) if badge.small else BOLD(15)
        h = 22 if badge.small else 28
        text = fit_text(d, text, f, layout.PHOTO_W - 2 * x - 22)
        w = int(d.textlength(text, font=f)) + 18
        d.rounded_rectangle([x - 3, y - 3, x + w + 3, y + h + 3], radius=h // 2 + 2, fill=WHITE)
        d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=fill, outline=BLACK, width=2)
        d.text((x + 9, y + (3 if badge.small else 5)), text, font=f, fill=ink)
        y += h + (6 if badge.small else 10)

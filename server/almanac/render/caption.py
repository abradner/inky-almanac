"""The picture's caption: photo title and credit, or a warning's lines, plus
the source stamp; fitted bottom-up into the space left."""

import re

from . import layout
from .fonts import C, CB, CI
from .layout import H
from .text import fit_text, wrap
from ..palette import BLACK, RED


def _caption_lines(d, photo, *, now, forecast, cfg, poster_day=None, warning=None, cond=None, observed=None):
    """(text, font, ink) lines for the picture's caption, the source stamp,
    and in map mode the list of warnings in force (instead of badges over the
    map)."""
    lines = []
    if warning:
        for t in wrap(d, warning.title, CB(15), layout.SIDE_W, 2):
            lines.append((t, CB(15), RED))
        # BOM's suffix adds nothing a district list doesn't already say.
        area = re.sub(r"\s+(forecast|fire weather) districts?\.?$", "", warning.area or "", flags=re.I).rstrip(".")
        for t in wrap(d, area, C(13), layout.SIDE_W, 2):
            lines.append((t, C(13), BLACK))
        # A map that prints its own issue time and source in its header
        # (the stamp below credits the source too) doesn't need a line
        # saying so again: it would cost the chart its height.
        if not warning.captioned:
            credit = ("Issued " + warning.issued + " · " if warning.issued else "") + warning.credit
            lines.append((fit_text(d, credit, C(12), layout.SIDE_W), C(12), BLACK))
        for text, ink in warning_lines(cond, warning):
            for t in wrap(d, text, C(13), layout.SIDE_W, 2):
                lines.append((t, C(13), ink))
    elif photo is not None:
        for t in wrap(d, photo.title, CI(15), layout.SIDE_W, 2):
            lines.append((t, CI(15), BLACK))
        lines.append((fit_text(d, photo.credit, C(12), layout.SIDE_W), C(12), BLACK))
    # No clock time here: it would change the picture (and force a 40 s
    # refresh) every hour even when nothing else did.
    day_fc = forecast.day(poster_day) if forecast else None
    source = day_fc.source if day_fc is not None and day_fc.source else (forecast.source if forecast else "")
    station = observed.credit if observed is not None else ""  # whose gauge the rain figures come from
    stamp, colour = " · ".join(p for p in (cfg.place, source, station) if p), BLACK
    if forecast is not None:
        age_h = (now.timestamp() - forecast.fetched_at) / 3600
        if age_h >= 3:
            # Coarse buckets: an hourly-changing "N h old" would force a 40 s
            # refresh every hour of an outage.
            age = "a day" if age_h >= 24 else "12 h" if age_h >= 12 else "3 h"
            stamp, colour = f"{cfg.place} · forecast over {age} old", RED
    lines.append((fit_text(d, stamp, C(11), layout.SIDE_W), C(11), colour))
    return lines


def _fit_caption(lines, y_min, floor=None):
    """Bottom-aligned on `floor` (default: the panel's bottom margin); drop
    lines from the end of the warnings list (never the stamp) rather than
    overlap the panel above y_min."""
    lines = list(lines)
    floor = H - 6 if floor is None else floor
    while len(lines) > 2 and floor - sum(f.size + 3 for _, f, _ in lines) - 4 < y_min + 4:
        del lines[-2]
    return lines


def _draw_caption(d, lines, x, rule_y):
    d.line([(x, rule_y), (x + layout.SIDE_W, rule_y)], fill=BLACK, width=1)
    y = rule_y + 4
    for text, f, ink in lines:
        d.text((x, y), text, font=f, fill=ink)
        y += f.size + 3


_LEVEL_WORDS = {"emergency": "emergency", "watch": "watch and act", "advice": "advice"}
# Short forms for the map-mode list, where a wrapped line costs the rain
# chart its height. Only ones a reader in NSW knows on sight.
_SHORT = ((" National Park", " NP"), (" State Forest", " SF"), (" State Conservation Area", " SCA"))


def _short(text):
    for long, short in _SHORT:
        text = text.replace(long, short)
    return text


def list_text(h):
    """Sentence-case line for the text panel: "Storm advice: Western Sydney"."""
    if h.titled:
        return h.where + (f": {h.detail}" if h.detail else "") + (" (home outside the area)" if h.outside else "")
    where = _short(h.where) if h.km in (None, 0) else f"{_short(h.where)} ({h.km:.0f} km)"
    return f"{h.kind.capitalize()} {_LEVEL_WORDS[h.level]}: {where}"


def warning_lines(cond, warning):
    """Text lines for the warnings in force besides the mapped one, specific
    first, then a one-line digest of the broad notices."""
    if cond is None:
        return []
    out = []
    for h in cond.hazards or []:
        if h.specific and h.where != warning.title:
            out.append(("• " + list_text(h), RED if h.level == "emergency" else BLACK))
    broad = [list_text(h) for h in (cond.hazards or []) if not h.specific]
    if cond.fire_ban:
        broad.insert(0, "Fire ban")
    if cond.unavailable:
        broad.append("no live data: " + ", ".join(cond.unavailable))
    if broad:
        out.append(("Also: " + " · ".join(broad), BLACK))
    return out

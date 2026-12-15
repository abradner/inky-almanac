"""The coming hour (icon, temperature, top fact) and the facts table below it."""

import re

from .. import facts as facts_mod, icons
from ..domain import describe
from . import layout
from .fonts import BOLD, C, CB
from .text import _deg, _ink_top, fit_text, wrap
from ..palette import BLACK


def _hour_label(h):
    def f(hr):
        hr %= 24
        return ("12" if hr % 12 == 0 else str(hr % 12)), ("am" if hr < 12 else "pm")

    (a, ap), (b, bp) = f(h), f(h + 1)
    return f"{a}{'' if ap == bp else ap}–{b}{bp}"


def hour_icon(code):
    return "hail" if code in facts_mod.HAIL else describe(code)[1]


HERO_ICON = 62


def glue_units(text):
    """No-break spaces before units, so a wrapped value never strands "mm"."""
    return re.sub(r" (mm|km/h)\b", "\u00a0\\1", text)


def _hero(d, coming, x, y):
    """The coming hour's icon (never shrunk), its label over its temperature,
    and the top fact right-aligned: value large, label small underneath."""
    d.section = "hero"
    hour = coming.hour
    label = _hour_label(coming.label_hour).upper()
    temp = _deg(hour.temp if coming.temp is None else coming.temp)  # observed now, when fresh
    col_w = max(d.textlength(label, font=CB(13)), d.textlength(temp, font=BOLD(50)))
    avail = layout.SIDE_W - HERO_ICON - 4 - col_w - 8
    if coming.facts:
        top = coming.facts[0]
        # The largest size whose words each fit the column: a long word
        # ("Observatory", 4 Dec 2026) cut to "Observat…" says nothing.
        for size in ((18, 16, 14, 12) if top.score >= 50 else (16, 14, 12)):
            vf = CB(size)
            values = wrap(d, glue_units(top.value), vf, avail, 3)
            if not any(v.endswith("…") for v in values):
                break
        small = top.label.lower() + (" · " + top.sub if top.sub else "")
        notes = wrap(d, glue_units(small), C(12), avail, 2)
        ink = top.ink
    else:
        vf = CB(16)
        values, notes, ink = [describe(hour.code)[0]], ["nothing unusual"], BLACK
    vh = vf.size + 3
    right_h = len(values) * vh + len(notes) * 14
    col_h = 13 + 4 + 37
    h = max(HERO_ICON, right_h, col_h)
    icons.weather(d, hour_icon(hour.code), x, y + (h - HERO_ICON) // 2, HERO_ICON)
    cx, cy = x + HERO_ICON + 4, y + (h - col_h) // 2
    d.text((cx, cy - _ink_top(CB(13), label)), label, font=CB(13), fill=BLACK)
    d.text((cx, cy + 17 - _ink_top(BOLD(50), temp)), temp, font=BOLD(50), fill=BLACK)
    d.section = "hero.fact"
    ry = y + (h - right_h) // 2
    for v in values:
        d.text((x + layout.SIDE_W, ry), v, font=vf, fill=ink, anchor="ra")
        ry += vh
    for n in notes:
        d.text((x + layout.SIDE_W, ry), n, font=C(12), fill=BLACK, anchor="ra")
        ry += 14
    return y + h


def _facts_table(d, rows, x, y):
    """Two columns: label | value (· sub). Hazards read name | when."""
    d.section = "facts"
    right = x + layout.SIDE_W
    for f in rows:
        base = y + 14  # one baseline per row, whatever the fonts
        if f.hazard:
            d.text((x, base), f.value, font=CB(15), fill=f.ink, anchor="ls")
            d.text((right, base), f.label, font=C(13), fill=BLACK, anchor="rs")
            y += 18
            continue
        vw = d.textlength(f.value, font=CB(15))
        sub = f" · {f.sub}" if f.sub else ""
        sw = d.textlength(sub, font=C(12)) if sub else 0
        lw = d.textlength(f.label, font=C(13))
        own_line = sub and lw + 8 + vw + sw > layout.SIDE_W  # the sub-text drops to a line of its own
        vx = right - vw - (0 if own_line else sw)
        d.text((x, base), fit_text(d, f.label, C(13), vx - x - 8), font=C(13), fill=BLACK, anchor="ls")
        d.text((vx, base), f.value, font=CB(15), fill=f.ink, anchor="ls")
        if sub and not own_line:
            d.text((vx + vw, base), sub, font=C(12), fill=BLACK, anchor="ls")
        y += 18
        if own_line:
            d.text((right, y + 11), sub.lstrip(" ·"), font=C(12), fill=BLACK, anchor="rs")
            y += 14
    return y

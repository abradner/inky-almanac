"""The sun and moon row."""

from datetime import datetime

from .. import astro, icons
from . import layout
from .fonts import C, CB
from .text import _clock
from ..palette import BLACK


SUN_ROW_H = 32



def _sun_moon(d, fc, x, y, *, now, poster_day, cfg):
    """A thin rule, then '↑5:45am ↓7:35pm' over the day length on the left,
    and the moon's phase on the right, drawn as it looks from this hemisphere."""
    d.section = "sun"
    d.line([(x, y), (x + layout.SIDE_W, y)], fill=BLACK, width=1)
    y += 5
    # DejaVu has a ☀, but as a glyph it can only be one ink: draw the sun.
    icons.sun(d, x + 6, y + 8, 4, ray=(2, 5), ray_w=2, outline=1)
    d.text((x + 16, y), f"↑{_clock(fc.sunrise)} ↓{_clock(fc.sunset)}", font=CB(14), fill=BLACK)
    hrs, mins = divmod(int((fc.sunset - fc.sunrise).total_seconds() // 60), 60)
    d.text((x, y + 17), f"{hrs}h {mins:02d}m daylight", font=C(12), fill=BLACK)
    moment = datetime.combine(poster_day, datetime.min.time()).replace(hour=21, tzinfo=now.tzinfo)
    phase = astro.moon_phase(moment)
    r = 13
    icons.moon(d, x + layout.SIDE_W - r - 1, y + 14, r, phase, southern=cfg.latitude < 0)
    for i, word in enumerate(astro.phase_name(phase).split(" ", 1)):
        d.text((x + layout.SIDE_W - 2 * r - 8, y + 1 + i * 14), word, font=C(13), fill=BLACK, anchor="ra")

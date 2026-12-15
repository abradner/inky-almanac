"""The text panel's header: day, date, the day's icon and the lead max/min pair."""

from datetime import timedelta

from .. import icons
from .fonts import BOLD, C, CB
from .text import _deg, _ink_top, fit_text
from . import layout
from ..palette import BLACK, BLUE, RED


DAY_FONTS = [(BOLD, 30), (BOLD, 28), (BOLD, 26), (CB, 28), (CB, 26), (CB, 24), (CB, 22), (CB, 20)]


def header_icon_size(day_name):
    """The day's icon steps down as the day name grows."""
    return 40 if len(day_name) >= 9 else 48 if len(day_name) >= 8 else 56


def lead_pair(now, forecast, day_fc, is_tomorrow, high_leads_from=9):
    """((ink, temp, LABEL), (ink, temp, label) or None): the one max/min pair
    the header shows. The big one is whichever extreme comes next."""
    if is_tomorrow:  # from 6 pm the forecast is tomorrow's
        return (BLUE, day_fc.t_min, "LOW TONIGHT"), (RED, day_fc.t_max, "high tomorrow")
    if now.hour < high_leads_from:
        return (BLUE, day_fc.t_min, "OVERNIGHT LOW"), (RED, day_fc.t_max, "high today")
    tonight = forecast.day(now.date() + timedelta(days=1)) if forecast else None
    return (RED, day_fc.t_max, "HIGH TODAY"), (None if tonight is None else (BLUE, tonight.t_min, "low tonight"))


def _header(d, x, y, *, now, forecast, day_fc, is_tomorrow, cfg):
    """Day name and date on the left (always today's: the date never moves in
    the evening); on the right the forecast day's icon beside the big
    extreme, and the other extreme in small type underneath both."""
    d.section = "header"
    name, date_s = now.strftime("%A"), now.strftime("%-d %B")
    right = x + layout.SIDE_W
    block_w = other_w = 0
    bottom = y
    if day_fc is not None:
        (ink, t, label), other = lead_pair(now, forecast, day_fc, is_tomorrow, cfg.high_leads_from)
        size = header_icon_size(name)
        num = _deg(t)
        tw = max(d.textlength(label, font=CB(10)), d.textlength(num, font=BOLD(34)))
        block_w = size + 4 + tw
        d.section = "header.pair"
        icons.weather(d, day_fc.icon, right - block_w, y, size)
        d.text((right, y), label, font=CB(10), fill=ink, anchor="ra")
        d.text((right, y + 13 - _ink_top(BOLD(34), num)), num, font=BOLD(34), fill=ink, anchor="ra")
        oy = y + max(size, 13 + 36) + 2
        if other is not None:
            o_ink, o_t, o_label = other
            val = _deg(o_t)
            vw = d.textlength(val, font=CB(12))
            lab = o_label + " "
            other_w = vw + d.textlength(lab, font=C(12))
            d.text((right - vw, oy), val, font=CB(12), fill=o_ink)
            d.text((right - other_w, oy), lab, font=C(12), fill=BLACK)
        bottom = oy + 15
    d.section = "header.day"
    avail = layout.SIDE_W - max(block_w, other_w) - 6 if block_w else layout.SIDE_W
    face, size = next(((f, s) for f, s in DAY_FONTS if d.textlength(name, font=f(s)) <= avail), DAY_FONTS[-1])
    d.text((x, y), fit_text(d, name, face(size), avail), font=face(size), fill=BLACK)
    dy = y + size + 4
    d.text((x, dy), fit_text(d, date_s, C(18), avail), font=C(18), fill=BLACK)
    return max(bottom, dy + 22) + 1

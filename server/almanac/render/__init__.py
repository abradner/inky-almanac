"""Compose the 800x480 poster as an indexed image whose indices are panel inks.

Left: the landscape photo of the day, dithered to the seven inks.
Right: date, the day's weather, an hourly temperature/rain strip, sun and moon,
and the photo's caption and credit. Everything on the right is drawn with solid inks
so text stays crisp.

This package splits the poster by section (one module each); this file draws
the whole poster (render, draw_side) and re-exports the names the rest of the
code and the tests use. The layout's PHOTO_W / SIDE_X / SIDE_W are not copied
here: they are read live from `layout` (see `__getattr__` below), so they
always reflect the last render.
"""

# The imports below that this file does not use itself are the package's
# public names, re-exported for app.py and the tests.
from . import layout as geo
from ..facts import coming_hour
from ..palette import RED, BLACK, WHITE, new_canvas
from .badges import (MAX_BADGES, Badge, _badge, badges_for, draw_badges, hazard_text)
from .caption import _caption_lines, _draw_caption, _fit_caption, list_text, warning_lines
from .chart import (CHART_MAX, CHART_MIN, CHART_MIN_MAP, _clamp_x, _hourly_chart, _on_line, _overlap)
from .fonts import BOLD, C, CB, CI, COND, ITALIC, SANS, font
from .forecast_line import RAIN_NOTE_BLUE_FROM, _forecast_line, rain_note
from .header import DAY_FONTS, _header, header_icon_size, lead_pair
from .hero import HERO_ICON, _facts_table, _hero, _hour_label, glue_units, hour_icon
from .keys import BUTTON_X, D_BUTTON_X, DISMISS_H, button_keys, draw_dismiss, draw_key
from .layout import H, W, Recorder, set_layout
from .picture import _draw_radar, _placeholder_photo, dither_photo, draw_photo, draw_warning_map
from .sun import SUN_ROW_H, _sun_moon
from .text import _clock, _deg, _ink_top, fit_text, wrap


def __getattr__(name):
    """PHOTO_W, SIDE_X and SIDE_W live in `layout` and change with set_layout();
    resolving them here keeps `render.SIDE_X` current rather than a stale copy."""
    if name in ("PHOTO_W", "SIDE_X", "SIDE_W"):
        return getattr(geo, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def draw_side(canvas, day_fc, *, now, poster_day, is_tomorrow, forecast, photo, cfg, warning=None, cond=None,
              observed=None):
    """The text panel, top to bottom: header (day, date, the day's icon and
    one max/min pair), the forecast text, the coming hour and its facts, the
    hourly chart (which takes whatever height is left), sun and moon, and the
    caption (laid out bottom-up).

    Returns the layout it used: the box of each section, the caption's top,
    the chart's height and the ranked facts."""
    d = Recorder(canvas)
    x, y = geo.SIDE_X, 10
    y = _header(d, x, y, now=now, forecast=forecast, day_fc=day_fc, is_tomorrow=is_tomorrow, cfg=cfg)
    d.section = "forecast"
    if day_fc is None:
        d.text((x, y + 4), "No forecast yet", font=CB(20), fill=RED)
        d.text((x, y + 30), "Waiting for the forecast…", font=C(15), fill=BLACK)
        y += 52
    else:
        y = _forecast_line(d, day_fc, x, y, is_tomorrow)
    d.section = "rule"
    d.line([(x, y + 5), (x + geo.SIDE_W, y + 5)], fill=BLACK, width=2)
    y += 13

    coming = coming_hour(forecast, now, poster_day, is_tomorrow, observed=observed)
    if coming is not None:
        y = _hero(d, coming, x, y)
        y = _facts_table(d, coming.facts[1:5], x, y + 4)

    # Bottom-up: the caption first, then the sun row above it; the chart gets
    # what is left between them and the facts, clamped to CHART_MIN..CHART_MAX.
    lines = _caption_lines(d, photo, now=now, forecast=forecast, cfg=cfg, poster_day=poster_day, warning=warning, cond=cond,
                           observed=observed)
    sun_h = SUN_ROW_H + 6 if day_fc is not None else 0
    chart_min = (CHART_MIN_MAP if warning else CHART_MIN) + 8 if day_fc is not None else 0
    # In map mode the bottom row points at button D, which dismisses the map.
    floor = H - 6 - (DISMISS_H if warning else 0)
    kept = _fit_caption(lines, y + chart_min + sun_h, floor)
    if warning and sun_h and len(kept) < len(lines):
        sun_h = 0  # in map mode the warnings outrank sunrise times
        kept = _fit_caption(lines, y + chart_min, floor)
    cap_top = floor - sum(f.size + 3 for _, f, _ in kept) - 4  # the caption's rule
    bottom = cap_top - 5
    if sun_h:
        bottom -= sun_h
        _sun_moon(d, day_fc, x, bottom + 5, now=now, poster_day=poster_day, cfg=cfg)
    chart_h = 0
    if day_fc is not None:
        chart_h = max(CHART_MIN, min(CHART_MAX, int(bottom - (y + 8))))
        _hourly_chart(d, day_fc, x, y + 8, geo.SIDE_W, chart_h, now=None if is_tomorrow else now)
    d.section = "caption"
    _draw_caption(d, kept, x, cap_top)
    if warning:
        draw_dismiss(d)
    return {"boxes": d.boxes, "texts": d.texts, "marks": d.marks, "caption_top": cap_top, "chart_h": chart_h, "sun_row": bool(sun_h),
            "facts": coming.facts if coming else [], "caption_lines": len(kept), "caption_wanted": len(lines)}


def render(*, now, poster_day, is_tomorrow, forecast, photo, cfg, cond=None, layout=None, observed=None,
           radar=False):
    """The poster. Pass a dict as `layout` to get back what draw_side used
    (section boxes, the caption's top, the facts). In radar mode `radar` is
    the domain.RadarImage (or None while waiting for one): it takes the
    picture area, with the badges over it, and the photo isn't shown."""
    canvas = new_canvas((W, H), WHITE)
    warning = getattr(cond, "warning", None) if cond else None
    set_layout(500)
    if radar is not False:
        photo, warning = _draw_radar(canvas, radar, cond, cfg, now), None
    elif warning:
        try:
            set_layout(draw_warning_map(canvas, warning))
        except Exception as e:  # a bad map must never take the poster down
            print(f"warning map unusable ({e!r}); showing the photo", flush=True)
            warning = None
            cond.warning = None
            set_layout(500)
    if not warning and radar is False:
        draw_photo(canvas, photo)
        draw_badges(canvas, cond)  # over a map, warnings are listed in the text panel instead
    day_fc = forecast.day(poster_day) if forecast else None
    used = draw_side(canvas, day_fc, now=now, poster_day=poster_day, is_tomorrow=is_tomorrow, forecast=forecast, photo=photo, cfg=cfg,
              warning=warning, cond=cond, observed=observed)
    d = Recorder(canvas)
    for button, label in button_keys("radar" if radar is not False else "map" if warning else "photo", cfg).items():
        d.section = "key." + button
        draw_key(d, BUTTON_X[button], label)
    used["boxes"].update(d.boxes)
    if layout is not None:
        layout.update(used, side=(geo.SIDE_X, geo.SIDE_W), photo_w=geo.PHOTO_W)
    return canvas

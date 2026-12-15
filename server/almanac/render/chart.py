"""The hourly chart: rain-chance bars under a temperature line, with labels."""

from .fonts import C, CB
from .text import _deg
from ..palette import BLACK, BLUE, RED, WHITE


CHART_MIN, CHART_MAX = 48, 130
# On a warning day the rain chart matters more than the tail of the warnings
# list: in map mode the caption gives up lines before the chart goes below
# this.
CHART_MIN_MAP = 64


def _hourly_chart(d, fc, x, y, width, height, now):
    """6 am to 9 pm: rain-chance bars under a temperature line. The top 22 px
    are kept for labels; the bottom 16 px hold the hour labels."""
    d.section = "chart"
    hours = [h for h in fc.hours if 6 <= h.hour <= 21]
    if len(hours) < 2:
        return
    n, step = len(hours), width / len(hours)
    base = y + height - 16
    temps = [h.temp for h in hours]
    probs = [max(0, min(100, h.rain_prob)) for h in hours]
    lo, hi = min(temps), max(temps)
    span = max(4.0, hi - lo)

    def ty(t):
        return y + height - 18 - (t - lo) / span * (height - 40)

    def bar_top(p):
        return base - (p / 100 * (height - 38) if p > 4 else 0)

    def cx(i):
        return x + (i + 0.5) * step

    for i, p in enumerate(probs):
        if p > 4:
            x0 = x + i * step + 2
            d.rectangle([x0, bar_top(p), x0 + step - 5, base], fill=BLUE)
    d.line([(cx(i), ty(t)) for i, t in enumerate(temps)], fill=RED, width=4, joint="curve")
    i_now = next((i for i, h in enumerate(hours) if now is not None and h.hour == now.hour), None)
    if i_now is not None:
        # Dashed, black over the paper and the line but white over a bar:
        # pick the ink per pixel from what is already underneath.
        nx = int(cx(i_now))
        d.marks["now"] = (nx, int(y + 4), int(base))
        for yy in range(int(y + 4), int(base)):
            if (yy - int(y + 4)) % 6 < 3:
                for xx in (nx - 1, nx):
                    d.point((xx, yy), fill=WHITE if d.canvas.getpixel((xx, yy)) == BLUE else BLACK)
        d.polygon([(nx - 5, y), (nx + 5, y), (nx, y + 7)], fill=BLACK)
    d.line([(x, base), (x + width, base)], fill=BLACK, width=2)
    for i, h in enumerate(hours):
        if h.hour % 3 == 0:
            label = "12p" if h.hour == 12 else f"{h.hour % 12}{'a' if h.hour < 12 else 'p'}"
            d.text((_clamp_x(d, cx(i), label, C(12), x, width), y + height - 3), label, font=C(12), fill=BLACK, anchor="ms")

    # Labels: the extremes first (they matter most), then the rain labels.
    # Each tries its own hour, then half a bar and then a whole bar to
    # either side, wherever it is free. A rain label with
    # nowhere free is left out. An extreme is never left out: boxed in above
    # its point (the now-marker's arrowhead shares the top band), it tries
    # the same steps just below the point, and failing that stays put,
    # drawn last and outlined in white.
    avoid = []
    if i_now is not None:  # the marker's dashes and arrowhead
        avoid += [(nx - 2, y, nx + 3, base), (nx - 6, y, nx + 7, y + 8)]
    d.marks["labels"] = placed = []

    line = d.marks["line"] = [(cx(i), ty(t)) for i, t in enumerate(temps)]

    def place(i, text, fnt, yy, off_line=False):
        def box_at(px):
            return d.textbbox((px, yy), text, font=fnt, anchor="ms", stroke_width=2)

        def blocked(b):
            return any(_overlap(b, o) for o in avoid) or (off_line and _on_line(b, line))

        home = _clamp_x(d, cx(i), text, fnt, x, width)
        if not blocked(box_at(home)):
            return home, False
        for shift in (0.5, 1.0):
            for sign in (1, -1):  # whichever side is free
                px = home + sign * shift * step
                b = box_at(px)
                if b[0] >= x and b[2] <= x + width + 1 and not blocked(b):
                    return px, True
        return None, True

    def keep(text, fnt, px, yy):
        b = d.textbbox((px, yy), text, font=fnt, anchor="ms", stroke_width=2)
        avoid.append(b)
        placed.append((text, b))

    i_lo, i_hi = temps.index(lo), temps.index(hi)
    extremes = []
    for i, t, yy, ink in ((i_lo, _deg(lo), ty(lo) - 6, BLUE), (i_hi, _deg(hi), ty(hi) - 6, RED)):
        px, _ = place(i, t, CB(13), yy)
        if px is None:
            below = yy + 6 + 19  # the label's top just under the line
            px, _ = place(i, t, CB(13), below)
            yy = below if px is not None else yy
        px = _clamp_x(d, cx(i), t, CB(13), x, width) if px is None else px
        keep(t, CB(13), px, yy)
        extremes.append((t, px, yy, ink))
    # Rain: the wettest and the driest hour, each only where a bar is drawn.
    p_max, p_min = max(probs), min(probs)
    wanted = [probs.index(p_max)] if p_max > 4 else []
    if p_min > 4 and probs.index(p_min) not in wanted:
        wanted.append(probs.index(p_min))
    for i in wanted:
        p = probs[i]
        text = f"{p}%"
        inside = base - bar_top(p) >= 14  # white inside the bar's top, else blue above it
        yy = bar_top(p) + 10 if inside else bar_top(p) - 3
        # Off the temperature line too: drawn over it, the label hid the
        # line's sharpest drop under the now-marker (4 Dec 2026).
        # A preference, not a reason to drop the label: where no spot is
        # off the line, place it as before.
        px, moved = place(i, text, CB(10), yy, off_line=True)
        if px is None:
            px, moved = place(i, text, CB(10), yy)
        if px is None:
            continue
        keep(text, CB(10), px, yy)
        if inside and not moved:
            # White on its bar. A label is wider than a bar, so a blue halo
            # carries the white past the bar's edges instead of losing them.
            d.text((px, yy), text, font=CB(10), fill=WHITE, anchor="ms", stroke_width=2, stroke_fill=BLUE)
        else:  # above its bar, or nudged off it: blue, outlined so it reads on paper or bar
            d.text((px, yy), text, font=CB(10), fill=BLUE, anchor="ms", stroke_width=2, stroke_fill=WHITE)
    for t, px, yy, ink in extremes:
        d.text((px, yy), t, font=CB(13), fill=ink, anchor="ms", stroke_width=2, stroke_fill=WHITE)


def _on_line(box, points, pad=2):
    """Whether the 4 px temperature line passes through `box`."""
    x0, y0, x1, y1 = box
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        lo, hi = max(x0, ax), min(x1, bx)
        if lo > hi:
            continue
        for xx in (lo, hi, *range(int(lo) + 1, int(hi) + 1)):
            yy = ay + (by - ay) * ((xx - ax) / (bx - ax) if bx != ax else 0)
            if y0 - pad <= yy <= y1 + pad:
                return True
    return False


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _clamp_x(d, centre, text, fnt, x, width):
    """A centred label's centre, nudged so the label stays inside [x, x + width]."""
    half = d.textlength(text, font=fnt) / 2 + 2
    return min(max(centre, x + half), x + width - half)

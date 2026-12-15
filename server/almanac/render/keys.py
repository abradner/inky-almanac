"""The frame's button keys drawn along the poster's bottom edge."""

from .fonts import CB
from .layout import H
from ..palette import BLACK, WHITE


# The frame's buttons sit under the screen's bottom edge, evenly spaced, A
# to E at 800 / 5 * (n + 0.5). Checked on the panel on 7 Dec 2026: D is
# directly under the "O" of the map-mode source stamp, which is x = 562.
BUTTON_X = {"A": 80, "B": 240, "C": 400, "D": 560, "E": 720}
D_BUTTON_X = BUTTON_X["D"]
DISMISS_H = 14  # the "Dismiss ⌄" row


def draw_key(d, x, label):
    """`label ⌄` with the chevron right over the button at x: black, outlined
    in white so it reads over a photo, a map or the radar."""
    d.text((x - 9, H - 3), label, font=CB(12), fill=BLACK, anchor="rs", stroke_width=2, stroke_fill=WHITE)
    pts = [(x - 5, H - 10), (x, H - 5), (x + 5, H - 10)]
    d.line(pts, fill=WHITE, width=6)
    d.line(pts, fill=BLACK, width=2)


def draw_dismiss(d, x=D_BUTTON_X):
    """"Dismiss ⌄" over button D, in the text panel's bottom row (map mode)."""
    d.section = "dismiss"
    draw_key(d, x, "Dismiss")


def button_keys(picture, cfg):
    """{button: label} over the picture: what each button does with this
    picture up ("photo", "map" or "radar"). D's "Dismiss" lives in the text
    panel (draw_dismiss); E (safe mode at power-on) gets none."""
    radar = bool(getattr(cfg, "radar_provider", ""))
    if picture == "radar":
        return {"C": "Photo"}
    keys = {} if picture == "map" else {"A": "Refresh", "B": "New photo"}
    if radar:
        keys["C"] = "Radar"
    return keys

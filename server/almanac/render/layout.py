"""Poster geometry and the drawing recorder.

PHOTO_W, SIDE_X and SIDE_W are module state that set_layout() rebinds when a
warning map (narrower than a photo) gives the text panel more room. Other
modules must read them as attributes (`from . import layout`, then
`layout.SIDE_X`), never copy them with `from .layout import SIDE_X`: a copy
goes stale the first time the layout changes.
"""

from PIL import ImageDraw

W, H = 800, 480
PHOTO_W = 500
SIDE_X = PHOTO_W + 18
SIDE_W = W - SIDE_X - 16


def set_layout(photo_w):
    """Split the poster between the picture and the text panel. A warning map
    is narrower than a photo, so the text panel gets the space it frees."""
    global PHOTO_W, SIDE_X, SIDE_W
    PHOTO_W = photo_w
    SIDE_X = photo_w + 16
    SIDE_W = W - SIDE_X - 14


def _points(xy):
    flat = []
    for p in xy:
        if isinstance(p, (tuple, list)):
            flat.extend(p)
        else:
            flat.append(p)
    return flat[0::2], flat[1::2]


class Recorder:
    """An ImageDraw stand-in that draws, and also notes the bounding box of
    everything drawn under the current `section` name. draw_side returns those
    boxes, so tests can prove nothing spills out of the panel or into the
    caption."""

    def __init__(self, canvas):
        self._d = ImageDraw.Draw(canvas)
        self.canvas = canvas
        self.section = None
        self.boxes = {}
        self.texts = []  # (section, text, ink), in drawing order
        self.marks = {}  # positions worth testing (the chart's now-marker)

    def __getattr__(self, name):  # textlength, textbbox, ...
        return getattr(self._d, name)

    def note(self, x0, y0, x1, y1):
        if self.section is None:
            return
        b = self.boxes.get(self.section)
        self.boxes[self.section] = (x0, y0, x1, y1) if b is None else (
            min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1))

    def text(self, xy, text, fill=None, font=None, anchor=None, **kw):
        self._d.text(xy, text, fill=fill, font=font, anchor=anchor, **kw)
        self.texts.append((self.section, text, fill))
        if text.strip():
            self.note(*self._d.textbbox(xy, text, font=font, anchor=anchor, stroke_width=kw.get("stroke_width", 0)))

    def _shape(self, name, xy, kw):
        getattr(self._d, name)(xy, **kw)
        xs, ys = _points(xy)
        # Shapes cover their end pixels (+1 makes the box exclusive, like a
        # text box). A thick line only grows across its run: a level rule
        # gets taller, not longer.
        half = (kw.get("width") or 1) / 2 if name == "line" else 0
        grow_x = 0 if name == "line" and min(xs) != max(xs) and min(ys) == max(ys) else half
        grow_y = 0 if name == "line" and min(ys) != max(ys) and min(xs) == max(xs) else half
        self.note(min(xs) - grow_x, min(ys) - grow_y, max(xs) + 1 + grow_x, max(ys) + 1 + grow_y)

    def line(self, xy, **kw):
        self._shape("line", xy, kw)

    def rectangle(self, xy, **kw):
        self._shape("rectangle", xy, kw)

    def rounded_rectangle(self, xy, **kw):
        self._shape("rounded_rectangle", xy, kw)

    def ellipse(self, xy, **kw):
        self._shape("ellipse", xy, kw)

    def polygon(self, xy, **kw):
        self._shape("polygon", xy, kw)

    def point(self, xy, **kw):
        self._shape("point", xy, kw)

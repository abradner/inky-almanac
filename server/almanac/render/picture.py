"""The picture half of the poster: the dithered photo, a warning's map, the
radar, or a placeholder when there is no photo."""

from PIL import Image, ImageDraw, ImageEnhance

from . import layout
from .fonts import BOLD
from .layout import H
from ..dither import atkinson, map_inks
from ..palette import BLACK, BLUE, GREEN, INK_RGB, ORANGE, PNG_RGB, RED, YELLOW, _flat, palette_image
from .badges import draw_badges


def dither_photo(img, size, method="atkinson"):
    """Fit, boost and dither a photo into an index image of `size`.

    The inks are muted, so a little extra saturation and contrast before
    dithering brings back what a screen would show.
    """
    tw, th = size
    a, t = img.width / img.height, tw / th
    # Crop to fill when that loses at most 40% of the frame (a 3:2 landscape
    # loses ~31%); otherwise letterbox it on a white mat.
    loss = 1 - min(a, t) / max(a, t)
    if loss <= 0.40:
        if a > t:
            nw = int(img.height * t)  # centre crop
            img = img.crop(((img.width - nw) // 2, 0, (img.width - nw) // 2 + nw, img.height))
        else:
            nh = int(img.width / t)
            top = max(0, int((img.height - nh) * 0.4))  # keep a little more sky than floor
            img = img.crop((0, top, img.width, top + nh))
        box = (0, 0, tw, th)
    else:
        margin = 14
        if a > t:
            w = tw - 2 * margin
            h = int(w / a)
        else:
            h = th - 2 * margin
            w = int(h * a)
        box = ((tw - w) // 2, (th - h) // 2, (tw - w) // 2 + w, (th - h) // 2 + h)
    bw, bh = box[2] - box[0], box[3] - box[1]
    img = img.resize((bw, bh), Image.LANCZOS)
    img = ImageEnhance.Color(img).enhance(1.3)
    img = ImageEnhance.Contrast(img).enhance(1.1)
    img = ImageEnhance.Brightness(img).enhance(1.06)  # Atkinson darkens shadows
    if method == "atkinson":
        dithered = atkinson(img, INK_RGB, _flat(PNG_RGB))
    else:
        dithered = img.quantize(palette=palette_image(), dither=Image.Dither.FLOYDSTEINBERG)
    return dithered, box


def draw_photo(canvas, photo):
    d = ImageDraw.Draw(canvas)
    if photo is None:
        _placeholder_photo(d)
        return
    dithered, box = dither_photo(photo.image, (layout.PHOTO_W, H))
    canvas.paste(dithered, box[:2])
    if box != (0, 0, layout.PHOTO_W, H):
        d.rectangle([box[0] - 3, box[1] - 3, box[2] + 2, box[3] + 2], outline=BLACK, width=2)


def draw_warning_map(canvas, warning):
    """A warning's threat-area map (domain.MapImage) in place of the photo: fitted whole
    (it is a map, so no cropping), each of BOM's map colours given a fixed
    ink (dither.map_ink), no dithering, so labels and borders stay crisp."""
    import io

    img = Image.open(io.BytesIO(warning.png)).convert("RGB")
    a = img.width / img.height
    w, h = (layout.PHOTO_W, int(layout.PHOTO_W / a)) if a > layout.PHOTO_W / H else (int(H * a), H)
    img = img.resize((w, h), Image.LANCZOS)
    canvas.paste(map_inks(img, _flat(PNG_RGB)), (0, (H - h) // 2))
    return w


def _placeholder_photo(d):
    """Concentric sunrise bands, for when no photo could be fetched."""
    bands = [BLUE, GREEN, YELLOW, ORANGE, RED]
    cx, cy = layout.PHOTO_W // 2, H + 40
    for i, c in enumerate(bands):
        r = 520 - i * 90
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)


def _draw_radar(canvas, radar, cond, cfg, now):
    """Radar mode's picture: the radar, the badges over it (a warning's map
    gives way to the radar, so its badge shows), and a stand-in photo whose
    title and credit caption the radar."""
    from dataclasses import replace
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from .. import radar_poster

    tz = ZoneInfo(cfg.timezone)
    radar_poster.draw(canvas, radar, size=(layout.PHOTO_W, H), home=(cfg.latitude, cfg.longitude), tz=tz, now=now, font=BOLD)
    draw_badges(canvas, replace(cond, warning=None) if cond is not None else None)
    title, credit = radar_poster.caption(radar, tz)
    return SimpleNamespace(title=title, credit=credit)

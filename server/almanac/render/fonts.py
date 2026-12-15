"""Fonts: the DejaVu cuts the poster is drawn in."""

from pathlib import Path

from PIL import ImageFont

_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/local/share/fonts"]
_font_cache = {}


def font(name, size):
    key = (name, size)
    if key not in _font_cache:
        f = None
        for folder in _FONT_DIRS:
            p = Path(folder) / name
            if p.exists():
                f = ImageFont.truetype(str(p), size)
                break
        _font_cache[key] = f or ImageFont.load_default(size)
    return _font_cache[key]


def SANS(s):
    return font("DejaVuSans.ttf", s)


def BOLD(s):
    return font("DejaVuSans-Bold.ttf", s)


def COND(s):
    return font("DejaVuSansCondensed-Bold.ttf", s) if _has("DejaVuSansCondensed-Bold.ttf") else BOLD(s)


def ITALIC(s):
    return font("DejaVuSerif-Italic.ttf", s) if _has("DejaVuSerif-Italic.ttf") else font("DejaVuSerif.ttf", s)


def _has(name):
    return any((Path(d) / name).exists() for d in _FONT_DIRS)


# Narrow type for the side panel: the condensed cut fits ~15% more per line,
# which is the difference between a forecast or title that fits and one that
# gets clipped.
def C(s):
    return font("DejaVuSansCondensed.ttf", s) if _has("DejaVuSansCondensed.ttf") else SANS(s)


def CB(s):
    return COND(s)


def CI(s):
    return font("DejaVuSerifCondensed-Italic.ttf", s) if _has("DejaVuSerifCondensed-Italic.ttf") else ITALIC(s)

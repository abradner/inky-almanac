"""Text helpers shared by every section: fit, wrap, ink offset, short formats."""

import re



def fit_text(d, text, fnt, width):
    if d.textlength(text, font=fnt) <= width:
        return text
    while text and d.textlength(text + "…", font=fnt) > width:
        text = text[:-1]
    return text.rstrip(" ,;:-") + "…"


def wrap(d, text, fnt, width, lines, first_indent=0):
    """Up to `lines` lines of `text`, each within `width` (the first within
    width - first_indent); the last is cut with an ellipsis if it must be."""
    # Split on ordinary spaces only, so a no-break space keeps "92 km/h" whole.
    words, out, cur = [w for w in re.split(r"[ \t\r\n]+", text) if w], [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=fnt) <= width - (0 if out else first_indent):
            cur = trial
        else:
            if cur:
                out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[: lines - 1] + [" ".join(out[lines - 1 :])]
    return [fit_text(d, line, fnt, width - (first_indent if i == 0 else 0)) for i, line in enumerate(out)]


def _ink_top(fnt, text):
    """How far below the draw position a text's ink starts."""
    return fnt.getbbox(text)[1]


def _deg(t):
    return f"{round(t)}°"


def _clock(dt):
    """'5:45am'."""
    return dt.strftime("%I:%M").lstrip("0") + dt.strftime("%p").lower()

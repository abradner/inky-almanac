"""Home inside or outside a warning's area (bom_state_map.home_in_area), and
dismissing a warning map (button D, POST /dismiss)."""

import io
import json
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from almanac import conditions, hazards as hz
from almanac.app import Almanac
from almanac.config import Config
from almanac.domain import MapImage
from almanac.providers import bom_state_map as bsm, bom_warning_maps as bwm
from almanac.providers import commons as photos, openmeteo as weather
from almanac.render import D_BUTTON_X, badges_for, render
from almanac.warning_rules import WarningRules
from test_almanac import _serve, payload, vivid
from test_warnings import page

SYD = ZoneInfo("Australia/Sydney")
CENTRAL = (-33.87, 151.21)  # central Sydney: under the Sydney dot, on the coast
PENRITH = (-33.75, 150.69)  # 50 km inland
YELLOW = (255, 220, 0)


def state_map(dots=bsm.TEMPLATE_DOTS, size=bsm.STATE_MAP_SIZE, strip=True):
    """A stand-in for BOM's state warning map (not BOM's own image): land,
    sea east of x = 570, a warning strip along the coast near Sydney, and the
    template's town dots drawn over it."""
    img = Image.new("RGB", size, bsm.LAND)
    d = ImageDraw.Draw(img)
    d.rectangle([570, 0, size[0], size[1]], fill=bsm.SEA)
    if strip:
        d.rectangle([552, 380, 569, 470], fill=YELLOW)
    for lat, lon in dots:
        x, y = bsm.map_xy(lat, lon)
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=bsm.TOWN_DOT)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_home_under_a_town_dot_in_the_strip_is_inside():
    assert bsm.home_in_area(state_map(), *CENTRAL) is True


def test_home_inland_of_the_strip_is_outside():
    assert bsm.home_in_area(state_map(), *PENRITH) is False
    assert bsm.home_in_area(state_map(strip=False), *CENTRAL) is False  # positive control: no strip, not inside


def test_home_just_past_the_margin_is_outside():
    x, y = bsm.map_xy(-33.80, 151.0)  # put home 2 + MARGIN_PX + 1 px west of the strip
    lon = (552 - bsm.MARGIN_PX - 3 - bsm.LON_B) / bsm.LON_A
    assert bsm.home_in_area(state_map(), -33.80, lon) is False
    lon_in = (552 - bsm.MARGIN_PX - bsm.LON_B) / bsm.LON_A
    assert bsm.home_in_area(state_map(), -33.80, lon_in) is True


def test_another_map_cannot_place_home():
    assert bsm.home_in_area(state_map(size=(700, 700)), *CENTRAL) is None  # not the template's size
    assert bsm.home_in_area(state_map(dots=bsm.TEMPLATE_DOTS[:1]), *CENTRAL) is None  # Broken Hill's dot missing
    assert bsm.home_in_area(b"not a png", *CENTRAL) is None


def _hazard(name="Severe Weather Warning", stamp="07/04:34 EDT"):
    return hz.Hazard("weather", "watch", name, None, "BOM", ident=f"BOM:{stamp} {name}",
                     url="http://reg.bom.gov.au/products/IDN21037.shtml", titled=True)


def test_a_warning_that_leaves_home_out_is_a_notice_not_a_map(tmp_path):
    c = Config(cache_dir=tmp_path, latitude=PENRITH[0], longitude=PENRITH[1])
    hs = [_hazard()]
    assert bwm.load_warning_map(c, hs, 1000, lambda u: page(state_map()), WarningRules.from_config(c)) is None
    assert hs[0].outside and not hs[0].specific
    assert hz.alert_id(hs) == ""  # so no immediate redraw for it either
    b = badges_for(conditions.Conditions(hazards=hs))
    assert [x[0] for x in b] == ["SEVERE WEATHER WARNING · HOME OUTSIDE AREA"] and b[0].small


def test_a_warning_that_covers_home_brings_its_map_with_a_key(tmp_path):
    c = Config(cache_dir=tmp_path, latitude=CENTRAL[0], longitude=CENTRAL[1])
    hs = [_hazard()]
    w = bwm.load_warning_map(c, hs, 1000, lambda u: page(state_map()), WarningRules.from_config(c))
    assert w is not None and w.key == "Severe Weather Warning" and hs[0].specific


def test_a_map_home_cannot_be_placed_on_still_shows(tmp_path):
    c = Config(cache_dir=tmp_path, latitude=PENRITH[0], longitude=PENRITH[1])
    hs = [_hazard()]
    assert bwm.load_warning_map(c, hs, 1000, lambda u: page(state_map(size=(700, 700))), WarningRules.from_config(c)) is not None


# ------------------------------------------------------------------ dismissing


def _cond(key="Severe Weather Warning", stamp="07/04:34 EDT"):
    hs = [_hazard(key, stamp)]
    w = MapImage(png=state_map(), title=key, issued="4:33 am", credit="Map: Bureau of Meteorology", key=key,
                 captioned=True)
    return conditions.Conditions(hazards=hs, alert=hz.alert_id(hs), warning=w)


def _app(tmp_path, state):
    # A fresh Conditions per call, as conditions.load gives the real app.
    return Almanac(
        Config(cache_dir=tmp_path),
        weather_loader=lambda: weather.parse(payload(), datetime(2026, 12, 7, 9, tzinfo=SYD).timestamp()),
        photo_loader=lambda d, s: photos.Photo("1", "P", "c", vivid()),
        conditions_loader=lambda d, t, h: state["make"](),
        bom_loader=lambda: {},
    )


NOW = datetime(2026, 12, 7, 9, 40, tzinfo=SYD)


def test_dismissing_brings_the_photo_back_and_pressing_again_the_map(tmp_path, monkeypatch):
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)
    state = {"make": _cond}
    app = _app(tmp_path, state)
    shown = app.frame_info(NOW)
    assert shown["warning_map"] == "shown"
    assert app.toggle_dismiss(NOW) == "dismissed"
    gone = app.frame_info(NOW)
    assert gone["warning_map"] == "dismissed" and gone["hash"] != shown["hash"]
    assert app.toggle_dismiss(NOW) == "shown"
    assert app.frame_info(NOW)["hash"] == shown["hash"]


def test_a_reissue_stays_dismissed_but_a_different_warning_shows(tmp_path, monkeypatch):
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)
    state = {"make": _cond}
    app = _app(tmp_path, state)
    app.toggle_dismiss(NOW)
    state["make"] = lambda: _cond(stamp="07/10:40 EDT")  # BOM's next issue of the same warning
    assert app.frame_info(NOW)["warning_map"] == "dismissed"
    state["make"] = lambda: _cond(key="Severe Thunderstorm Warning")
    assert app.frame_info(NOW)["warning_map"] == "shown"


def test_a_dismissal_lapses_once_no_warning_is_in_force(tmp_path, monkeypatch):
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)
    state = {"make": _cond}
    app = _app(tmp_path, state)
    app.toggle_dismiss(NOW)
    state["make"] = conditions.Conditions
    app.frame_info(NOW)
    assert app.dismissed_key() == ""
    state["make"] = _cond  # the same warning, issued again another day
    assert app.frame_info(NOW)["warning_map"] == "shown"


def test_dismiss_with_no_warning_does_nothing(tmp_path):
    app = _app(tmp_path, {"make": conditions.Conditions})
    assert app.toggle_dismiss(NOW) == "" and app.dismissed_key() == ""


def test_post_dismiss_toggles(tmp_path):
    srv, base = _serve(_app(tmp_path, {"make": _cond}))
    try:
        def post():
            req = urllib.request.Request(base + "/dismiss", data=b"", method="POST")
            return json.load(urllib.request.urlopen(req))
        assert post() == {"warning_map": "dismissed"}
        assert post() == {"warning_map": "shown"}
    finally:
        srv.shutdown()


def test_map_mode_points_dismiss_at_button_d(tmp_path):
    layout = {}
    render(now=NOW, poster_day=NOW.date(), is_tomorrow=False, forecast=None,
           photo=photos.Photo("1", "P", "c", vivid()), cfg=Config(cache_dir=tmp_path), cond=_cond(), layout=layout)
    x0, y0, x1, y1 = layout["boxes"]["dismiss"]
    assert x0 < D_BUTTON_X < x1 and x1 - D_BUTTON_X <= 10 and y1 >= 474  # the chevron, last, sits over D
    photo_layout = {}
    render(now=NOW, poster_day=NOW.date(), is_tomorrow=False, forecast=None,
           photo=photos.Photo("1", "P", "c", vivid()), cfg=Config(cache_dir=tmp_path),
           cond=conditions.Conditions(), layout=photo_layout)
    assert "dismiss" not in photo_layout["boxes"]  # nothing to dismiss, no marker


def test_map_mode_keeps_the_rain_chart_on_the_busiest_warning_day(tmp_path):
    from panel_fixtures import render_preset
    from almanac.render import CHART_MIN_MAP

    for name in ("worstMap", "worstPhoto"):
        _, layout = render_preset(name, Config(cache_dir=tmp_path), True)
        assert layout["chart_h"] >= CHART_MIN_MAP, f"{name}: chart squeezed to {layout['chart_h']} px"


def test_map_mode_list_uses_short_place_names():
    from almanac.render import list_text

    h = hz.Hazard("fire", "emergency", "Lane Cove National Park", 6, "RFS", ident="RFS:1")
    assert list_text(h) == "Fire emergency: Lane Cove NP (6 km)"


def test_bom_maps_lose_the_redundant_issue_line_but_an_illustrative_one_keeps_its_credit(tmp_path):
    from dataclasses import replace

    def caption(cond):
        layout = {}
        render(now=NOW, poster_day=NOW.date(), is_tomorrow=False, forecast=None,
               photo=photos.Photo("1", "P", "c", vivid()), cfg=Config(cache_dir=tmp_path), cond=cond, layout=layout)
        return [t for s, t, _ in layout["texts"] if s == "caption"]

    c = _cond()
    c.warning = replace(c.warning, area="parts of Metropolitan and Illawarra Forecast Districts.")
    lines = caption(c)
    assert not any("Issued" in t or "Map: Bureau" in t for t in lines)
    assert "parts of Metropolitan and Illawarra" in lines
    c2 = _cond()
    c2.warning = replace(c2.warning, credit="Illustrative map", captioned=False)
    assert any("Illustrative map" in t for t in caption(c2))


def _keys(layout):
    return sorted(k for k in layout["boxes"] if k.startswith("key."))


def test_button_keys_follow_the_picture(tmp_path):
    from almanac.render import BUTTON_X

    def poster(cond, **kw):
        layout = {}
        render(now=NOW, poster_day=NOW.date(), is_tomorrow=False, forecast=None,
               photo=photos.Photo("1", "P", "c", vivid()), cfg=kw.pop("cfg", Config(cache_dir=tmp_path)), cond=cond,
               layout=layout, **kw)
        return layout

    photo = poster(conditions.Conditions())
    assert _keys(photo) == ["key.A", "key.B", "key.C"]
    for b in ("A", "B", "C"):
        x0, _, x1, y1 = photo["boxes"]["key." + b]
        assert x0 < BUTTON_X[b] < x1 and y1 >= 474  # the chevron sits over its button, at the bottom edge
    mapped = poster(_cond())
    assert _keys(mapped) == ["key.C"] and "dismiss" in mapped["boxes"]  # D's label is the panel's Dismiss row
    radar = poster(conditions.Conditions(), radar=None)  # radar mode, waiting for a first frame
    assert _keys(radar) == ["key.C"] and "dismiss" not in radar["boxes"]
    no_radar = poster(conditions.Conditions(), cfg=Config(cache_dir=tmp_path, radar_provider=""))
    assert _keys(no_radar) == ["key.A", "key.B"]  # no radar configured: C does nothing, so no label


# ------------------------------------------------------------------ review fixes (PR #22)


def test_every_warning_is_classified_before_the_key(tmp_path):
    # The detailed storm map (not the template) is shown; the state-wide
    # warning behind it leaves home out, so it must not be in the key.
    c = Config(cache_dir=tmp_path, latitude=PENRITH[0], longitude=PENRITH[1])
    storm = hz.Hazard("storm", "watch", "Detailed Severe Thunderstorm Warning", None, "BOM", ident="BOM:s",
                      url="http://reg.bom.gov.au/products/IDN21035.shtml", titled=True)
    hs = [storm, _hazard()]
    pages = {"IDN21035": page(state_map(size=(700, 700))), "IDN21037": page(state_map())}
    w = bwm.load_warning_map(c, hs, 1000, lambda u: pages[u.rsplit("/", 1)[1][:8]], WarningRules.from_config(c))
    assert w.title == "Detailed Severe Thunderstorm Warning"
    assert w.key == "Detailed Severe Thunderstorm Warning" and hs[1].outside


def test_a_bom_outage_keeps_the_dismissal(tmp_path, monkeypatch):
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)
    state = {"make": _cond}
    app = _app(tmp_path, state)
    app.toggle_dismiss(NOW)
    state["make"] = lambda: conditions.Conditions(unavailable=["BOM"])
    app.frame_info(NOW)
    assert app.dismissed_key() == "Severe Weather Warning"
    state["make"] = _cond
    assert app.frame_info(NOW)["warning_map"] == "dismissed"


def test_a_changed_set_of_warnings_ends_the_dismissal(tmp_path, monkeypatch):
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)

    def both():
        c = _cond(key="Severe Weather Warning")
        c.hazards.append(_hazard("Severe Thunderstorm Warning"))
        c.alert = hz.alert_id(c.hazards)
        c.warning = replace(c.warning, key="Severe Thunderstorm Warning|Severe Weather Warning")
        return c

    state = {"make": _cond}
    app = _app(tmp_path, state)
    app.toggle_dismiss(NOW)
    state["make"] = both
    assert app.frame_info(NOW)["warning_map"] == "shown"
    state["make"] = _cond  # the storm warning ends; the wind warning is still there
    assert app.frame_info(NOW)["warning_map"] == "shown"  # not silently dismissed again


def test_a_dismissal_that_cannot_be_saved_is_an_error(tmp_path):
    app = _app(tmp_path, {"make": _cond})
    app._dismiss_path().with_suffix(".tmp").mkdir()  # the write fails: a directory is in the way
    srv, base = _serve(app)
    try:
        req = urllib.request.Request(base + "/dismiss", data=b"", method="POST")
        try:
            urllib.request.urlopen(req)
            assert False, "expected a 500"
        except urllib.error.HTTPError as e:
            assert e.code == 500
    finally:
        srv.shutdown()


def test_the_poster_cache_tells_a_dismissed_map_from_a_shown_one(tmp_path, monkeypatch):
    # A render that read the conditions before a D press is cached under
    # the old state, so it can't be served after the press.
    monkeypatch.setattr(Almanac, "_live", lambda self, now: True)
    app = _app(tmp_path, {"make": _cond})
    shown = app.poster(NOW)["hash"]
    app._set_dismissed("Severe Weather Warning")  # no cache clear: as if mid-render
    assert app.poster(NOW)["hash"] != shown

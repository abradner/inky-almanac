"""Specific vs broad hazards, the alert id, BOM warning maps, and the poster
reacting to a warning mid-hour."""

import base64
from dataclasses import replace
import io
import json
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from almanac import conditions, hazards as hz
from almanac.domain import MapImage
from almanac.providers import bom_warning_maps, bom_warnings, hazardwatch, rfs_incidents
from almanac.warning_rules import WarningRules
from almanac.providers import commons as photos, openmeteo as weather
from almanac.app import Almanac
from almanac.config import Config
from almanac.palette import BLUE, RED, WHITE
from almanac.render import badges_for, draw_warning_map, render
from test_almanac import _serve, payload, vivid

SYD = ZoneInfo("Australia/Sydney")

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>NSW</title>
<item><title>13/17:13 EDT Detailed Severe Thunderstorm Warning for Blue Mountains/Hawkesbury and Sydney</title>
<link>http://reg.bom.gov.au/products/IDN21035.shtml</link></item>
<item><title>13/17:10 EDT Severe Thunderstorm Warning for Sydney Metropolitan</title>
<link>http://reg.bom.gov.au/products/IDN21033.shtml</link></item>
<item><title>13/08:00 EDT Flood Watch for the Hawkesbury-Nepean</title>
<link>http://reg.bom.gov.au/products/IDN36700.shtml</link></item>
</channel></rss>"""


def map_png(colour=(255, 220, 0)):
    img = Image.new("RGB", (70, 75), (240, 235, 220))
    img.paste(Image.new("RGB", (30, 75), (205, 230, 250)), (40, 0))  # "sea"
    img.paste(Image.new("RGB", (10, 10), colour), (10, 10))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def page(png, issued="5:13 pm Friday, 13 November 2026"):
    b64 = base64.b64encode(png).decode()
    return f'<p>Issued at {issued}.<br>\n</p>\n<img alt="" src="data:image/png;base64,{b64}">'


def cfg(tmp_path):
    return Config(cache_dir=tmp_path)


def test_bom_warnings_are_classified_specific_or_broad():
    c = Config()
    got = {h.where: h for h in bom_warnings.bom_hazards(RSS, WarningRules.from_config(c))}
    assert got["Detailed Severe Thunderstorm Warning"].specific
    assert got["Severe Thunderstorm Warning"].specific
    assert not got["Flood Watch"].specific
    assert got["Detailed Severe Thunderstorm Warning"].url.endswith("IDN21035.shtml")


def test_alert_id_tracks_specific_hazards_only():
    c = Config()
    hs = bom_warnings.bom_hazards(RSS, WarningRules.from_config(c))
    a = hz.alert_id(hs)
    assert a and a == hz.alert_id(list(reversed(hs)))  # order doesn't matter
    reissued = RSS.replace("13/17:13 EDT Detailed", "13/17:43 EDT Detailed")
    assert hz.alert_id(bom_warnings.bom_hazards(reissued, WarningRules.from_config(c))) != a
    broad_only = [h for h in hs if not h.specific]
    assert hz.alert_id(broad_only) == ""


def test_page_map_extracts_the_embedded_png_and_issue_time():
    png = map_png()
    data, issued = bom_warning_maps.page_map(page(png))
    assert data == png and issued == "5:13 pm"
    assert bom_warning_maps.page_map("<p>Issued at 5:13 pm Friday.</p>")[0] is None
    bogus = '<img src="data:image/png;base64,' + base64.b64encode(b"not a png").decode() + '">'
    assert bom_warning_maps.page_map(bogus)[0] is None


def test_detailed_storm_warning_map_is_preferred_and_cached(tmp_path):
    c = cfg(tmp_path)
    fetched = []

    def get_text(url):
        fetched.append(url)
        return page(map_png((255, 0, 0)) if "IDN21035" in url else map_png())

    hs = list(reversed(bom_warnings.bom_hazards(RSS, WarningRules.from_config(c))))  # detailed one last
    w = bom_warning_maps.load_warning_map(c, hs, 1000, get_text, WarningRules.from_config(c))
    assert w.title == "Detailed Severe Thunderstorm Warning" and w.issued == "5:13 pm"
    # Every specific warning's map is read (to place home on it), the
    # detailed storm's first; the detailed one is the map shown.
    assert fetched == ["http://reg.bom.gov.au/products/IDN21035.shtml", "http://reg.bom.gov.au/products/IDN21033.shtml"]

    def offline(url):
        raise OSError("cache only")

    again = bom_warning_maps.load_warning_map(c, hs, 1050, offline, WarningRules.from_config(c))
    assert again.png == w.png


def test_warning_map_replaces_the_photo_and_the_caption(tmp_path):
    w = MapImage(png=map_png(), title="Detailed Severe Thunderstorm Warning", issued="5:13 pm", credit="Map: Bureau of Meteorology")
    hs = [hz.Hazard("storm", "watch", w.title, None, "BOM", ident="a", url="x", titled=True)]
    cond = conditions.Conditions(hazards=hs, alert="a", warning=w)
    now = datetime(2026, 11, 13, 17, 20, tzinfo=SYD)
    img = render(now=now, poster_day=now.date(), is_tomorrow=False, forecast=None,
                 photo=photos.Photo("1", "P", "c", Image.new("RGB", (900, 600), (40, 130, 50))), cfg=cfg(tmp_path), cond=cond)
    left = {i for _, i in img.crop((0, 0, 500, 480)).getcolors()}
    assert BLUE in left  # the map's sea; the (all-green) photo has no blue
    # its own BOM badge isn't repeated over the map (the caption says it)
    assert all(b[0] != "DETAILED SEVERE THUNDERSTORM WARNING" for b in badges_for(cond))


def test_broad_notices_get_small_badges_after_specific_ones():
    hs = [hz.Hazard("flood", "advice", "Flood Watch", None, "BOM", specific=False, ident="f", titled=True),
          hz.Hazard("storm", "watch", "Severe Thunderstorm Warning", None, "BOM", ident="s", titled=True)]
    b = badges_for(conditions.Conditions(hazards=hs, fire_ban=True))
    texts = [x[0] for x in b]
    assert texts.index("SEVERE THUNDERSTORM WARNING") < texts.index("FLOOD WATCH")
    assert not b[texts.index("SEVERE THUNDERSTORM WARNING")].small
    assert b[texts.index("FLOOD WATCH")].small and b[texts.index("TOTAL FIRE BAN")].small


def _app(tmp_path, state):
    return Almanac(
        cfg(tmp_path),
        weather_loader=lambda: weather.parse(payload(), datetime(2026, 11, 13, 17, tzinfo=SYD).timestamp()),
        photo_loader=lambda d, s: photos.Photo("1", "P", "c", vivid()),
        conditions_loader=lambda d, t, h: state["cond"],
        bom_loader=lambda: {},
    )


def test_a_warning_mid_hour_makes_a_new_poster_and_alert(tmp_path):
    state = {"cond": conditions.Conditions()}
    app = _app(tmp_path, state)
    t = datetime(2026, 11, 13, 17, 5, tzinfo=SYD)
    quiet = app.frame_info(t)
    assert quiet["alert"] == "" and quiet["alert_poll_minutes"] >= 1
    hs = [hz.Hazard("storm", "watch", "Severe Thunderstorm Warning", None, "BOM", ident="BOM:x", titled=True)]
    state["cond"] = conditions.Conditions(hazards=hs, alert=hz.alert_id(hs))
    stormy = app.frame_info(t.replace(minute=20))  # same hour slot
    assert stormy["alert"] == hz.alert_id(hs) and stormy["hash"] != quiet["hash"]


def test_alert_endpoint_is_cheap_and_matches(tmp_path):
    hs = [hz.Hazard("storm", "watch", "Severe Thunderstorm Warning", None, "BOM", ident="BOM:x", titled=True)]
    state = {"cond": conditions.Conditions(hazards=hs, alert=hz.alert_id(hs))}
    srv, base = _serve(_app(tmp_path, state))
    try:
        assert json.load(urllib.request.urlopen(base + "/alert.json")) == {"id": hz.alert_id(hs)}
    finally:
        srv.shutdown()


@pytest.mark.parametrize("rgb, ink", [
    ((255, 242, 211), WHITE),  # land
    ((255, 255, 255), WHITE),
    ((219, 237, 255), BLUE),   # sea
    ((255, 220, 0), 5),        # warning area -> yellow
    ((250, 170, 30), 6),       # immediate threat -> orange
    ((230, 50, 50), RED), ((210, 10, 10), RED), ((180, 0, 0), RED),
    ((0, 0, 255), 0), ((7, 7, 254), 0),  # town labels -> black
    ((51, 51, 51), 0), ((0, 0, 0), 0),   # region names, text
    ((128, 128, 128), 2), ((127, 121, 105), 2), ((110, 119, 128), 2),  # boundaries -> green
])
def test_bom_map_colours_get_deliberate_inks(rgb, ink):
    from almanac.dither import map_ink

    assert map_ink(*rgb) == ink


# ---- review fixes -------------------------------------------------------------


def test_a_corrupt_map_is_never_cached_and_never_breaks_the_poster(tmp_path):
    truncated = map_png()[:60]
    assert bom_warning_maps.page_map(page(truncated))[0] is None
    huge = Image.new("RGB", (3000, 2000), (255, 255, 255))
    buf = io.BytesIO(); huge.save(buf, "PNG")
    assert bom_warning_maps.page_map(page(buf.getvalue()))[0] is None  # over the pixel cap
    # and if a bad map reaches render anyway, the photo is shown instead
    w = MapImage(png=b"\x89PNG not really", title="Severe Thunderstorm Warning", issued="", credit="Map: Bureau of Meteorology")
    cond = conditions.Conditions(hazards=[], warning=w)
    now = datetime(2026, 11, 13, 17, 20, tzinfo=SYD)
    img = render(now=now, poster_day=now.date(), is_tomorrow=False, forecast=None,
                 photo=photos.Photo("1", "P", "c", vivid()), cfg=cfg(tmp_path), cond=cond)
    assert img.size == (800, 480) and cond.warning is None


def test_the_largest_embedded_image_is_the_map():
    tiny = Image.new("RGB", (4, 4), (0, 0, 255)); b = io.BytesIO(); tiny.save(b, "PNG")
    html = (f"<img src='data:image/png;base64,{base64.b64encode(b.getvalue()).decode()}'>"
            + page(map_png()))
    assert bom_warning_maps.page_map(html)[0] == map_png()


def test_map_cache_is_per_issue_so_an_old_track_never_shows(tmp_path):
    c = cfg(tmp_path)
    first = [hz.Hazard("storm", "watch", "Detailed Severe Thunderstorm Warning", None, "BOM", ident="BOM:17:13", url="http://x/IDN21035.shtml", titled=True)]
    bom_warning_maps.load_warning_map(c, first, 1000, lambda u: page(map_png((255, 0, 0))), WarningRules.from_config(c))
    reissue = [hz.Hazard("storm", "watch", "Detailed Severe Thunderstorm Warning", None, "BOM", ident="BOM:17:43", url="http://x/IDN21035.shtml", titled=True)]

    def down(url):
        raise OSError("page fetch failed")

    assert bom_warning_maps.load_warning_map(c, reissue, 1100, down, WarningRules.from_config(c)) is None  # not the 17:13 map


def test_specific_hazards_beat_broad_badges_over_a_map():
    hs = [hz.Hazard("fire", "watch", "Lane Cove", 6, "RFS", ident="f"),
          hz.Hazard("storm", "watch", "Detailed Severe Thunderstorm Warning", None, "BOM", ident="s", url="u", titled=True)]
    cond = conditions.Conditions(hazards=hs, fire_ban=True,
                                 warning=MapImage(png=b"", title="Detailed Severe Thunderstorm Warning", issued="", credit="Map: Bureau of Meteorology"))
    texts = [b[0] for b in badges_for(cond)]
    assert texts[0] == "FIRE · WATCH AND ACT · Lane Cove 6 km"


def test_two_flood_warnings_for_different_rivers_both_survive():
    a = hz.Hazard("flood", "watch", "Flood Warning", None, "BOM", ident="BOM:13/10:00 Flood Warning for the Hawkesbury River", titled=True)
    b = hz.Hazard("flood", "watch", "Flood Warning", None, "BOM", ident="BOM:13/10:05 Flood Warning for the Nepean River", titled=True)
    assert len(hz.sort_and_dedupe([a, b])) == 2


# ---- layout: condensed side panel, next-hour line, map mode ---------------------


def test_hour_labels():
    from almanac.render import _hour_label

    assert _hour_label(17) == "5–6pm"
    assert _hour_label(11) == "11am–12pm"
    assert _hour_label(23) == "11pm–12am"
    assert _hour_label(0) == "12–1am"


def test_weather_parse_reads_the_new_hourly_fields_and_tolerates_old_caches():
    from test_almanac import payload as p

    old = p()
    fc = weather.parse(old, 0)
    h = fc.days[list(fc.days)[0]].hours[0]
    assert h.rain_mm == 0.0 and h.gust == 0.0  # older cached payloads lack them
    new = p()
    n = len(new["hourly"]["time"])
    new["hourly"].update(precipitation=[1.5] * n, wind_speed_10m=[20] * n, wind_gusts_10m=[45] * n, uv_index=[7] * n)
    h = weather.parse(new, 0).days[list(fc.days)[0]].hours[3]
    assert (h.rain_mm, h.wind, h.gust, h.uv) == (1.5, 20, 45, 7)


def test_map_mode_widens_the_text_panel_and_lists_warnings(tmp_path):
    import almanac.render as R

    w = MapImage(png=map_png(), title="Severe Thunderstorm Warning", area="Sydney Metropolitan", issued="5:38 pm", credit="Map: Bureau of Meteorology")
    hs = [hz.Hazard("storm", "watch", w.title, None, "BOM", ident="a", url="x", detail="Sydney Metropolitan", titled=True),
          hz.Hazard("fire", "watch", "Lane Cove", 6, "RFS", ident="f")]
    cond = conditions.Conditions(hazards=hs, alert="a", warning=w, fire_ban=True)
    now = datetime(2026, 11, 13, 17, 41, tzinfo=SYD)
    render(now=now, poster_day=now.date(), is_tomorrow=False, forecast=None,
           photo=photos.Photo("1", "P", "c", vivid()), cfg=cfg(tmp_path), cond=cond)
    assert R.SIDE_X < 500 + 16  # the map is narrower than a photo, the text panel wider
    lines = [t for t, _ in R.warning_lines(cond, w)]
    assert lines == ["• Fire watch and act: Lane Cove (6 km)", "Also: Fire ban"]
    render(now=now, poster_day=now.date(), is_tomorrow=False, forecast=None,
           photo=photos.Photo("1", "P", "c", vivid()), cfg=cfg(tmp_path), cond=conditions.Conditions())
    assert R.SIDE_X == 500 + 16  # a photo poster resets the layout


def test_bom_area_is_carried_separately():
    c = Config()
    got = {h.where: h.detail for h in bom_warnings.bom_hazards(RSS, WarningRules.from_config(c))}
    assert got["Detailed Severe Thunderstorm Warning"] == "Blue Mountains/Hawkesbury and Sydney"
    assert got["Severe Thunderstorm Warning"] == "Sydney Metropolitan"
    people = RSS.replace("Warning for Sydney Metropolitan", "Warning for people in Sydney Metropolitan")
    got = {h.where: h.detail for h in bom_warnings.bom_hazards(people, WarningRules.from_config(c))}
    assert got["Severe Thunderstorm Warning"] == "Sydney Metropolitan"


@pytest.mark.parametrize("raw, tidy", [
    ("Annapurna South, Himchuli, Machapuchare Himal-3794", "Annapurna South, Himchuli, Machapuchare Himal"),
    ("Munnar-Pothupara Waterfalls-WUS07067", "Munnar-Pothupara Waterfalls"),
    ("Dülmen, Umland -- 2014 -- 7056", "Dülmen, Umland"),
    ("Lake Louise", "Lake Louise"),
])
def test_commons_titles_lose_their_catalogue_junk(raw, tidy):
    assert photos.tidy_title(raw) == tidy


# ---- advice is a notice, cancellations show nothing ----------------------------


def test_advice_level_rfs_and_ses_are_broad_notices():
    from test_hazards_bom import RFS, ses_alert, hazardwatch_html, square, HOME

    rfs = {"features": [dict(RFS["features"][0], properties={"title": "X, Lane Cove", "category": "Advice"})]}
    assert not rfs_incidents.rfs_hazards(rfs, *HOME, radius_km=30)[0].specific
    watch = {"features": [dict(RFS["features"][0], properties={"title": "X, Lane Cove", "category": "Watch and Act"})]}
    assert rfs_incidents.rfs_hazards(watch, *HOME, radius_km=30)[0].specific
    html = hazardwatch_html([ses_alert("s1", "Advice", "Sydney"), ses_alert("s2", "Watch and Act", "Tempe")],
                            [{"geometry": square(151.21, -33.87), "properties": {"alertIdentifier": i}} for i in ("s1", "s2")])
    got = {h.where: h.specific for h in hazardwatch.ses_hazards(hazardwatch.hazardwatch_data(html), *HOME, 30)}
    assert got == {"Sydney": False, "Tempe": True}
    advice_only = hazardwatch.ses_hazards(hazardwatch.hazardwatch_data(html.replace("Watch and Act", "Advice")), *HOME, 30)
    assert hz.alert_id(advice_only) == ""  # advice alone never triggers a fast refresh


def test_a_cancellation_page_yields_no_map():
    png = map_png()
    html = "<h1>Cancellation of Severe Thunderstorm Warning</h1>" + page(png)
    assert bom_warning_maps.page_map(html) == (None, None)
    assert bom_warning_maps.page_map(page(png))[0] == png


def test_the_detailed_storm_warning_titled_for_the_sydney_area_counts():
    # 15 Dec 2026, live: the detailed warning was dropped by the area filter,
    # so the poster showed the broad warning's map instead of the storm track.
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>NSW</title>
<item><title>15/15:14 EDT Severe Thunderstorm Warning for parts of Metropolitan Forecast District.</title>
<link>http://reg.bom.gov.au/products/IDN21033.shtml</link></item>
<item><title>15/15:15 EDT Detailed Severe Thunderstorm Warning for parts of Sydney area.</title>
<link>http://reg.bom.gov.au/products/IDN21035.shtml</link></item>
</channel></rss>"""
    c = Config()
    names = [h.where for h in bom_warnings.bom_hazards(rss, WarningRules.from_config(c))]
    assert "Detailed Severe Thunderstorm Warning" in names and "Severe Thunderstorm Warning" in names


def test_the_detailed_storm_product_counts_whatever_areas_it_names():
    # 15 Dec 2026, 15:56: BOM reissued the detailed warning for "parts of
    # Sydney and Wollondilly/Wingecarribee areas", which no area matched.
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>NSW</title>
<item><title>15/15:56 EDT Detailed Severe Thunderstorm Warning for parts of Sydney and Wollondilly/Wingecarribee areas.</title>
<link>http://reg.bom.gov.au/products/IDN21035.shtml</link></item>
<item><title>15/15:53 EDT Severe Thunderstorm Warning for parts of Central West Slopes and Plains Forecast District.</title>
<link>http://reg.bom.gov.au/products/IDN21033.shtml</link></item>
</channel></rss>"""
    c = Config()
    names = [h.where for h in bom_warnings.bom_hazards(rss, WarningRules.from_config(c))]
    assert names == ["Detailed Severe Thunderstorm Warning"]  # the far-away broad one still doesn't count
    # Control: by its title alone (no products), the detailed warning is dropped.
    assert bom_warnings.bom_hazards(rss, WarningRules.from_config(replace(c, bom_warning_products=()))) == []

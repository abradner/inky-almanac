"""Warning rules from config: categories, include/exclude by category as
well as by area, and the BOM/SES rules that used to be hard-coded."""

from dataclasses import replace

from almanac import hazards as hz
from almanac.warning_rules import WarningRules
from almanac.config import Config, parse_pairs
from almanac.providers import bom_warning_maps, bom_warnings, hazardwatch
from test_hazards_bom import HOME, hazardwatch_html, ses_alert, square

# Live BOM NSW titles, 7 and 15 Dec 2026.
LIVE = {
    "Marine Wind Warning Summary for New South Wales": "marine wind",
    "Hazardous Surf Warning for New South Wales": "surf",
    "Warning to Sheep Graziers for South Coast and Snowy Mountains forecast districts": "sheep graziers",
    "Heatwave Warning (NSW)": "heat",
    "Fire Weather Warning for Southern Slopes fire weather district": "fire",
    "Severe Weather Warning for parts of Northern Rivers, Metropolitan and Illawarra": "severe weather",
    "Detailed Severe Thunderstorm Warning for parts of Sydney area.": "thunderstorm",
    "Minor Flood Warning for the Paroo River (NSW)": "flood",
    "Gale Warning for Sydney Closed Waters": "closed water",
}


def rss(*titles, link="http://reg.bom.gov.au/products/IDN99999.shtml"):
    items = "".join(f"<item><title>15/15:00 EDT {t}</title><link>{link}</link></item>" for t in titles)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>NSW</title>{items}</channel></rss>'


def names(xml, cfg):
    return [h.where for h in bom_warnings.bom_hazards(xml, WarningRules.from_config(cfg))]


def test_live_titles_get_their_categories():
    rules = WarningRules.from_config(Config())
    assert {t: rules.category_of(t) for t in LIVE} == LIVE


def test_an_excluded_category_is_dropped_even_when_it_names_home():
    c = Config()
    title = "Coastal Waters Wind Warning for Sydney Metropolitan"
    assert names(rss(title), c) == []
    assert names(rss(title), replace(c, warning_exclude=())) == ["Coastal Waters Wind Warning"]  # control: area matches


def test_an_included_category_counts_wherever_it_is():
    c = Config()
    assert names(rss("Heatwave Warning (NSW)"), c) == []  # names no configured area
    assert names(rss("Heatwave Warning (NSW)"), replace(c, warning_include=("heat",))) == ["Heatwave Warning (NSW)"]


def test_exclude_wins_over_include_and_over_a_product():
    c = replace(Config(), warning_include=("surf",), bom_warning_products=("IDN99999",))
    assert names(rss("Hazardous Surf Warning for New South Wales"), c) == []


def test_specific_and_advice_words_come_from_config():
    c = Config()
    [h] = bom_warnings.bom_hazards(rss("Severe Weather Warning for Sydney Metropolitan"), WarningRules.from_config(c))
    assert h.specific and h.level == "watch" and h.category == "severe weather" and h.kind == "weather"
    [h] = bom_warnings.bom_hazards(rss("Severe Weather Warning for Sydney Metropolitan"),
                                   WarningRules.from_config(replace(c, bom_specific=("flood warning",), bom_advice_words=("severe",))))
    assert not h.specific and h.level == "advice"


def test_drop_prefixes_come_from_config():
    c = Config()
    assert names(rss("Final Flood Warning for the Hawkesbury River"), c) == []
    assert names(rss("Final Flood Warning for the Hawkesbury River"), replace(c, bom_drop_prefixes=())) == [
        "Final Flood Warning"]


def test_categories_can_be_redefined():
    c = replace(Config(), warning_categories=parse_pairs("wind=strong wind"), warning_exclude=("strong wind",))
    assert names(rss("Severe Weather Warning for damaging winds for Sydney Metropolitan"), c) == []


def test_the_map_shown_first_comes_from_config(tmp_path):
    from test_warnings import map_png, page

    c = Config(cache_dir=tmp_path)
    hs = [hz.Hazard("storm", "watch", "A", None, "BOM", ident="a", url="http://x/IDN21033.shtml", titled=True),
          hz.Hazard("storm", "watch", "B", None, "BOM", ident="b", url="http://x/IDN21035.shtml", titled=True)]
    assert bom_warning_maps.load_warning_map(c, list(hs), 1000, lambda u: page(map_png()), WarningRules.from_config(c)).title == "B"
    c2 = replace(c, bom_map_first=("IDN21033",), cache_dir=tmp_path / "2")
    c2.cache_dir.mkdir()
    assert bom_warning_maps.load_warning_map(c2, list(hs), 1000, lambda u: page(map_png()), WarningRules.from_config(c2)).title == "A"


def _ses(event, geometry, **kw):
    alert = ses_alert("s1", "Watch and Act", "Somewhere")
    alert["info"]["event"] = event
    html = hazardwatch_html([alert], [{"geometry": geometry, "properties": {"alertIdentifier": "s1"}}])
    return hazardwatch.ses_hazards(hazardwatch.hazardwatch_data(html), *HOME, radius_km=30, rules=replace(WarningRules.from_config(Config()), **kw))


def test_ses_include_reaches_past_the_radius_and_exclude_drops_close_ones():
    far, near = square(144.35, -29.03), square(151.21, -33.87)
    assert _ses("Tsunami", far) == []
    assert [h.category for h in _ses("Tsunami", far, include=("tsunami",))] == ["tsunami"]
    assert _ses("Flood", near, exclude=("flood",)) == []
    assert [h.kind for h in _ses("Flood", near)] == ["flood"]  # control

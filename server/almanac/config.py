"""Runtime settings, all overridable from the environment."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name, default):
    return os.environ.get(name, default)


def _list(name, default):
    return tuple(a.strip() for a in _env(name, default).split(",") if a.strip())


def _pairs(name, default):
    """"word=value,word=value" as ((word, value), ...), order kept."""
    return parse_pairs(_env(name, default))


def parse_pairs(text):
    out = []
    for item in (a.strip() for a in text.split(",") if a.strip()):
        word, _, value = item.partition("=")
        if word.strip() and value.strip():
            out.append((word.strip().lower(), value.strip().lower()))
    return tuple(out)


# Warning categories, in the spirit of BOM's own list (Closed Water, Fire,
# Flood, Heat, Severe Weather, Strong Wind, Thunderstorm, Tsunami, ...):
# "word=category", first match in a warning's title (BOM) or event (SES)
# wins, so the specific words come before the general ones ("marine"
# before "wind", "storm tide" before "storm").
WARNING_CATEGORIES = (
    "closed waters=closed water,coastal waters=coastal waters,marine=marine wind,ocean=marine wind,"
    "gale=marine wind,surf=surf,sheep graziers=sheep graziers,bushwalk=bushwalking,tsunami=tsunami,"
    "storm tide=storm tide,thunderstorm=thunderstorm,severe weather=severe weather,flood=flood,fire=fire,"
    "heatwave=heat,heat=heat,wind=strong wind,storm=thunderstorm,rain=rain,hail=hail,fog=fog,frost=frost,"
    "snow=snow,smoke=haze,haze=haze,mildew=downy mildew,earthquake=earthquake"
)
DEFAULT_CATEGORIES = parse_pairs(WARNING_CATEGORIES)


@dataclass(frozen=True)
class Config:
    place: str = field(default_factory=lambda: _env("ALMANAC_PLACE", "Sydney"))
    latitude: float = field(default_factory=lambda: float(_env("ALMANAC_LAT", "-33.87")))
    longitude: float = field(default_factory=lambda: float(_env("ALMANAC_LON", "151.21")))
    timezone: str = field(default_factory=lambda: _env("ALMANAC_TZ", "Australia/Sydney"))
    # Refreshes happen at HH:01 for every hour in [first_hour, last_hour].
    first_hour: int = field(default_factory=lambda: int(_env("ALMANAC_FIRST_HOUR", "6")))
    last_hour: int = field(default_factory=lambda: int(_env("ALMANAC_LAST_HOUR", "22")))
    # From this hour on, the weather panel shows tomorrow.
    tomorrow_from_hour: int = field(default_factory=lambda: int(_env("ALMANAC_TOMORROW_FROM", "18")))
    # Before this hour the header leads with the overnight low; from it until
    # tomorrow_from_hour, with today's high.
    high_leads_from: int = field(default_factory=lambda: int(_env("ALMANAC_HIGH_LEADS_FROM", "9")))
    cache_dir: Path = field(default_factory=lambda: Path(_env("ALMANAC_CACHE", "/var/cache/almanac")))
    port: int = field(default_factory=lambda: int(_env("ALMANAC_PORT", "8077")))
    # NSW RFS fire district for the fire danger badge (empty = off).
    fire_district: str = field(default_factory=lambda: _env("ALMANAC_FIRE_DISTRICT", "Greater Sydney Region"))
    # BOM town forecast (IDN11060 area name) used for the daily numbers.
    bom_town: str = field(default_factory=lambda: _env("ALMANAC_BOM_TOWN", "Sydney"))
    # Hazards: RFS/SES warnings within this many km of home get a badge.
    hazard_radius_km: float = field(default_factory=lambda: float(_env("ALMANAC_HAZARD_RADIUS_KM", "30")))
    # BOM warning titles must name one of these areas (comma separated)...
    # "Sydney area" is how BOM titles its detailed severe thunderstorm
    # warning (IDN21035, "... for parts of Sydney area"); without it the
    # most specific warning, and its storm-track map, was dropped (15 Dec
    # 2026) while the broad one showed. Not bare "Sydney": that also takes
    # marine warnings for "Sydney Closed Waters".
    bom_warning_areas: tuple = field(
        default_factory=lambda: tuple(
            a.strip() for a in _env("ALMANAC_BOM_AREAS", "Sydney Metropolitan,Metropolitan,Greater Sydney,Sydney area,Hawkesbury,Nepean,Parramatta River").split(",") if a.strip()
        )
    )
    # BOM products that always count, whatever their title names: the
    # detailed severe thunderstorm warning for Sydney (IDN21035) is titled
    # by whichever areas the storms are over ("parts of Sydney area",
    # "parts of Sydney and Wollondilly/Wingecarribee areas", both 15 Dec
    # 2026), which no fixed area list keeps up with.
    bom_warning_products: tuple = field(
        default_factory=lambda: tuple(
            p.strip() for p in _env("ALMANAC_BOM_PRODUCTS", "IDN21035").split(",") if p.strip()
        )
    )
    # ...and none of these title words. Empty by default: what this used to
    # hold (surf, marine, coastal waters, ocean, sheep graziers) is now the
    # category exclude list below; this stays for a one-off title.
    bom_warning_ignore: tuple = field(default_factory=lambda: _list("ALMANAC_BOM_IGNORE", ""))
    # Warning categories (WARNING_CATEGORIES above: "word=category", first
    # match wins), and which categories count whatever area they name
    # (include) or never count wherever they are (exclude; it wins over
    # include). They apply to BOM and SES warnings; RFS incidents are
    # always fire, within the hazard radius.
    warning_categories: tuple = field(default_factory=lambda: _pairs("ALMANAC_WARNING_CATEGORIES", WARNING_CATEGORIES))
    warning_include: tuple = field(default_factory=lambda: tuple(c.lower() for c in _list("ALMANAC_WARNING_INCLUDE", "")))
    warning_exclude: tuple = field(default_factory=lambda: tuple(c.lower() for c in _list(
        "ALMANAC_WARNING_EXCLUDE", "closed water,coastal waters,marine wind,surf,sheep graziers")))
    # BOM warnings that pinpoint a threat (they redraw at once and may bring
    # a map), as title words; "watch" in a title always makes a notice.
    bom_specific: tuple = field(default_factory=lambda: tuple(w.lower() for w in _list(
        "ALMANAC_BOM_SPECIFIC", "severe thunderstorm warning,severe weather warning,flood warning")))
    # Title words that make a BOM warning an advice-level notice.
    bom_advice_words: tuple = field(default_factory=lambda: tuple(w.lower() for w in _list("ALMANAC_BOM_ADVICE", "watch,minor")))
    # Titles starting with these are dropped (a final or cancelled warning
    # is no longer in force).
    bom_drop_prefixes: tuple = field(default_factory=lambda: tuple(w.lower() for w in _list("ALMANAC_BOM_DROP", "final,cancellation")))
    # BOM products whose map is shown first when several warnings have one:
    # the detailed storm warning's map shows the cells and their track.
    bom_map_first: tuple = field(default_factory=lambda: _list("ALMANAC_BOM_MAP_FIRST", "IDN21035"))
    # HazardWatch alerts from these agencies are skipped (their own feed
    # covers them: RFS).
    ses_skip_agencies: tuple = field(default_factory=lambda: _list("ALMANAC_SES_SKIP_AGENCIES", "NSWRFS"))
    # Providers: which adapter supplies each kind of data ("none" turns a
    # kind off). See almanac/providers/__init__.py for the registered names.
    forecast_provider: str = field(default_factory=lambda: _env("ALMANAC_FORECAST", "openmeteo"))
    outlook_provider: str = field(default_factory=lambda: _env("ALMANAC_OUTLOOK", "bom"))
    observations_provider: str = field(default_factory=lambda: _env("ALMANAC_OBSERVATIONS", "bom"))
    hazard_providers: tuple = field(default_factory=lambda: _list("ALMANAC_HAZARDS", "rfs,hazardwatch,bom"))
    warning_map_provider: str = field(default_factory=lambda: _env("ALMANAC_WARNING_MAPS", "bom"))
    fire_danger_provider: str = field(default_factory=lambda: _env("ALMANAC_FIRE_DANGER", "rfs"))
    air_quality_provider: str = field(default_factory=lambda: _env("ALMANAC_AIR_QUALITY", "openmeteo"))
    photo_provider: str = field(default_factory=lambda: _env("ALMANAC_PHOTOS", "commons"))
    normals_provider: str = field(default_factory=lambda: _env("ALMANAC_NORMALS", "era5"))
    # Rain radar for radar mode (button C). The product is BOM's IDR<site><range>:
    # IDR714 is Sydney (Terrey Hills) at its 64 km range.
    radar_provider: str = field(default_factory=lambda: _env("ALMANAC_RADAR", "bom"))
    radar_product: str = field(default_factory=lambda: _env("ALMANAC_RADAR_PRODUCT", "IDR714"))
    # Observations (BOM station WMO ids, from the state's 10-minute feed):
    # the station that describes home, stand-ins for when it is silent, and
    # coastal stations a southerly change reaches first.
    obs_station: str = field(default_factory=lambda: _env("ALMANAC_OBS_STATION", "94760"))  # Horsley Park
    # Sydney Olympic Park, Bankstown
    obs_crosscheck: tuple = field(default_factory=lambda: _list("ALMANAC_OBS_CROSSCHECK", "95765,94765"))
    # Kurnell, Sydney Airport, Fort Denison, Observatory Hill
    obs_leading: tuple = field(default_factory=lambda: _list("ALMANAC_OBS_LEADING", "95756,94767,94769,94768"))
    # The state's observations product (IDN60920 is New South Wales).
    obs_product: str = field(default_factory=lambda: _env("ALMANAC_OBS_PRODUCT", "IDN60920"))
    # USB mode: serial device of a frame plugged into this machine (empty = off).
    usb_device: str = field(default_factory=lambda: _env("ALMANAC_USB_DEVICE", ""))
    # Wikimedia asks API clients for a descriptive User-Agent with a contact URL.
    user_agent: str = field(
        default_factory=lambda: _env("ALMANAC_USER_AGENT", "inky-almanac/1.0 (https://github.com/abradner/inky-almanac; personal e-ink frame)")
    )

"""Hazard adapter: Bureau of Meteorology warnings for NSW.

Warnings come from BOM's public RSS, filtered to the areas that cover home
(Sydney Metropolitan, Hawkesbury-Nepean, ...). Their maps are
bom_warning_maps.py.
"""

import re
import xml.etree.ElementTree as ET

from ..hazards import Hazard
from ..warning_rules import WarningRules
from .base import CachedHazardFeed

BOM_WARNINGS_NSW = "https://reg.bom.gov.au/fwo/IDZ00054.warnings_nsw.xml"


# How a BOM warning's category maps onto the poster's hazard kinds (its
# icon vocabulary). Anything else is "weather".
_KIND_OF = {"flood": "flood", "thunderstorm": "storm"}


def bom_hazards(rss_xml, rules):
    """BOM NSW warnings that count for home, by `rules` (a WarningRules):

    - dropped if the title starts with a `drop` word (final,
      cancellation) or names a `ignore` word;
    - dropped if its category is in `exclude`, whatever its area;
    - kept if its page is one of `products`, its category is in
      `include`, or its title names one of `areas`.
    """
    out = []
    root = ET.fromstring(rss_xml)
    for item in root.iter("item"):
        raw = " ".join((item.findtext("title") or "").split())
        # "10/04:40 EDT Severe Thunderstorm Warning for ..." -> drop the stamp
        title = re.sub(r"^\d{1,2}/\d{2}:\d{2}\s+\w+\s+", "", raw)
        low = title.lower()
        link = (item.findtext("link") or "").strip()
        if low.startswith(rules.drop) or any(i.lower() in low for i in rules.ignore):
            continue
        category = rules.category_of(title)
        near = any(p and p in link for p in rules.products) or any(a.lower() in low for a in rules.areas)
        if not rules.wanted(category, near):
            continue
        parts = re.split(r"\s+for\s+", title, maxsplit=1)  # "Severe Thunderstorm Warning" | area
        name = parts[0].strip()
        area = re.sub(r"^(people in |the )", "", parts[1].strip()) if len(parts) > 1 else ""
        advice = any(w in name.lower() for w in rules.advice)
        specific = any(s in name.lower() for s in rules.specific) and "watch" not in name.lower()
        # The raw title carries the issue time, so a reissue is a new alert.
        out.append(Hazard(_KIND_OF.get(category, "weather"), "advice" if advice else "watch", name, None, "BOM",
                          specific=specific, ident="BOM:" + raw, url=link or None, detail=area, titled=True,
                          category=category))
    return out


def check_rss(xml_text):
    if ET.fromstring(xml_text).find("channel") is None:
        raise ValueError("not an RSS document")


class BomWarnings(CachedHazardFeed):
    name = "BOM"
    cache_name = "bom-warnings.json"

    def fetch(self):
        return self.get_text(BOM_WARNINGS_NSW)

    def check(self, data):
        check_rss(data)

    def parse(self, data, now):
        return bom_hazards(data, WarningRules.from_config(self.cfg))

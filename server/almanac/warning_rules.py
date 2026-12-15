"""The warning-filter rules, apart from where they are read from.

Providers decide what counts as a warning for home by these rules; they take
a `WarningRules`, never the whole `Config`, so a provider can't reach for an
unrelated setting. `Config` reads them from the environment
(`WarningRules.from_config`)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class WarningRules:
    categories: tuple = ()  # ((word, category), ...): first word in a title/event wins
    include: tuple = ()  # categories that count whatever area they name
    exclude: tuple = ()  # categories that never count (wins over include)
    areas: tuple = ()  # BOM titles must name one of these areas...
    products: tuple = ()  # ...or come from one of these products
    ignore: tuple = ()  # titles naming one of these words are dropped
    specific: tuple = ()  # title words of warnings that pinpoint a threat
    advice: tuple = ()  # title words that make a warning an advice-level notice
    drop: tuple = ()  # titles starting with these are dropped (final, cancelled)
    map_first: tuple = ()  # products whose map is shown first
    skip_agencies: tuple = ()  # SES alerts from these agencies are skipped (their own feed covers them)

    @classmethod
    def from_config(cls, cfg):
        return cls(categories=cfg.warning_categories, include=cfg.warning_include, exclude=cfg.warning_exclude,
                   areas=cfg.bom_warning_areas, products=cfg.bom_warning_products, ignore=cfg.bom_warning_ignore,
                   specific=cfg.bom_specific, advice=cfg.bom_advice_words, drop=cfg.bom_drop_prefixes,
                   map_first=cfg.bom_map_first, skip_agencies=cfg.ses_skip_agencies)

    def category_of(self, text):
        """The category of a warning's title or event: the first `categories`
        word ((word, category), ...) it contains, or ""."""
        low = (text or "").lower()
        for word, category in self.categories:
            if word in low:
                return category
        return ""

    def wanted(self, category, near):
        """Whether a warning counts: never if its category is excluded, always
        if it is included, otherwise only if it is `near` home (its area or
        distance matched)."""
        if category and category in self.exclude:
            return False
        return near or bool(category and category in self.include)

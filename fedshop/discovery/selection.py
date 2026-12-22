"""Choose which publishers are known up front, how they lay out their documents and which run a query service."""
import random

from . import layout
from .common import by_kind_and_number, kind_of, number

SERVICE_KINDS = {"producer": "brands", "vendor": "shops", "ratingsite": "review_sites"}   # kind -> config key
SIZE_FIELDS = {"producer": "products", "vendor": "offers", "ratingsite": "reviews"}       # what the size of a kind counts
SELECTIONS = ("largest", "data")


def choose_known(dconf, names, member_market=None):
    """The shops and review sites that engines know before execution."""
    explicit = dconf.known_conf.get("members")
    if explicit:
        return sorted(set(explicit) & set(names), key=by_kind_and_number)
    rng = random.Random(dconf.known_conf.get("seed", 42))
    ratio = float(dconf.known_conf.get("ratio", 0.5))
    market = member_market or {}
    chosen = []
    for kind in ("vendor", "ratingsite"):
        for m in sorted({market.get(n, 0) for n in names}):
            group = sorted((n for n in names if kind_of(n) == kind and market.get(n, 0) == m), key=number)
            count = round(ratio * len(group))
            if member_market and group:
                count = max(1, count)   # every market has a known shop and a known review site
            chosen += rng.sample(group, count)
    return sorted(chosen, key=by_kind_and_number)


def choose_layouts(dconf, names, known):
    """The layout of each shop and review site."""
    conf = dconf.layout_conf
    if "product_pages" in conf:
        raise ValueError("layout.product_pages is now given per kind: layout.shops.product_pages, "
                         "layout.review_sites.product_pages")
    rng = random.Random(conf.get("seed", 42))
    layouts = dict.fromkeys(names, layout.PER_RESOURCE)
    for kind, key, options in (("vendor", "shops", (layout.PRODUCT_PAGES,)),
                               ("ratingsite", "review_sites", (layout.PRODUCT_PAGES, layout.BY_DAY))):
        shares = {name.replace("_", "-"): float(share) for name, share in dict(conf.get(key) or {}).items()}
        unknown = set(shares) - set(options)
        if unknown:
            raise ValueError(f"layout.{key}: unknown layouts {sorted(unknown)}")
        if sum(shares.values()) > 1:
            raise ValueError(f"layout.{key}: the shares add up to more than 1")
        # The shares hold for the known and the discoverable publishers separately
        for is_known in (True, False):
            rest = sorted((n for n in names if kind_of(n) == kind and (n in known) == is_known), key=number)
            size = len(rest)
            for option in options:
                count = round(shares.get(option, 0) * size)
                chosen = rng.sample(rest, min(count, len(rest)))
                layouts.update((n, option) for n in chosen)
                rest = [n for n in rest if n not in chosen]
    return layouts


def choose_services(conf, sizes):
    """The discoverable publishers that run a query service. sizes: kind -> {publisher: size}."""
    select = conf.get("select", "largest")
    if select not in SELECTIONS:
        raise ValueError(f"services.select: {select!r} is not one of {', '.join(SELECTIONS)}")
    chosen = set()
    for kind, key in SERVICE_KINDS.items():
        share = float(conf[key])
        if not 0 <= share <= 1:
            raise ValueError(f"services.{key}: {share} is not between 0 and 1")
        group = sizes.get(kind, {})
        names = sorted(group, key=number)
        if select == "largest":
            chosen.update(sorted(names, key=lambda n: (-group[n], number(n)))[:round(share * len(names))])
        else:
            # Add publishers until they hold the share of the data. The order does not depend on the share,
            # so a larger share keeps every service of a smaller one.
            random.Random(f"{conf.get('seed', 42)}|{key}").shuffle(names)
            target, total = share * sum(group.values()), 0
            for name in names:
                if total >= target:
                    break
                chosen.add(name)
                total += group[name]
    return chosen

"""Markets: groups of countries whose shops, review sites, reviewers and brands only deal with each other.

They bound how much of the data a query can reach. Shop i and review site i are in market i mod markets.count.
"""
import random
import zlib
from collections import defaultdict

from .common import number

GLOBAL = -1   # the market of the brands that are sold everywhere


def market_count(dconf):
    """The number of markets. 1 means no markets."""
    return max(1, int(dconf.markets_conf.get("count") or 1))


def pool_size(dconf):
    """The number of products sold in each market."""
    return dconf.pool // market_count(dconf)


def spread_shares(conf):
    """brands.type_spread as (spread, share) pairs, or None if it is not set."""
    spread = conf.get("type_spread")
    if not spread:
        return None
    shares = [("all" if str(k) == "all" else int(k), float(v)) for k, v in dict(spread).items()]
    total = sum(share for _, share in shares)
    if abs(total - 1) > 1e-6:
        raise ValueError(f"brands.type_spread: the shares add up to {total}, not 1")
    return shares


class Markets:
    """The market of every publisher and product type, and the products sold in each market."""

    def __init__(self, dconf, catalog, members, types):
        conf = dconf.markets_conf
        self.count = market_count(dconf)
        self.enabled = self.count > 1
        self.seed = conf.get("seed", 42)
        self.countries, self.names = [None], ["all"]
        if self.enabled:
            countries = conf.get("countries")
            if not countries or len(countries) != self.count:
                raise ValueError(f"markets.countries must give {self.count} lists of country codes, one per market")
            self.countries = [list(c) for c in countries]
            self.names = ["-".join(c) for c in self.countries]

        n_global = int(conf.get("global_brands") or 0) if self.enabled else 0
        self.brand_market = {b: self.market_of_brand(b, n_global) for b in range(catalog.count)}
        self.member_market = {m: number(m) % self.count for m in members}

        size = pool_size(dconf)
        n_shared = round(float(conf.get("global_share") or 0) * size) if n_global else 0
        self.pool = self.build_pools(catalog, size, n_shared) if self.enabled else {0: list(range(size))}

        shares = spread_shares(dconf.brands_conf) if self.enabled else None
        self.type_markets = (self.spread_types(types, shares) if shares
                             else {t: frozenset(range(self.count)) for t in types})
        self.available = self.types_per_market() if shares else None   # None: products keep their types

    def market_of_brand(self, brand, n_global):
        """The largest brands are global. The others alternate, so each market gets large and small ones."""
        if not self.enabled:
            return 0
        return GLOBAL if brand < n_global else (brand - n_global) % self.count

    def build_pools(self, catalog, size, n_shared):
        """The products of each market, of which n_shared come from global brands."""
        by_market = defaultdict(list)
        for n in range(catalog.n):
            by_market[self.product_market(catalog, n)].append(n)
        shared = by_market[GLOBAL][:n_shared]
        if len(shared) < n_shared:
            raise ValueError(f"The global brands have {len(shared)} products, not the {n_shared} each market shares")
        pools = {}
        for m in range(self.count):
            local = by_market[m][:size - n_shared]
            if len(local) < size - n_shared:
                raise ValueError(f"Market {self.names[m]} has {len(local)} products of its own brands, "
                                 f"not the {size - n_shared} its pool needs: lower members.pool")
            pools[m] = local + shared
            random.Random(f"{self.seed}|pool|{m}").shuffle(pools[m])
        return pools

    def spread_types(self, types, shares):
        """The markets of each product type: one, several or all, according to the shares."""
        order = sorted(types)
        random.Random(f"{self.seed}|types").shuffle(order)
        type_markets = {}
        start = 0
        for k, (spread, share) in enumerate(shares):
            is_last = k == len(shares) - 1
            end = len(order) if is_last else start + round(share * len(order))
            for i, t in enumerate(order[start:end]):
                if spread == "all" or spread >= self.count:
                    type_markets[t] = frozenset(range(self.count))
                else:
                    home = i % self.count
                    step = 1 + (i // self.count) % (self.count - 1)   # varies which markets are combined
                    type_markets[t] = frozenset((home + j * step) % self.count for j in range(spread))
            start = end
        return type_markets

    def types_per_market(self):
        """The product types available in each market."""
        available = {m: sorted(t for t, ms in self.type_markets.items() if m in ms) for m in range(self.count)}
        available[GLOBAL] = sorted(t for t, ms in self.type_markets.items() if len(ms) == self.count)
        if not available[GLOBAL]:
            raise ValueError("brands.type_spread gives no type available in every market, for the global brands")
        return available

    def product_market(self, catalog, n):
        """The market of the brand that makes product n."""
        return self.brand_market[catalog.brand_of[n]]

    def remap_type(self, catalog, n, t):
        """Replace type t of product n by one that is available in the product's market."""
        if self.available is None:
            return t
        available = self.available[self.product_market(catalog, n)]
        return available[zlib.crc32(str(t).encode()) % len(available)]

    def country(self, market, name, original):
        """The country of a publisher: one of its market's, or the original for a global brand."""
        if not self.enabled or market == GLOBAL:
            return original
        return random.Random(f"{self.seed}|country|{name}").choice(self.countries[market])

    def name(self, market):
        """The name of a market."""
        return "global" if market == GLOBAL else self.names[market]

    def describe(self, publishers, reviewer_site, type_iri):
        """The content of markets.json."""
        markets = {}
        for name, info in publishers.items():
            kind = info["kind"]
            if kind == "producer":
                markets[name] = self.name(self.brand_market[number(name)])
            elif kind in ("vendor", "ratingsite"):
                markets[name] = self.name(self.member_market[name])
            elif kind == "reviewer":
                markets[name] = self.name(self.member_market[reviewer_site[name]])
        return {"markets": self.names, "publishers": markets,
                "types": {type_iri(t): sorted(self.names[m] for m in ms) for t, ms in sorted(self.type_markets.items())}}

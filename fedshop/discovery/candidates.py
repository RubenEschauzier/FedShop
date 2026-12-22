"""Draw values for the placeholders of each query template from the generated data."""
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from .common import BSBM, LOGGER, RDF_TYPE, RDFS_LABEL, kind_of, number, publisher_of, sparql_csv

PREFIXES = """PREFIX bsbm: <http://www4.wiwiss.fu-berlin.de/bizer/bsbm/v01/vocabulary/>
PREFIX fs: <http://fedshop.example.org/vocab#>
PREFIX rev: <http://purl.org/stuff/rev#>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""


class Values:
    """The data that placeholder values are drawn from."""

    def __init__(self, dconf, publishers):
        self.dconf = dconf
        self.publishers = publishers
        known = sorted((n for n, info in publishers.items() if info["known"]), key=number)
        self.shops = [n for n in known if kind_of(n) == "vendor"]
        self.sites = [n for n in known if kind_of(n) == "ratingsite"]
        self.us = f"{dconf.ns('taxonomy')}countries#US"
        self.load_offers()
        self.load_reviews()
        self.load_products()
        markets = json.loads(Path(dconf.path("markets.json")).read_text())
        self.type_markets = {t: frozenset(names) for t, names in markets["types"].items()}

    def load_offers(self):
        """Read the shops and their offers."""
        self.offers_at = defaultdict(lambda: defaultdict(list))   # shop -> product -> offers
        self.offer_count = Counter()                              # product -> number of offers
        for r in self.rows("SELECT ?g ?x ?o WHERE { GRAPH ?g { ?l fs:listingOf ?x . ?o bsbm:product ?l } }"):
            self.offers_at[self.publisher(r["g"])][r["x"]].append(r["o"])
            self.offer_count[r["x"]] += 1
        self.sold = sorted(self.offer_count)
        self.brand_sold = Counter(self.publisher(x) for x in self.sold)   # brand -> number of products on sale
        self.valid_to = {r["o"]: datetime.fromisoformat(r["d"])
                         for r in self.rows("SELECT ?o ?d WHERE { GRAPH ?g { ?o bsbm:validTo ?d } }")}
        self.delivery_days = {r["o"]: int(r["d"])
                              for r in self.rows("SELECT ?o ?d WHERE { GRAPH ?g { ?o bsbm:deliveryDays ?d } }")}
        self.vendor_record = {self.publisher(r["g"]): r["v"]
                              for r in self.rows("SELECT ?g ?v WHERE { GRAPH ?g { ?v rdf:type bsbm:Vendor } }")}
        self.country = {self.publisher(r["g"]): r["c"] for r in self.rows(
            "SELECT DISTINCT ?g ?c WHERE { GRAPH ?g { ?o bsbm:vendor ?v . ?v bsbm:country ?c } }")}

    def load_reviews(self):
        """Read the reviews and their ratings."""
        self.reviews_at = defaultdict(list)     # review site -> reviews
        self.review_sites = defaultdict(set)    # product -> review sites
        self.review_count = Counter()           # product -> number of reviews
        self.english_count = Counter()          # product -> number of English reviews
        for r in self.rows("SELECT ?g ?x ?r ?lang WHERE { GRAPH ?g { ?l fs:listingOf ?x . ?r bsbm:reviewFor ?l . "
                           "?r rev:text ?t } BIND(lang(?t) AS ?lang) }"):
            site = self.publisher(r["g"])
            self.reviews_at[site].append(r["r"])
            self.review_sites[r["x"]].add(site)
            self.review_count[r["x"]] += 1
            self.english_count[r["x"]] += r["lang"] == "en"
        self.reviewed = sorted(self.review_count)

        ratings = {int(r["r"]): int(r["n"]) for r in self.rows(
            "SELECT ?r (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?x bsbm:rating1 ?r } } GROUP BY ?r")}
        total = sum(self.review_count.values())
        # Rating -> the share of the reviews with that rating or a higher one
        self.rating_share = {r: sum(n for k, n in ratings.items() if k >= r) / total for r in range(1, 11)}

    def load_products(self):
        """Read the properties of the products that have a listing."""
        self.label = {}
        self.types, self.features = defaultdict(list), defaultdict(list)
        self.num = defaultdict(dict)        # product -> i -> productPropertyNumeric<i>
        self.of_type = defaultdict(set)     # type -> products
        type_iri = re.compile(rf"^{re.escape(self.dconf.ns('taxonomy'))}(?:[^#]*/)?ProductType\d+#")
        for r in self.rows(
                "SELECT DISTINCT ?x ?p ?v WHERE { GRAPH ?h { ?l fs:listingOf ?x } GRAPH ?g { ?x ?p ?v } "
                "FILTER(?p IN (rdf:type, bsbm:productFeature, rdfs:label, "
                "bsbm:productPropertyNumeric1, bsbm:productPropertyNumeric2, bsbm:productPropertyNumeric3)) }"):
            x, p, v = r["x"], r["p"], r["v"]
            if p == RDFS_LABEL:
                self.label[x] = v
            elif p == f"{BSBM}productFeature":
                self.features[x].append(v)
            elif p.startswith(f"{BSBM}productPropertyNumeric"):
                self.num[x][int(p[-1])] = int(float(v))
            elif p == RDF_TYPE and type_iri.match(v):
                self.types[x].append(v)
                self.of_type[v].add(x)

    def rows(self, query):
        """Run a query over all publishers."""
        return sparql_csv(self.dconf.endpoint, PREFIXES + query)

    def publisher(self, iri):
        """The publisher that holds an IRI."""
        return publisher_of(self.dconf, iri)

    def endpoint_of(self, name):
        """The endpoint of a publisher."""
        return self.publishers[name]["endpoint"]

    def us_offers(self, product):
        """The offers for a product by vendors in the US."""
        return [o for shop, offers in self.offers_at.items() if self.country.get(shop) == self.us
                for o in offers.get(product, [])]

    def alternate_spread(self, items, type_of=lambda item: item):
        """Alternate between items whose product type is available in one market, in two and in all."""
        by_spread = defaultdict(list)
        for item in items:
            by_spread[len(self.type_markets[type_of(item)])].append(item)
        queues = [by_spread[spread][::-1] for spread in sorted(by_spread)]
        result = []
        while any(queues):
            result += [queue.pop() for queue in queues if queue]
        return result

    def types_near(self, t, others):
        """The other types available in the markets of type t only, or else those that share a market with it."""
        markets = self.type_markets[t]
        within = [u for u in others if self.type_markets[u] <= markets]
        sharing = [u for u in others if self.type_markets[u] & markets]
        return within or sharing or others


def lower_bound(values, target):
    """A bound with about target of the values above it."""
    values = sorted(values, reverse=True)
    return values[min(target, len(values)) - 1] - 1 if values else 0


class Candidates:
    """Draws up to `limit` candidates for each template, aiming at lo to hi answers.

    There is one method per template. Each yields dicts of placeholder values.
    """

    def __init__(self, values, rng, limit, rows):
        self.values = values
        self.rng = rng
        self.limit = limit
        self.lo, self.hi = rows

    # ----- helpers -----
    def target(self):
        """A number of answers to aim at, in the lower part of the range."""
        return self.rng.randint(self.lo, max(self.lo, min(self.hi, 3 * self.lo + 20)))

    def shuffled(self, items):
        """The items in a random order that does not depend on their original order."""
        items = sorted(items)
        self.rng.shuffle(items)
        return items

    def repeated(self, items):
        """As many random items as there are candidates."""
        return [self.rng.choice(items) for _ in range(self.limit)]

    def sold_of_type(self, t):
        """The products of a type that are on sale."""
        return sorted(self.values.of_type[t].intersection(self.values.sold))

    def types(self):
        """The product types with enough products on sale."""
        return self.values.alternate_spread([t for t in self.shuffled(self.values.of_type)
                                             if len(self.sold_of_type(t)) >= self.lo])

    def numbers(self, products, i):
        """The values of productPropertyNumeric<i>."""
        return [self.values.num[x].get(i, 0) for x in products]

    def rating_bound(self, reviews):
        """The rating that about the target number of these reviews have at least."""
        target = self.target()
        return min(range(1, 11), key=lambda r: abs(reviews * self.values.rating_share[r] - target))

    def current_date(self, anchors, offers):
        """A date on which one of the anchor offers is still valid, and some of the other offers no longer are."""
        valid_to = self.values.valid_to
        latest = self.rng.choice(sorted(valid_to[o] for o in anchors if o in valid_to)) - timedelta(days=1)
        earlier = sorted({valid_to[o] for o in offers if o in valid_to and valid_to[o] < latest})
        return (self.rng.choice(earlier) if earlier else latest).strftime("%Y-%m-%dT%H:%M:%S")

    # ----- templates -----
    def q01(self):
        """Product types, with a bound on a numeric property."""
        for t in self.types()[:self.limit]:
            yield {"ProductType": t, "x": lower_bound(self.numbers(self.sold_of_type(t), 1), self.target())}

    def q02(self):
        """Any product with a listing."""
        for product in self.shuffled(self.values.label)[:self.limit]:
            yield {"Product": product}

    def q03(self):
        """Product types, with bounds on two numeric properties."""
        for t in self.types()[:self.limit]:
            products = self.sold_of_type(t)
            # Two independent bounds that each keep the square root of the wanted share
            share = min(1.0, self.target() / len(products)) ** 0.5
            count = round(share * len(products))
            x = lower_bound(self.numbers(products, 1), max(1, count))
            y = sorted(self.numbers(products, 3))[max(0, count - 1)] + 1
            features = sorted(self.values.features[self.rng.choice(products)])
            yield {"ProductType": t, "x": x, "y": y, "ProductFeature": self.rng.choice(features or ["none"])}

    def q04(self):
        """Pairs of product types, with a bound for each."""
        types = self.types()
        for t in types[:self.limit]:
            others = self.values.types_near(t, [u for u in types if u != t])
            if not others:
                continue
            other = self.rng.choice(others)
            half = max(1, self.target() // 2)
            yield {"ProductType1": t, "ProductType2": other,
                   "x": lower_bound(self.numbers(self.sold_of_type(t), 1), half),
                   "y": lower_bound(self.numbers(self.sold_of_type(other), 2), half)}

    def q05(self):
        """Products on sale, with one of their types."""
        for product in self.shuffled(self.values.sold)[:self.limit]:
            types = sorted(self.values.types[product])
            if types and len(self.values.num[product]) >= 2:
                yield {"Product": product, "ProductType": self.rng.choice(types)}

    def q06(self):
        """Known shops, with a word from their products' labels."""
        for shop in self.repeated(self.values.shops):
            labels = [self.values.label[x].lower() for x in self.values.offers_at[shop] if x in self.values.label]
            # The word is a sequence of three letters that occurs in enough labels
            words = Counter(word for label in labels
                            for word in {label[i:i + 3] for i in range(len(label) - 2)} if word.isalpha())
            fitting = sorted(word for word, n in words.items() if self.lo <= n <= self.hi)
            if fitting:
                yield {"Shop": self.values.endpoint_of(shop), "Vendor": self.values.vendor_record[shop],
                       "word": self.rng.choice(fitting)}

    def q07(self):
        """Products that a known shop in the US sells, reviewed at three or more sites."""
        values = self.values
        shops = [shop for shop in values.shops if values.country.get(shop) == values.us]
        if not shops:
            LOGGER.warning("q07: no known shop is in the US")
        pairs = [(shop, x) for shop in shops for x, offers in values.offers_at[shop].items()
                 if self.lo <= values.review_count[x] <= self.hi and len(values.review_sites[x]) >= 3
                 and any(o in values.valid_to for o in offers)]
        for shop, product in self.shuffled(pairs)[:self.limit]:
            yield {"Shop": values.endpoint_of(shop), "Product": product, "Country": values.us,
                   "currentDate": self.current_date(values.offers_at[shop][product], values.us_offers(product))}

    def q08(self):
        """Products with enough English reviews, at three or more sites."""
        products = [x for x in self.values.reviewed if self.lo <= self.values.english_count[x] <= self.hi
                    and len(self.values.review_sites[x]) >= 3]
        for product in self.shuffled(products)[:self.limit]:
            yield {"Product": product}

    def q09(self):
        """Reviews at known review sites."""
        for site in self.repeated(self.values.sites):
            reviews = sorted(self.values.reviews_at[site])
            yield {"Site": self.values.endpoint_of(site), "Review": self.rng.choice(reviews)}

    def q10(self):
        """Products that a vendor in the US delivers within 3 days."""
        values = self.values
        fast = {}   # product -> offers that the query can return
        for x in values.sold:
            fast[x] = [o for o in values.us_offers(x) if values.delivery_days.get(o, 99) <= 3 and o in values.valid_to]
        for product in self.shuffled(x for x in values.sold if fast[x])[:self.limit]:
            yield {"Product": product, "Country": values.us,
                   "currentDate": self.current_date(fast[product], fast[product])}

    def q11(self):
        """Offers at known shops."""
        for shop in self.repeated(self.values.shops):
            offers = sorted(o for offers in self.values.offers_at[shop].values() for o in offers)
            yield {"Shop": self.values.endpoint_of(shop), "Offer": self.rng.choice(offers)}

    q12 = q11

    def q13(self):
        """Products of brands with enough products on sale."""
        products = [x for x in self.values.sold
                    if self.lo <= self.values.brand_sold[self.values.publisher(x)] <= self.hi]
        for product in self.shuffled(products)[:self.limit]:
            yield {"Product": product}

    def q14(self):
        """Reviewed products, with one of their types and a bound on the rating."""
        pairs = [(product, self.rng.choice(sorted(self.values.types[product])))
                 for product in self.shuffled(self.values.reviewed)[:self.limit * 10] if self.values.types[product]]
        for product, t in self.values.alternate_spread(pairs, lambda pair: pair[1])[:self.limit]:
            reviews = sum(self.values.review_count[x] for x in self.values.of_type[t])
            yield {"Product": product, "ProductType": t, "r": self.rating_bound(reviews)}

    def q15(self):
        """Products with many reviews at known shops."""
        pairs = [(shop, x) for shop in self.values.shops for x in self.values.offers_at[shop]
                 if self.values.review_count[x] >= 25]
        for shop, product in self.shuffled(pairs)[:self.limit]:
            yield {"Shop": self.values.endpoint_of(shop), "Product": product}

    def q16(self):
        """Known shops, with a type of their products and a bound on the rating."""
        options = []
        for shop in self.values.shops:
            reviews = Counter()   # type -> number of reviews of the shop's products
            for x in self.values.offers_at[shop]:
                for t in self.values.types.get(x, []):
                    reviews[t] += self.values.review_count[x]
            options += [(shop, t, n) for t, n in reviews.items() if n >= self.lo]
        for shop, t, n in self.values.alternate_spread(self.shuffled(options), lambda option: option[1])[:self.limit]:
            yield {"Shop": self.values.endpoint_of(shop), "ProductType": t, "r": self.rating_bound(n)}

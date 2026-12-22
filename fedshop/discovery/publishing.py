"""Divide FedShop's data over publishers: brands, shops, review sites, reviewers and the taxonomy.

FedShop gives every shop and review site its own copy of the products. Here, a product is described once, by its
brand, and shops and review sites link to it from their listings. docs/data-model.md describes the result.
"""
import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import layout
from .catalog import Catalog
from .common import (BSBM, COUNTRIES, DCTERMS_IDENTIFIER, FS, LOGGER, OWL_SAMEAS, PIM_STORAGE_OF, RDF_TYPE,
                     RDFS_LABEL, SEEALSO, by_kind_and_number, graph_file, graph_order, kind_of, nt, number,
                     read_nquads, terms)
from .markets import Markets
from .selection import SERVICE_KINDS, SIZE_FIELDS, choose_known, choose_layouts, choose_services

XSD = "http://www.w3.org/2001/XMLSchema#"
DC_PUBLISHER = "http://purl.org/dc/elements/1.1/publisher"
REV_REVIEWER = "http://purl.org/stuff/rev#reviewer"
FOAF_MADE = "http://xmlns.com/foaf/0.1/made"
LISTING_OF = f"{FS}listingOf"
LISTING = f"{FS}Listing"
RECORD_TYPES = {f"<{BSBM}{kind}>" for kind in ("Producer", "Vendor", "RatingSite", "Person")}

# FedShop's IRIs
FEDSHOP_MEMBER = re.compile(r"^http://www\.((?:vendor|ratingsite)\d+)\.fr/(.*)$")
GLOBAL = re.compile(r"^(ProductType|ProductFeature|Product|Producer)(\d+)$")
LOCAL = re.compile(r"^([A-Za-z]+)(\d+)$")
PRODUCT_TYPE = re.compile(r"^<" + re.escape(BSBM) + r"ProductType(\d+)>$")
# FedShop's literals
DATE = re.compile(r'^"(\d{4}-\d{2}-\d{2})')
DATE_ONLY = re.compile(r'^"(\d{4}-\d{2}-\d{2})"\^\^<' + re.escape(XSD) + r'dateTime>$')
DOUBLE = re.compile(r'^"([^"]*)"\^\^<' + re.escape(XSD) + r'double>$')

# Config keys for the number of rdfs:seeAlso links between listings, by the kinds they link
LISTING_LINKS = {
    ("vendor", "ratingsite"): "reviews",
    ("ratingsite", "vendor"): "where_to_buy",
    ("ratingsite", "ratingsite"): "also_reviewed",
}
BRAND_LINKS = {"vendor": "brand_where_to_buy", "ratingsite": "brand_reviews"}


def canonical_literal(term):
    """Write a literal as Virtuoso returns it, so that documents and query services give the same term."""
    # "2008-04-22"^^xsd:dateTime is not a valid dateTime, Virtuoso adds the time
    m = DATE_ONLY.match(term)
    if m:
        return f'"{m.group(1)}T00:00:00"^^<{XSD}dateTime>'
    # Virtuoso returns doubles with rounding noise, and decimals without trailing zeros
    m = DOUBLE.match(term)
    if m:
        value = m.group(1)
        if "." in value:
            value = value.rstrip("0").rstrip(".") or "0"
        return f'"{value}"^^<{XSD}decimal>'
    return term


def document_of(iri):
    """The document that describes an entity."""
    return iri.split("#", 1)[0]


def fedshop_local(term):
    """The local name in an IRI of a FedShop shop or review site, such as Offer7."""
    return FEDSHOP_MEMBER.match(term[1:-1]).group(2)


class Publishing:
    """Collects the triples of every publisher. build() fills it and returns the content of publishers.json."""

    def __init__(self, dconf):
        self.dconf = dconf
        self.catalog = Catalog(dconf)
        self.members = sorted(dconf.member_names, key=by_kind_and_number)   # shops and review sites
        self.sites = [m for m in self.members if kind_of(m) == "ratingsite"]
        self.markets = Markets(dconf, self.catalog, self.members, self.catalog.type_numbers())
        member_market = self.markets.member_market if self.markets.enabled else None
        self.known = set(choose_known(dconf, self.members, member_market))
        self.layouts = choose_layouts(dconf, self.members, self.known)
        self.brands_layout = dconf.layout_conf.get("brands", layout.PER_PRODUCT)
        if self.brands_layout not in (layout.PER_PRODUCT, layout.BY_MONTH):
            raise ValueError(f"layout.brands: {self.brands_layout!r} is not {layout.PER_PRODUCT} or {layout.BY_MONTH}")

        self.data = defaultdict(list)         # publisher -> N-Triples lines
        self.placements = []                  # N-Quads lines: triples with the extra document to put them in
        self.links = []                       # rows of links.tsv
        self.listings = defaultdict(dict)     # product number -> {publisher: listing IRI}
        self.categories = defaultdict(set)    # product type IRI -> brands that make it
        self.countries = set()                # codes of the countries in use
        self.reviewers = []
        self.reviewer_iri = {}                # (review site, FedShop's name) -> IRI
        self.reviewer_site = {}               # reviewer -> review site
        self.entity_count = {}                # shop or review site -> number of offers or reviews
        self.publish_months = {}              # product number -> month
        self.review_day = {}                  # (review site, review) -> date

    # ----- IRIs -----
    def product_iri(self, n):
        """The IRI of product n."""
        ns = self.dconf.ns(f"producer{self.catalog.brand_of[n]}")
        if self.brands_layout == layout.BY_MONTH:
            return f"{ns}products/{self.publish_month(n)}#Product{n}"
        return f"{ns}Product{n}#it"

    def publish_month(self, n):
        """The month in which product n was published, such as 2005-06."""
        if n not in self.publish_months:
            dates = [o for _, p, o in self.catalog.product(n) if p == f"<{BSBM}publishDate>"]
            if len(dates) != 1:
                raise ValueError(f"Product{n} has {len(dates)} publish dates, not one")
            self.publish_months[n] = DATE.match(dates[0]).group(1)[:7]
        return self.publish_months[n]

    def producer_iri(self, brand):
        """The IRI of a brand's own record."""
        return f"{self.dconf.ns(f'producer{brand}')}Producer{brand}#it"

    def member_iri(self, member, local):
        """The IRI for a resource of a FedShop shop or review site."""
        kind = LOCAL.match(local).group(1)
        if kind == "Person":
            return self.reviewer_iri[(member, local)]
        if kind == "Review" and self.layouts.get(member) == layout.BY_DAY:
            if (member, local) not in self.review_day:
                raise ValueError(f"{member}'s {local} has no review date to group it by")
            return f"{self.dconf.ns(member)}reviews/{self.review_day[(member, local)]}#{local}"
        if kind == "Product":
            local = f"Product{self.market_product(member, number(local))}"
        return f"{self.dconf.ns(member)}{local}#it"

    def map_iri(self, iri):
        """The benchmark's IRI for one of FedShop's. Other IRIs stay as they are."""
        m = FEDSHOP_MEMBER.match(iri)
        if m:
            return self.member_iri(*m.groups())
        if iri.startswith(COUNTRIES):
            code = iri[len(COUNTRIES):]
            self.countries.add(code)
            return self.country_iri(code)
        m = GLOBAL.match(iri[len(BSBM):]) if iri.startswith(BSBM) else None
        if not m:
            return iri
        kind, n = m.group(1), int(m.group(2))
        if kind == "Product":
            return self.product_iri(n)
        if kind == "Producer":
            return self.producer_iri(n)
        return f"{self.dconf.ns('taxonomy')}{kind}{n}#it"

    def map_term(self, term):
        """The benchmark's term for one of FedShop's."""
        if term.startswith("<"):
            return f"<{self.map_iri(term[1:-1])}>"
        return canonical_literal(term)

    def country_iri(self, code):
        """The IRI of a country."""
        return f"{self.dconf.ns('taxonomy')}countries#{code}"

    def market_product(self, member, k):
        """The product number for product k of a shop or review site."""
        # Every member is generated with products 0, 1, 2..., which stand for the products of its market
        if not self.markets.enabled:
            return k
        pool = self.markets.pool[self.markets.member_market[member]]
        if k >= len(pool):
            raise ValueError(f"{member} deals in Product{k}, beyond its market's pool of {len(pool)}: "
                             "regenerate the members (members --force) after changing markets")
        return pool[k]

    def record_object(self, publisher, market, p, o):
        """The object of a triple in a publisher's record, with a country of its market."""
        if p == f"<{BSBM}country>":
            code = self.markets.country(market, publisher, o[1:-1][len(COUNTRIES):])
            o = f"<{COUNTRIES}{code}>"
        return self.map_term(o)

    # ----- the publishers' triples -----
    def add(self, publisher, s, p, o):
        """Add a triple to a publisher."""
        self.data[publisher].append(nt(s, p, o))

    def read(self, member):
        """FedShop's triples of a shop or review site."""
        return read_nquads(Path(self.dconf.members_dir, f"{member}.nq"))

    def build_reviewers(self):
        """Make every person of a review site a publisher."""
        for site in self.sites:
            persons = {fedshop_local(s) for s, p, o in self.read(site)
                       if p == f"<{RDF_TYPE}>" and o == f"<{BSBM}Person>"}
            for person in sorted(persons, key=number):
                name = f"reviewer{len(self.reviewers)}"
                self.reviewers.append(name)
                self.reviewer_iri[(site, person)] = f"{self.dconf.ns(name)}profile#it"
                self.reviewer_site[name] = site

    def build_members(self):
        """Add the triples of the shops, review sites and reviewers."""
        for member in self.members:
            if self.layouts[member] == layout.BY_DAY:
                for s, p, o in self.read(member):
                    if p == f"<{BSBM}reviewDate>":
                        self.review_day[(member, fedshop_local(s))] = DATE.match(o).group(1)
            self.build_member(member)

    def build_member(self, member):
        """Add the triples of one shop or review site, and of its reviewers."""
        market = self.markets.member_market[member]
        copies = {}          # the member's copy of a product -> product number
        identified = set()   # its offers or reviews
        for s, p, o in self.read(member):
            local = fedshop_local(s)
            kind = LOCAL.match(local).group(1)
            if kind in ("ProductType", "ProductFeature", "Producer"):
                continue   # described by the taxonomy and the brands
            if kind == "Product":
                if p == f"<{OWL_SAMEAS}>":
                    copies[s] = self.market_product(member, int(GLOBAL.match(o[1:-1][len(BSBM):]).group(2)))
                continue   # described by its brand
            if kind == "Person":
                if p != f"<{DC_PUBLISHER}>":
                    subject = self.map_term(s)
                    reviewer = subject[1:-1].split("/")[-2]
                    self.add(reviewer, subject, p, self.record_object(reviewer, market, p, o))
                continue
            if kind in ("Offer", "Review") and local not in identified:
                identified.add(local)
                self.add(member, self.map_term(s), f"<{DCTERMS_IDENTIFIER}>", f'"{local}"')
            self.add(member, self.map_term(s), p, self.record_object(member, market, p, o))
        self.entity_count[member] = len(identified)

        for copy, n in sorted(copies.items(), key=lambda item: item[1]):
            listing = self.map_term(copy)
            self.listings[n][member] = listing[1:-1]
            self.add(member, listing, f"<{RDF_TYPE}>", f"<{LISTING}>")
            self.add(member, listing, f"<{LISTING_OF}>", f"<{self.product_iri(n)}>")

    def build_reviewer_links(self):
        """Link reviewers to the reviews they wrote."""
        for site in self.sites:
            for line in self.data[site]:
                review, p, reviewer = terms(line)
                if p == f"<{REV_REVIEWER}>":
                    self.add(reviewer[1:-1].split("/")[-2], reviewer, f"<{FOAF_MADE}>", review)

    def product_triples(self, n):
        """The distinct triples with which a brand describes product n."""
        triples = {}   # a dict keeps the order
        for _, p, o in self.catalog.product(n):
            if p == f"<{OWL_SAMEAS}>":
                continue
            product_type = PRODUCT_TYPE.match(o) if p == f"<{RDF_TYPE}>" else None
            if p == f"<{BSBM}producer>":
                o = f"<{self.producer_iri(self.catalog.brand_of[n])}>"
            elif product_type:
                o = f"<{BSBM}ProductType{self.markets.remap_type(self.catalog, n, int(product_type.group(1)))}>"
            triples[(f"<{self.product_iri(n)}>", p, self.map_term(o))] = True
        return list(triples)

    def build_brands(self):
        """Add the triples of the brands and their products."""
        for brand in range(self.catalog.count):
            name = f"producer{brand}"
            for _, p, o in self.catalog.producer(brand):
                if p != f"<{OWL_SAMEAS}>":
                    self.add(name, f"<{self.producer_iri(brand)}>", p,
                             self.record_object(name, self.markets.brand_market[brand], p, o))
        for n in range(self.catalog.n):
            for triple in self.product_triples(n):
                self.add(f"producer{self.catalog.brand_of[n]}", *triple)

    def build_taxonomy(self):
        """Add the product types, the product features and the countries in use."""
        for path in self.catalog.taxonomy_files():
            for s, p, o in read_nquads(path):
                if p != f"<{OWL_SAMEAS}>":
                    self.add("taxonomy", self.map_term(s), p, self.map_term(o))
        for code in sorted(self.countries):
            self.add("taxonomy", f"<{self.country_iri(code)}>", f"<{RDFS_LABEL}>", f'"{code}"')

    def build_storage_links(self):
        """Link every publisher's own record to its storage."""
        for name in [n for n in self.data if n != "taxonomy"]:
            root = self.dconf.ns(name)
            records = {s for s, p, o in map(terms, self.data[name])
                       if p == f"<{RDF_TYPE}>" and o in RECORD_TYPES and s.startswith(f"<{root}")}
            if len(records) != 1:
                raise ValueError(f"{name} has {len(records)} records of its own, not one: {sorted(records)[:3]}")
            self.add(name, records.pop(), f"<{PIM_STORAGE_OF}>", f"<{root}>")

    # ----- links between publishers -----
    def draw_peers(self, key, scope, holders, kind):
        """The listings of a kind of publisher to link to, as many as the config key `links.<key>` says."""
        conf = self.dconf.links_conf
        count = conf.get(key, 0)
        peers = sorted((m for m in holders if kind_of(m) == kind), key=number)
        if not count or not peers:
            return []
        if count == "all":
            return peers
        return sorted(random.Random(f"{conf['seed']}|{key}|{scope}").sample(peers, min(int(count), len(peers))))

    def build_links(self):
        """Link the listings and the brand's description of each product to each other."""
        for n, holders in sorted(self.listings.items()):
            product = self.product_iri(n)
            brand = f"producer{self.catalog.brand_of[n]}"
            members = sorted(holders, key=by_kind_and_number)
            for member in members:
                others = [m for m in holders if m != member]
                for (source_kind, target_kind), key in LISTING_LINKS.items():
                    if kind_of(member) == source_kind:
                        for peer in self.draw_peers(key, f"{n}|{member}", others, target_kind):
                            self.links.append((product, member, holders[member], peer, holders[peer], "seeAlso"))
            for kind, key in BRAND_LINKS.items():
                for peer in self.draw_peers(key, n, holders, kind):
                    self.links.append((product, brand, product, peer, holders[peer], "seeAlso"))
            if self.dconf.links_conf.get("brand_listings"):
                self.links += [(product, brand, product, m, holders[m], "listingOf") for m in members]

        for _, publisher, source, _, target, via in self.links:
            if via == "seeAlso":
                self.add(publisher, f"<{source}>", f"<{SEEALSO}>", f"<{target}>")
            else:
                # The subject is another publisher's listing, so this triple needs a document of the brand
                line = nt(f"<{target}>", f"<{LISTING_OF}>", f"<{source}>")
                self.data[publisher].append(line)
                self.place(line, document_of(source))

    def place(self, line, document):
        """Also put a triple in this document."""
        self.placements.append(f"{line[:-3]} <{document}> .\n")

    def build_placements(self):
        """Copy triples to the document of their object, so that engines find the subject from there."""
        for member in self.members:
            if self.layouts[member] == layout.PRODUCT_PAGES:
                continue   # offers and reviews already are in the document of their listing
            for line in self.data[member]:
                _, p, o = terms(line)
                if p in (f"<{BSBM}product>", f"<{BSBM}reviewFor>"):
                    self.place(line, document_of(o[1:-1]))

        for brand in range(self.catalog.count):
            for line in self.data[f"producer{brand}"]:
                _, p, o = terms(line)
                if p == f"<{BSBM}producer>":
                    self.place(line, document_of(o[1:-1]))

    def build_categories(self):
        """Link product types to the brands that make them."""
        types = f"<{self.dconf.ns('taxonomy')}ProductType"
        for brand in range(self.catalog.count):
            for _, p, o in map(terms, self.data[f"producer{brand}"]):
                if p == f"<{RDF_TYPE}>" and o.startswith(types):
                    self.categories[o[1:-1]].add(f"producer{brand}")
        for type_iri, brands in sorted(self.categories.items()):
            for name in sorted(brands, key=number):
                record = document_of(self.producer_iri(number(name)))
                self.add("taxonomy", f"<{type_iri}>", f"<{SEEALSO}>", f"<{record}>")

    # ----- publishers.json -----
    def describe_publishers(self):
        """Every publisher with its kind, size, storage and query service."""
        publishers = {"taxonomy": {"kind": "taxonomy", "known": False, "service": False}}
        for m in self.members:
            publishers[m] = {"kind": kind_of(m), "known": m in self.known, "service": None, "layout": self.layouts[m],
                             SIZE_FIELDS[kind_of(m)]: self.entity_count[m]}
        for brand in range(self.catalog.count):
            publishers[f"producer{brand}"] = {"kind": "producer", "known": False, "service": None,
                                              "products": self.catalog.sizes[brand], "layout": self.brands_layout}
        for name in self.reviewers:
            publishers[name] = {"kind": "reviewer", "known": False, "service": False}

        sizes = defaultdict(dict)
        for name, info in publishers.items():
            if info["kind"] in SERVICE_KINDS and not info["known"]:
                sizes[info["kind"]][name] = info[SIZE_FIELDS[info["kind"]]]
        services = choose_services(self.dconf.services_conf, sizes)

        port = int(self.dconf.virtuoso["first_service_port"])
        for name, info in publishers.items():
            if info["kind"] in SERVICE_KINDS:
                info["service"] = info["known"] or name in services
            info["storage"] = self.dconf.ns(name)
            info["file"] = graph_file(name, info)
            info["triples"] = len(self.data[name])
            if info["service"]:
                info["port"] = port
                info["endpoint"] = f"http://{self.dconf.public_host}:{port}/{name}/sparql"
            if info["kind"] in SERVICE_KINDS:
                port += 1   # also without a service, so that ports do not depend on who runs one
        return publishers

    def build(self):
        """Collect all triples and describe the publishers."""
        self.build_reviewers()
        self.build_members()
        self.build_reviewer_links()
        self.build_brands()
        self.build_taxonomy()
        self.build_links()
        self.build_placements()
        self.build_categories()
        self.build_storage_links()
        return self.describe_publishers()


def write(dconf, pub, publishers):
    """Write the triples and the descriptions of the publishers."""
    for old in dconf.dir("data").rglob("*.nt"):
        old.unlink()
    for name, info in publishers.items():
        Path(dconf.data_file(name, info)).write_text("".join(sorted(set(pub.data[name]), key=graph_order)))
    Path(dconf.path("placements.nq")).write_text("".join(sorted(set(pub.placements))))
    Path(dconf.path("publishers.json")).write_text(json.dumps(publishers, indent=2))

    categories = {t: sorted(brands, key=number) for t, brands in sorted(pub.categories.items())}
    Path(dconf.path("categories.json")).write_text(json.dumps(categories, indent=1))
    markets = pub.markets.describe(publishers, pub.reviewer_site, lambda t: f"{dconf.ns('taxonomy')}ProductType{t}#it")
    Path(dconf.path("markets.json")).write_text(json.dumps(markets, indent=1))
    with open(dconf.path("links.tsv"), "w", newline="") as fs:
        writer = csv.writer(fs, delimiter="\t")
        writer.writerow(["product", "publisher", "from", "peer", "to", "via"])
        writer.writerows(pub.links)


def read_links(dconf):
    """The rows of links.tsv: (product, publisher, from, peer, to, via)."""
    with open(dconf.path("links.tsv"), newline="") as fs:
        return [tuple(row) for row in csv.reader(fs, delimiter="\t")][1:]


def summarize(pub, publishers):
    """Count the publishers per kind, their triples and their links."""
    kinds = defaultdict(lambda: defaultdict(int))
    for info in publishers.values():
        counts = kinds[info["kind"]]
        counts["publishers"] += 1
        counts["known"] += info["known"]
        counts["services"] += info["service"]
        if info.get("layout"):
            counts[info["layout"]] += 1
        counts["triples"] += info["triples"]
    return {"publishers": {kind: dict(counts) for kind, counts in kinds.items()},
            "listings": sum(len(holders) for holders in pub.listings.values()), "listed_products": len(pub.listings),
            "links": Counter(row[5] for row in pub.links), "placed_triples": len(pub.placements),
            "type_brand_links": sum(len(brands) for brands in pub.categories.values()),
            "markets": pub.markets.names}


def run(dconf):
    """Write the publishers and lay out their documents. Returns a summary."""
    pub = Publishing(dconf)
    publishers = pub.build()
    write(dconf, pub, publishers)
    layout.run(dconf, publishers)
    summary = summarize(pub, publishers)
    LOGGER.info(json.dumps(summary))
    return summary

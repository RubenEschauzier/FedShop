"""Configuration, vocabulary and helpers shared by the steps of the benchmark."""
import csv
import io
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from omegaconf import OmegaConf
from pyoxigraph import RdfFormat, parse

from ..utils import fedshop_logger, load_config

LOGGER = fedshop_logger(Path(__file__).name)

BSBM = "http://www4.wiwiss.fu-berlin.de/bizer/bsbm/v01/vocabulary/"
FS = "http://fedshop.example.org/vocab#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
SEEALSO = "http://www.w3.org/2000/01/rdf-schema#seeAlso"
OWL_SAMEAS = "http://www.w3.org/2002/07/owl#sameAs"
DCTERMS_IDENTIFIER = "http://purl.org/dc/terms/identifier"
PIM_STORAGE = "http://www.w3.org/ns/pim/space#Storage"
PIM_STORAGE_OF = "http://www.w3.org/ns/pim/space#storage"   # links an agent to its storage
VOID_ENDPOINT = "http://rdfs.org/ns/void#sparqlEndpoint"
COUNTRIES = "http://downlode.org/rdf/iso-3166/countries#"

DEFAULTS = {
    "base_url": "http://localhost:3000/",
    "known": {"ratio": 0.5, "seed": 42, "members": None},
    "layout": {"shops": {"product_pages": 0.5}, "review_sites": {"product_pages": 0.5}, "brands": "per-product",
               "dataset_links": False, "max_container_entries": 1000, "seed": 42},
    "members": {"shops": 20, "review_sites": 20, "pool": 20000, "offers": 2000, "reviews": 10000,
                "reviews_per_reviewer": 20, "seed": 42},
    "brands": {"products": 200000, "count": 400, "zipf": 0.8, "min_products": 20, "type_spread": None, "seed": 42},
    "services": {"select": "largest", "brands": 0.25, "shops": 1.0, "review_sites": 1.0, "seed": 42},
    "links": {"reviews": 2, "where_to_buy": 3, "also_reviewed": 0, "brand_where_to_buy": 2, "brand_reviews": "all",
              "brand_listings": False, "seed": 42},
    "markets": {"count": 1, "countries": None, "global_brands": 0, "global_share": 0.0, "seed": 42},
    "watdiv": {"seed": 42, "today": "2026-11-16"},
    "virtuoso": {"compose_file": None, "container": "fedshop-discovery-virtuoso", "isql_port": 1112,
                 "http_port": 8891, "known_container": "fedshop-discovery-virtuoso-known",
                 "known_isql_port": 1113, "known_http_port": 8892, "first_service_port": 34300,
                 "service_port": 8893, "known_service_port": 8894,
                 "external": False, "host": "localhost", "known_host": "localhost", "wait_timeout": 600},
    "css": {"port": 3000, "config": None},
    "proxy": {"port_offset": 10000, "control_port": 3999, "sample_ms": 50},
    "workload": {"templates_dir": None, "per_template": 5, "max_candidates": 40, "max_rows": 100000, "seed": 42},
}


class DiscoveryConfig:
    """The `discovery` section of a FedShop config, with defaults filled in.

    overrides: YAML files merged over the section in order. Every step needs the same ones.
    """

    def __init__(self, configfile, overrides=()):
        self.configfile = configfile
        self.conf = load_config(configfile)
        gen = self.conf["generation"]
        section = self.conf.get("discovery")
        section = OmegaConf.create(OmegaConf.to_container(section, resolve=True) if section is not None else {})
        section = OmegaConf.to_container(OmegaConf.merge(section, *(OmegaConf.load(f) for f in overrides)), resolve=True)

        def merged(key):
            value = dict(DEFAULTS[key]) if isinstance(DEFAULTS[key], dict) else DEFAULTS[key]
            if section.get(key) is not None:
                if isinstance(value, dict):
                    value.update(dict(section[key]))
                else:
                    value = section[key]
            return value

        self.workdir = gen["workdir"]
        self.base = merged("base_url")
        self.members_conf = merged("members")
        self.known_conf = merged("known")
        self.layout_conf = merged("layout")
        if "service_share" in (section.get("brands") or {}):
            raise ValueError("brands.service_share is now services.brands (with services.select: largest)")
        self.brands_conf = merged("brands")
        self.services_conf = merged("services")
        self.links_conf = merged("links")
        self.markets_conf = merged("markets")
        self.watdiv_conf = merged("watdiv")
        self.virtuoso = merged("virtuoso")
        self.css = merged("css")
        self.proxy = merged("proxy")
        self.workload_conf = merged("workload")
        self.outdir = section.get("workdir") or f"{self.workdir}/benchmark/discovery"
        self.members_dir = f"{self.outdir}/members"
        self.discovery_dir = f"{self.workdir}/discovery"
        self.virtuoso["compose_file"] = self.virtuoso["compose_file"] or f"{self.discovery_dir}/docker/virtuoso.yml"
        self.css["config"] = self.css["config"] or f"{self.discovery_dir}/css-config.json"
        self.workload_conf["templates_dir"] = self.workload_conf["templates_dir"] or f"{self.discovery_dir}/queries"

        self.pool = int(self.members_conf["pool"])
        self.member_names = ([f"vendor{i}" for i in range(int(self.members_conf["shops"]))]
                             + [f"ratingsite{i}" for i in range(int(self.members_conf["review_sites"]))])

    @property
    def endpoint(self):
        """The endpoint with every publisher's graph, used for the analysis and the reference answers."""
        return f"http://{self.virtuoso['host']}:{self.virtuoso['http_port']}/sparql"

    @property
    def public_host(self):
        """The host of the documents and the query services."""
        return urlparse(self.base).hostname

    def internal_port(self, port):
        """The port behind the proxy for a public port."""
        return int(port) + int(self.proxy["port_offset"])

    def service_port(self, known):
        """The port that all services of a Virtuoso container share."""
        return int(self.virtuoso["known_service_port" if known else "service_port"])

    def service_name(self, info):
        """The virtual host of a publisher's service in Virtuoso."""
        return f"service-{info['port']}"

    def service_host(self, info):
        """The Host header that selects a publisher's service in Virtuoso."""
        return f"{self.service_name(info)}:{self.service_port(info['known'])}"

    def ns(self, publisher):
        """The storage root of a publisher."""
        return f"{self.base}{publisher}/"

    def path(self, *parts):
        """A file in the output directory. Creates its parent directory."""
        p = Path(self.outdir, *parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return str(p)

    def dir(self, *parts):
        """A directory in the output directory, created if needed."""
        p = Path(self.outdir, *parts).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def tool(self, *parts):
        """A file of the Node.js tools."""
        return str(Path(self.discovery_dir, "tools", *parts).resolve())

    def data_file(self, name, info):
        """The file with a publisher's triples."""
        return self.path("data", graph_file(name, info))


GROUPS = {"vendor": "shops", "ratingsite": "review-sites", "producer": "producers", "reviewer": "reviewers"}


def graph_file(name, info):
    """The path of a publisher's triples, relative to data/."""
    side = "known" if info["known"] else "discoverable"
    group = GROUPS.get(info["kind"], "")   # the taxonomy has no group
    return str(Path(side, group, f"{name}.nt"))


def graph_order(line):
    """Sort key for N-Triples lines: by subject, with its rdf:type first."""
    # rdf-dataset-fragmenter needs the type before the other triples of a resource
    s, p, _ = line.split(" ", 2)
    return s, p != f"<{RDF_TYPE}>", line


def kind_of(name):
    """The kind of a publisher: "vendor" for vendor13."""
    return re.sub(r"\d+$", "", name)


def number(name):
    """The number in a name: 13 for vendor13."""
    return int(re.sub(r"\D", "", name) or 0)


def by_kind_and_number(name):
    """Sort key for publishers."""
    return kind_of(name), number(name)


def nt(s, p, o):
    """An N-Triples line."""
    return f"{s} {p} {o} .\n"


def terms(line):
    """The subject, predicate and object of an N-Triples line."""
    return line[:-3].split(" ", 2)


def publisher_of(dconf, iri):
    """The publisher whose storage holds an IRI, or None."""
    if not iri.startswith(dconf.base):
        return None
    rest = iri[len(dconf.base):]
    return rest.split("/", 1)[0] if "/" in rest else None


def load_publishers(dconf):
    """Read publishers.json."""
    with open(dconf.path("publishers.json")) as fs:
        return json.load(fs)


def read_nquads(path):
    """Yield the distinct triples of an N-Quads file, as N-Triples terms."""
    seen = set()
    for quad in parse(path=str(path), format=RdfFormat.N_QUADS):
        triple = (str(quad.subject), str(quad.predicate), str(quad.object))
        if triple not in seen:
            seen.add(triple)
            yield triple


def sparql_csv(endpoint, query, timeout=600, host=None):
    """Run a SELECT query and return its rows as dicts. host: the Host header, if it selects the endpoint."""
    return list(csv.DictReader(io.StringIO(sparql_raw_csv(endpoint, query, timeout, host))))


def sparql_raw_csv(endpoint, query, timeout=600, host=None):
    """Run a SELECT query and return the CSV text of its answer."""
    headers = {"Accept": "text/csv", **({"Host": host} if host else {})}
    r = requests.post(endpoint, data={"query": query}, headers=headers, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"SPARQL error {r.status_code}: {r.text[:500]}")
    return r.text


def wait_for(url, timeout=300):
    """Wait until a server answers, whatever its status."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            requests.get(url, timeout=5)
            return
        except requests.RequestException:
            time.sleep(1)
    raise TimeoutError(f"{url} did not come up within {timeout} s")

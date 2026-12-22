"""Group the entities of each publisher into documents, by rewriting their IRIs.

An entity is described in the document of its IRI, so its IRI decides where it goes. Every output is rewritten
the same way: the triples, placements.nq, links.tsv, categories.json and markets.json.
"""
import csv
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from . import fragmenter
from .common import BSBM, DCTERMS_IDENTIFIER, LOGGER, graph_order
from .fragmenter import escape_regex

# Layouts of shops and review sites
PER_RESOURCE = "per-resource"     # a document per offer or review
PRODUCT_PAGES = "product-pages"   # a page per product, with its offers or reviews
BY_DAY = "by-day"                 # a document per review date
# Layouts of brands
PER_PRODUCT = "per-product"
BY_MONTH = "by-month"             # a document per publish month

# The container for each kind of document
CONTAINERS = {"Product": "products", "Offer": "offers", "Review": "reviews", "ProductType": "types",
              "ProductFeature": "features"}
ROOT_DOCUMENT = re.compile(r"^([A-Za-z]+)(\d+)$")
REVIEW_DAY = re.compile(r"^reviews/\d{4}-\d\d-\d\d$")
QUAD = re.compile(r"^(.*) <([^>]*)> \.$")

# Graphs and predicate that keep the inputs of the container run apart
PUBLISHER_GRAPH = "urn:fedshop:publisher:"
MAP_GRAPH = "urn:fedshop:map"
MAP_PREDICATE = "urn:fedshop:original"
OUTPUT = "urn:fedshop:layout"


def run(dconf, publishers):
    """Lay out the product pages, then move the documents into containers."""
    shutil.rmtree(dconf.dir("layout"))
    build_product_pages(dconf, publishers)
    place_in_containers(dconf, publishers)


def write_triples(dconf, name, info, lines, expected):
    """Replace a publisher's triples, checking that none got lost."""
    if len(lines) != expected:
        raise RuntimeError(f"Layout of {name}: {len(lines)} triples instead of {expected}")
    Path(dconf.data_file(name, info)).write_text("".join(sorted(lines, key=graph_order)))


# ----- product pages -----
def move_to_page(type_name, link):
    """A transformer that moves each resource of a type into the document it links to."""
    return {
        "@type": "QuadTransformerRemapResourceIdentifier",
        "newIdentifierSeparator": "#",
        "typeRegex": f"^{escape_regex(BSBM)}{type_name}$",
        "identifierPredicateRegex": f"^{escape_regex(DCTERMS_IDENTIFIER)}$",
        "targetPredicateRegex": f"^{escape_regex(BSBM)}{link}$",
    }


def build_product_pages(dconf, publishers):
    """Move offers and reviews into the page of their product, for the publishers with that layout."""
    pages = [n for n, info in publishers.items() if info.get("layout") == PRODUCT_PAGES]
    if not pages:
        return
    # Reviewers link to reviews. They come last, as a link is only rewritten after its review has been read.
    names = pages + [n for n, info in publishers.items() if info["kind"] == "reviewer"]
    texts = {n: Path(dconf.data_file(n, publishers[n])).read_text() for n in names}
    work = dconf.dir("layout")
    input_file = work / "input.nt"
    input_file.write_text("".join(texts[n] for n in names))
    out_dir = work / "out"

    LOGGER.info(f"Laying out {len(pages)} shops and review sites as product pages with rdf-dataset-fragmenter...")
    fragmenter.run(
        dconf, work / "config.json",
        source=fragmenter.file_source(input_file),
        transformers=[move_to_page("Offer", "product"), move_to_page("Review", "reviewFor")],
        strategy={"@type": "FragmentationStrategySubject"},
        extension=".nt",
        iri_to_path={f"^{escape_regex(dconf.base)}([^/]+)/.*$": f"{out_dir}/$1"})   # one file per publisher
    for n in names:
        lines = set(Path(out_dir, f"{n}.nt").read_text().splitlines(keepends=True))
        write_triples(dconf, n, publishers[n], lines, texts[n].count("\n"))


# ----- containers -----
def largest_counts(dconf, publishers):
    """The most documents that any publisher has of each kind, and the most review days of any review site."""
    most, days = Counter(), 0
    for name, info in publishers.items():
        root = info["storage"]
        documents = set()
        with open(dconf.data_file(name, info)) as fs:
            for line in fs:
                subject = line.split(" ", 1)[0][1:-1]
                if subject.startswith(root):
                    documents.add(subject.split("#", 1)[0][len(root):])
        kinds = Counter(m.group(1) for m in map(ROOT_DOCUMENT.match, documents) if m and m.group(1) in CONTAINERS)
        for kind, n in kinds.items():
            most[kind] = max(most[kind], n)
        days = max(days, sum(1 for d in documents if REVIEW_DAY.match(d)))
    return most, days


def container_transformers(dconf, most, days, cap):
    """Transformers that move documents into containers with at most cap entries."""
    base = escape_regex(dconf.base)
    transformers = []
    for kind, n in sorted(most.items()):
        container = CONTAINERS[kind]
        buckets = -(-n // cap)   # rounded up
        if buckets <= 1:
            # vendor7/Offer5 -> vendor7/offers/Offer5
            transformers.append({
                "@type": "QuadTransformerReplaceIri",
                "searchRegex": f"^({base}[^/]+/)({kind}\\d+)(?=#|$)",
                "replacementString": f"$1{container}/$2",
            })
        else:
            # taxonomy/ProductFeature10001 -> taxonomy/features/7/ProductFeature10001
            # The transformer picks the bucket by the first group, so the lookahead captures the number first
            transformers.append({
                "@type": "QuadTransformerDistributeIri",
                "searchRegex": f"^(?={base}[^/]+/{kind}(\\d+)(?:#|$))({base}[^/]+/){kind}(?=\\d)",
                "replacementStrings": [f"$2{container}/{i}/{kind}" for i in range(buckets)],
            })
    if days > cap:
        # reviews/2007-03-05 -> reviews/2007/2007-03-05
        transformers.append({
            "@type": "QuadTransformerReplaceIri",
            "searchRegex": f"^({base}[^/]+/reviews/)(\\d{{4}})-",
            "replacementString": "$1$2/$2-",
        })
    return transformers


def iris_outside_rdf(dconf):
    """The IRIs in links.tsv, categories.json and markets.json."""
    iris = set()
    with open(dconf.path("links.tsv"), newline="") as fs:
        for row in csv.reader(fs, delimiter="\t"):
            iris.update(cell for cell in row if cell.startswith(dconf.base))
    iris.update(json.loads(Path(dconf.path("categories.json")).read_text()))
    iris.update(json.loads(Path(dconf.path("markets.json")).read_text()).get("types", {}))
    return sorted(iris)


def write_container_input(dconf, publishers, placements, path):
    """Write everything to rewrite as one N-Quads file. Returns the number of triples per publisher."""
    counts = {}
    with open(path, "w") as out:
        for name, info in publishers.items():
            with open(dconf.data_file(name, info)) as fs:
                lines = fs.readlines()
            counts[name] = len(lines)
            out.writelines(f"{line[:-3]} <{PUBLISHER_GRAPH}{name}> .\n" for line in lines)
        out.writelines(placements)
        # The literal keeps the original, as the fragmenter only rewrites IRIs
        out.writelines(f'<{iri}> <{MAP_PREDICATE}> "{iri}" <{MAP_GRAPH}> .\n' for iri in iris_outside_rdf(dconf))
    return counts


def read_container_output(path):
    """Split the rewritten quads into the publishers' triples, the placements and the new IRI of each old one."""
    triples, placements, new_iris = defaultdict(set), set(), {}
    with open(path) as fs:
        for line in fs:
            match = QUAD.match(line.rstrip("\n"))
            if not match:
                raise RuntimeError(f"Layout of containers: unexpected line {line!r}")
            triple, graph = match.groups()
            if graph.startswith(PUBLISHER_GRAPH):
                triples[graph[len(PUBLISHER_GRAPH):]].add(f"{triple} .\n")
            elif graph == MAP_GRAPH:
                new, _, literal = triple.split(" ", 2)
                new_iris[json.loads(literal)] = new[1:-1]
            else:
                placements.add(line)
    return triples, placements, new_iris


def place_in_containers(dconf, publishers):
    """Move the documents directly under the storage roots into containers."""
    # A root that lists thousands of documents blocks the Solid server for seconds
    cap = int(dconf.layout_conf.get("max_container_entries", 1000))
    most, days = largest_counts(dconf, publishers)
    transformers = container_transformers(dconf, most, days, cap)
    if not transformers:
        return
    work = dconf.dir("layout", "containers")
    input_file, out_dir = work / "input.nq", work / "out"
    with open(dconf.path("placements.nq")) as fs:
        placements = fs.readlines()
    counts = write_container_input(dconf, publishers, placements, input_file)

    LOGGER.info(f"Laying out containers with rdf-dataset-fragmenter: {json.dumps(dict(most))} documents at most per "
                f"kind under a storage root, {days} review days, cap {cap}...")
    fragmenter.run(
        dconf, work / "config.json",
        source=fragmenter.file_source(input_file),
        transformers=transformers,
        strategy={"@type": "FragmentationConstant", "path": OUTPUT},
        extension=".nq",
        iri_to_path={f"^{OUTPUT}$": f"{out_dir}/all"})

    triples, placed, new_iris = read_container_output(out_dir / "all.nq")
    for name, info in publishers.items():
        write_triples(dconf, name, info, triples[name], counts[name])
    if len(placed) != len(set(placements)):
        raise RuntimeError(f"Layout of containers: {len(placed)} placements instead of {len(set(placements))}")
    Path(dconf.path("placements.nq")).write_text("".join(sorted(placed)))
    rewrite_outside_rdf(dconf, new_iris)


def rewrite_outside_rdf(dconf, new_iris):
    """Put the new IRIs in links.tsv, categories.json and markets.json."""
    links = dconf.path("links.tsv")
    with open(links, newline="") as fs:
        rows = [[new_iris.get(cell, cell) for cell in row] for row in csv.reader(fs, delimiter="\t")]
    with open(links, "w", newline="") as fs:
        csv.writer(fs, delimiter="\t").writerows(rows)

    path = Path(dconf.path("categories.json"))
    categories = json.loads(path.read_text())
    path.write_text(json.dumps({new_iris.get(t, t): brands for t, brands in categories.items()}, indent=1))

    path = Path(dconf.path("markets.json"))
    markets = json.loads(path.read_text())
    markets["types"] = {new_iris.get(t, t): names for t, names in markets.get("types", {}).items()}
    path.write_text(json.dumps(markets, indent=1))

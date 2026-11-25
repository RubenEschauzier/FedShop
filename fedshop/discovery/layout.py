"""How publishers group their entities into documents (publishers.json's `layout`).

Every layout is a matter of IRIs: an entity's IRI is its document plus a fragment, so the subject
fragmentation (fragment.py) puts it in that document and its IRI resolves there.

A shop or review site publishes one of three layouts:

- `per-resource`: a document per offer or review (<base>vendor0/Offer5#it), next to its listings;
- `product-pages`: a page per product with its offers or reviews in it, as web shops publish product
  pages. An offer is <listing document>#Offer5 (<base>vendor0/Product125#Offer5).
- `by-day` (review sites): a document per review date, as SolidBench groups messages per day. A review
  is <base>ratingsite0/reviews/2007-03-05#Review9. Its IRI is minted with the others (publishing.py).

A brand publishes `per-product` (<base>producer0/Product7#it) or `by-month`: a document per publish
month of its products (<base>producer0/products/2005-06#Product7), also minted in publishing.py.

Product pages are rewritten by rdf-dataset-fragmenter's
QuadTransformerRemapResourceIdentifier from the offer's dcterms:identifier and its bsbm:product (a
review: bsbm:reviewFor). It rewrites the graph files themselves, so the services, the workload and the
reference answers use the IRIs the documents use.

- Reviewers' profiles name reviews (foaf:made), and the transformer only rewrites a reference once it
  has seen the review, so the input is one file: the product-page publishers first, then the reviewers.
  (A composite source reads its files interleaved.)
- The transformer recognises a resource by its rdf:type, which must be the resource's first triple:
  graph files are written in graph_order.
- Rewriting is idempotent: an offer that already is <listing document>#Offer5 keeps its IRI.

Containers (`layout.max_container_entries`, since 2026-11-25): a storage root lists only the publisher's
record (<base>vendor7/Vendor7), the taxonomy's countries, and containers. Every other document directly
under a root moves into a container for its kind: products/, offers/, reviews/, and the taxonomy's types/
and features/ (<base>vendor7/products/Product42#Offer5, <base>taxonomy/types/ProductType142#it). A kind of
which some publisher has more documents than the cap is spread over numbered sub-containers by the
document's number (<base>taxonomy/features/7/ProductFeature10001#it: 10001 mod 18 buckets), and review
days are nested by year (<base>ratingsite6/reviews/2007/2007-03-05#Review9) if some site has more days than
the cap. Before, the taxonomy's root listed its 18,008 documents in 16.6 MB, which kept the Solid server's
event loop blocked for seconds whenever an engine read it (see the README).

These IRIs are rewritten by rdf-dataset-fragmenter as well, in a second run over every publisher's graph
file, placements.nq, and the IRIs of links.tsv, categories.json and markets.json, so all of them, the
services, the workload and the reference answers use the IRIs the documents use.
"""
import csv
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from .common import BSBM, DCTERMS_IDENTIFIER, LOGGER, graph_order
from .fragment import escape_regex

PER_RESOURCE = "per-resource"
PRODUCT_PAGES = "product-pages"
BY_DAY = "by-day"
PER_PRODUCT = "per-product"
BY_MONTH = "by-month"

# The container each kind of document directly under a storage root moves into
CONTAINERS = {"Product": "products", "Offer": "offers", "Review": "reviews", "ProductType": "types",
              "ProductFeature": "features"}
ROOT_DOCUMENT = re.compile(r"^([A-Za-z]+)(\d+)$")
REVIEW_DAY = re.compile(r"^reviews/\d{4}-\d\d-\d\d$")
# Graphs that carry each triple's publisher, and the IRIs of the non-RDF outputs, through the second run
PUBLISHER_GRAPH = "urn:fedshop:publisher:"
MAP_GRAPH = "urn:fedshop:map"
MAP_PREDICATE = "urn:fedshop:original"
QUAD = re.compile(r"^(.*) <([^>]*)> \.$")


def remap(type_name, target):
    """Rewrite each resource of a BSBM type to <document of its target>#<identifier>."""
    return {
        "@type": "QuadTransformerRemapResourceIdentifier",
        "newIdentifierSeparator": "#",
        "typeRegex": f"^{escape_regex(BSBM)}{type_name}$",
        "identifierPredicateRegex": f"^{escape_regex(DCTERMS_IDENTIFIER)}$",
        "targetPredicateRegex": f"^{escape_regex(BSBM)}{target}$",
    }


def config(dconf, input_file, out_dir):
    """Rewrite the IRIs and write every publisher's triples back to one file per publisher."""
    return {
        "@context": "https://linkedsoftwaredependencies.org/bundles/npm/rdf-dataset-fragmenter/^2.0.0/components/context.jsonld",
        "@id": "urn:rdf-dataset-fragmenter:default",
        "@type": "Fragmenter",
        "quadSource": {"@type": "QuadSourceFile", "filePath": str(input_file)},
        "transformers": [remap("Offer", "product"), remap("Review", "reviewFor")],
        "fragmentationStrategy": {"@type": "FragmentationStrategySubject"},
        "quadSink": {
            "@type": "QuadSinkFile",
            "log": False,
            "outputFormat": "application/n-quads",
            "fileExtension": ".nt",
            "iriToPath": {f"^{escape_regex(dconf.base)}([^/]+)/.*$": f"{out_dir}/$1"},
        },
    }


def run(dconf, publishers):
    """Lay out the documents: product pages, then containers."""
    shutil.rmtree(dconf.dir("layout"))
    pages = product_pages(dconf, publishers)
    place_in_containers(dconf, publishers)
    return pages


def product_pages(dconf, publishers):
    """Rewrite the IRIs of the product-page publishers' offers and reviews (and the reviewers'
    references to them) in their graph files."""
    pages = [n for n, info in publishers.items() if info.get("layout") == PRODUCT_PAGES]
    work = dconf.dir("layout")
    if not pages:
        return 0
    names = pages + [n for n, info in publishers.items() if info["kind"] == "reviewer"]
    files = {n: Path(dconf.data_file(n, publishers[n])) for n in names}
    texts = {n: files[n].read_text() for n in names}
    input_file = work / "input.nt"
    input_file.write_text("".join(texts[n] for n in names))
    out_dir = work / "out"
    configfile = work / "config.json"
    configfile.write_text(json.dumps(config(dconf, input_file, out_dir), indent=2))
    LOGGER.info(f"Laying out {len(pages)} shops and review sites as product pages with rdf-dataset-fragmenter...")
    subprocess.run(["node", dconf.tool("fragmenter", "node_modules", "rdf-dataset-fragmenter", "bin", "runner.js"),
                    str(configfile)], check=True)
    for n in names:
        lines = set(Path(out_dir, f"{n}.nt").read_text().splitlines(keepends=True))
        before = texts[n].count("\n")
        if len(lines) != before:
            raise RuntimeError(f"Layout of {n}: {len(lines)} triples instead of {before}")
        files[n].write_text("".join(sorted(lines, key=graph_order)))
    return len(pages)


def root_documents(dconf, publishers):
    """Per kind of document directly under a storage root, the most documents any publisher has of it, and
    the most review days any review site has."""
    most, days = Counter(), 0
    for name, info in publishers.items():
        ns = info["storage"]
        documents = set()
        with open(dconf.data_file(name, info)) as fs:
            for line in fs:
                subject = line.split(" ", 1)[0][1:-1]
                if subject.startswith(ns):
                    documents.add(subject.split("#", 1)[0][len(ns):])
        kinds = Counter(m.group(1) for m in map(ROOT_DOCUMENT.match, documents) if m and m.group(1) in CONTAINERS)
        for kind, n in kinds.items():
            most[kind] = max(most[kind], n)
        days = max(days, sum(1 for d in documents if REVIEW_DAY.match(d)))
    return most, days


def container_transformers(dconf, most, days, cap):
    """rdf-dataset-fragmenter transformers that move the documents directly under a storage root into
    containers (see the module's docstring)."""
    base = escape_regex(dconf.base)
    transformers = []
    for kind, n in sorted(most.items()):
        container = CONTAINERS[kind]
        buckets = -(-n // cap)
        if buckets <= 1:
            transformers.append({
                "@type": "QuadTransformerReplaceIri",
                "searchRegex": f"^({base}[^/]+/)({kind}\\d+)(?=#|$)",
                "replacementString": f"$1{container}/$2",
            })
        else:
            # The number is the first group (in the lookahead), as the transformer picks a bucket by it
            transformers.append({
                "@type": "QuadTransformerDistributeIri",
                "searchRegex": f"^(?={base}[^/]+/{kind}(\\d+)(?:#|$))({base}[^/]+/){kind}(?=\\d)",
                "replacementStrings": [f"$2{container}/{i}/{kind}" for i in range(buckets)],
            })
    if days > cap:
        transformers.append({
            "@type": "QuadTransformerReplaceIri",
            "searchRegex": f"^({base}[^/]+/reviews/)(\\d{{4}})-",
            "replacementString": "$1$2/$2-",
        })
    return transformers


def mapped_iris(dconf):
    """The IRIs of the outputs that are not RDF: links.tsv, categories.json and markets.json's types."""
    iris = set()
    with open(dconf.path("links.tsv"), newline="") as fs:
        for row in csv.reader(fs, delimiter="\t"):
            iris.update(cell for cell in row if cell.startswith(dconf.base))
    iris.update(json.loads(Path(dconf.path("categories.json")).read_text()))
    iris.update(json.loads(Path(dconf.path("markets.json")).read_text()).get("types", {}))
    return sorted(iris)


def place_in_containers(dconf, publishers):
    """Move the documents directly under the storage roots into containers, rewriting every IRI with
    rdf-dataset-fragmenter: every publisher's graph file, placements.nq, and the IRIs of links.tsv,
    categories.json and markets.json. Returns how many transformers it applied."""
    cap = int(dconf.layout_conf.get("max_container_entries", 1000))
    most, days = root_documents(dconf, publishers)
    transformers = container_transformers(dconf, most, days, cap)
    if not transformers:
        return 0
    work = dconf.dir("layout", "containers")
    # One input: each publisher's triples in a graph naming it, the placements in the graph of the document
    # they are placed in, and every IRI of the other outputs as a triple keeping the original in a literal
    input_file = work / "input.nq"
    counts = {}
    with open(input_file, "w") as out:
        for name, info in publishers.items():
            with open(dconf.data_file(name, info)) as fs:
                lines = fs.readlines()
            counts[name] = len(lines)
            out.writelines(f"{line[:-3]} <{PUBLISHER_GRAPH}{name}> .\n" for line in lines)
        with open(dconf.path("placements.nq")) as fs:
            placements = fs.readlines()
        out.writelines(placements)
        out.writelines(f'<{iri}> <{MAP_PREDICATE}> "{iri}" <{MAP_GRAPH}> .\n' for iri in mapped_iris(dconf))
    out_dir = work / "out"
    configfile = work / "config.json"
    configfile.write_text(json.dumps({
        "@context": "https://linkedsoftwaredependencies.org/bundles/npm/rdf-dataset-fragmenter/^2.0.0/components/context.jsonld",
        "@id": "urn:rdf-dataset-fragmenter:default",
        "@type": "Fragmenter",
        "quadSource": {"@type": "QuadSourceFile", "filePath": str(input_file)},
        "transformers": transformers,
        "fragmentationStrategy": {"@type": "FragmentationConstant", "path": "urn:fedshop:layout"},
        "quadSink": {
            "@type": "QuadSinkFile",
            "log": False,
            "outputFormat": "application/n-quads",
            "fileExtension": ".nq",
            "iriToPath": {"^urn:fedshop:layout$": f"{out_dir}/all"},
        },
    }, indent=2))
    LOGGER.info(f"Laying out containers with rdf-dataset-fragmenter: {json.dumps(dict(most))} documents at most per "
                f"kind under a storage root, {days} review days, cap {cap}...")
    subprocess.run(["node", dconf.tool("fragmenter", "node_modules", "rdf-dataset-fragmenter", "bin", "runner.js"),
                    str(configfile)], check=True)

    graphs, placed, mapping = defaultdict(set), set(), {}
    with open(out_dir / "all.nq") as fs:
        for line in fs:
            match = QUAD.match(line.rstrip("\n"))
            if not match:
                raise RuntimeError(f"Layout of containers: unexpected line {line!r}")
            triple, graph = match.group(1), match.group(2)
            if graph.startswith(PUBLISHER_GRAPH):
                graphs[graph[len(PUBLISHER_GRAPH):]].add(f"{triple} .\n")
            elif graph == MAP_GRAPH:
                new, _, literal = triple.split(" ", 2)
                mapping[json.loads(literal)] = new[1:-1]
            else:
                placed.add(line)
    for name, info in publishers.items():
        if len(graphs[name]) != counts[name]:
            raise RuntimeError(f"Layout of containers, {name}: {len(graphs[name])} triples instead of {counts[name]}")
        Path(dconf.data_file(name, info)).write_text("".join(sorted(graphs[name], key=graph_order)))
    if len(placed) != len(set(placements)):
        raise RuntimeError(f"Layout of containers: {len(placed)} placements instead of {len(set(placements))}")
    Path(dconf.path("placements.nq")).write_text("".join(sorted(placed)))
    rewrite_outputs(dconf, mapping)
    return len(transformers)


def rewrite_outputs(dconf, mapping):
    """Rewrite the IRIs of links.tsv, categories.json and markets.json as the fragmenter rewrote them."""
    iri = lambda value: mapping.get(value, value)
    path = dconf.path("links.tsv")
    with open(path, newline="") as fs:
        rows = [[iri(cell) for cell in row] for row in csv.reader(fs, delimiter="\t")]
    with open(path, "w", newline="") as fs:
        csv.writer(fs, delimiter="\t").writerows(rows)
    path = Path(dconf.path("categories.json"))
    path.write_text(json.dumps({iri(t): b for t, b in json.loads(path.read_text()).items()}, indent=1))
    path = Path(dconf.path("markets.json"))
    markets = json.loads(path.read_text())
    markets["types"] = {iri(t): m for t, m in markets.get("types", {}).items()}
    path.write_text(json.dumps(markets, indent=1))

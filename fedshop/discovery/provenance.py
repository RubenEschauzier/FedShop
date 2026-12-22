"""Find which publishers supply each answer of a query, and whether an engine can discover them by following links."""
import json
import re
from collections import defaultdict
from pathlib import Path

from rdflib.plugins.sparql.algebra import translateQuery, traverse
from rdflib.plugins.sparql.parser import parseQuery

from .common import FS, sparql_csv

TERM = re.compile(r'<[^>]*>|"(?:[^"\\]|\\.)*"(?:\^\^<[^>]*>|\^\^\S+|@[\w-]+)?|\S+')
PREFIX = re.compile(r"PREFIX\s+(\w*):\s*<([^>]*)>", re.I)
SELECT = re.compile(r"SELECT\s+(?:DISTINCT\s+|REDUCED\s+)?(.*?)\s+WHERE", re.S | re.I)
SERVICE_OPEN = re.compile(r"^SERVICE\s*<([^>]+)>\s*\{$", re.I)
OPTIONAL_LINE = re.compile(r"^OPTIONAL\s*\{\s*(.+?)\s*\.?\s*\}\s*$", re.I)
NO_PATTERN = re.compile(r"^\s*(PREFIX|SELECT|WHERE|FILTER|ORDER|LIMIT|OFFSET|#|\}|\{|UNION)", re.I)
MODIFIERS = re.compile(r"^\s*(ORDER\s+BY|LIMIT|OFFSET).*$", re.M | re.I)


# ----- rewriting -----
def expand(term, prefixes):
    """Write a prefixed name as a full IRI. Other terms stay as they are."""
    if term[0] in '<?"' or term[0].isdigit():
        return term
    prefix, colon, local = term.partition(":")
    return f"<{prefixes[prefix]}{local}>" if colon and prefix in prefixes else term


def pattern_terms(text, prefixes):
    """The terms of a line with a triple pattern."""
    return tuple(expand(t, prefixes) for t in TERM.findall(text.strip().rstrip(".").strip()))


def is_pattern(line):
    """Whether a stripped line is a triple pattern."""
    return bool(line) and line.endswith(".") and not NO_PATTERN.match(line) and len(TERM.findall(line.rstrip("."))) == 3


def count_patterns(query):
    """The number of triple patterns according to a SPARQL parser."""
    count = 0

    def visit(node):
        nonlocal count
        if getattr(node, "name", None) == "BGP":
            count += len(node.triples)

    # rdflib does not translate the patterns in a SERVICE clause
    query = re.sub(r"SERVICE\s*<", "GRAPH <", query, flags=re.I)
    traverse(translateQuery(parseQuery(query)).algebra, visitPre=visit)
    return count


def service_endpoints(query):
    """The endpoints in the query's SERVICE clauses."""
    return list(dict.fromkeys(re.findall(r"SERVICE\s*<([^>]+)>", query, re.I)))


def rewrite(query, services):
    """Rewrite a query to also return the graph that supplies each triple pattern.

    Pattern i becomes GRAPH ?gi { ... }. The query needs one triple pattern per line. services maps endpoints to
    graphs. Returns the rewritten query, its projected variables and its patterns.
    """
    prefixes = dict(PREFIX.findall(query))
    patterns, out = [], []
    groups = []   # for each open group, the graph of its SERVICE clause or None

    def wrap(text):
        terms = pattern_terms(text, prefixes)
        if len(terms) != 3:
            raise ValueError(f"Cannot parse triple pattern: {text!r}")
        patterns.append(terms)
        graph = f"?g{len(patterns)}"
        block = f"GRAPH {graph} {{ {' '.join(terms)} . }}"
        service_graph = next((g for g in reversed(groups) if g), None)
        return f"{{ {block} FILTER ({graph} = <{service_graph}>) }}" if service_graph else block

    for line in query.splitlines():
        stripped = line.strip()
        service = SERVICE_OPEN.match(stripped)
        optional = OPTIONAL_LINE.match(stripped)
        if service:
            if service.group(1) not in services:
                raise ValueError(f"SERVICE <{service.group(1)}> is not a publisher's endpoint")
            groups.append(services[service.group(1)])
            out.append("{")
        elif optional:
            out.append(f"OPTIONAL {{ {wrap(optional.group(1))} }}")
        elif stripped.endswith("{"):
            if stripped.startswith("}"):   # } UNION {
                groups.pop()
            groups.append(None)
            out.append(line)
        elif stripped.startswith("}"):
            groups.pop()
            out.append(line)
        elif is_pattern(stripped):
            out.append(wrap(stripped))
        else:
            out.append(line)

    expected = count_patterns(query)
    if expected != len(patterns):
        raise ValueError(f"Rewrote {len(patterns)} triple patterns but the query has {expected}")

    rewritten = "\n".join(out)
    projection = [v.lstrip("?") for v in SELECT.search(rewritten).group(1).split()]
    rewritten = SELECT.sub("SELECT DISTINCT * WHERE", rewritten, count=1)
    return MODIFIERS.sub("", rewritten), projection, patterns


def derivations(endpoint, query, max_rows, services):
    """Every way to derive an answer, with the graph of each pattern. Returns (projection, patterns, rows)."""
    rewritten, projection, patterns = rewrite(query, services)
    rows = sparql_csv(endpoint, rewritten + f"\nLIMIT {max_rows + 1}")
    if len(rows) > max_rows:
        raise OverflowError(f"more than {max_rows} derivations")
    return projection, patterns, rows


# ----- reachability -----
class Solution:
    """What the derivations of one answer have in common."""

    def __init__(self):
        self.known_only = False        # some derivation only uses known publishers
        self.mixed = False             # some derivation combines known and discovered publishers
        self.reachable = False         # some derivation only uses publishers that an engine can reach
        self.reachable_mixed = False   # some derivation is both
        self.needed = None             # the discovered publishers of the derivation with the fewest

    def add(self, known, discovered, reachable):
        """Add a derivation, given the publishers it uses."""
        mixed = bool(known and discovered)
        self.known_only |= not discovered
        self.mixed |= mixed
        self.reachable |= reachable
        self.reachable_mixed |= reachable and mixed
        if self.needed is None or len(discovered) < len(self.needed):
            self.needed = discovered


def categorize(solutions):
    """How the answers of a query combine known and discovered publishers."""
    if not solutions:
        return "empty"
    if all(s.known_only for s in solutions):
        return "known-only"
    if any(s.mixed for s in solutions):
        return "hybrid-join"
    if any(s.known_only for s in solutions):
        return "hybrid-union"
    return "discovery-only"


class Analyzer:
    """Analyses the answers of queries. Publishers are identified by their storage root."""

    def __init__(self, dconf, publishers, links):
        self.base = dconf.base
        self.storages = {n: info["storage"] for n, info in publishers.items()}
        self.reviewers = {info["storage"] for info in publishers.values() if info["kind"] == "reviewer"}
        self.brands = {info["storage"] for info in publishers.values() if info["kind"] == "producer"}
        self.lookup_only = {info["storage"] for info in publishers.values() if not info["service"]}
        # Link type -> product -> publisher -> publishers it links to
        self.links = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
        self.holders = defaultdict(set)   # product -> its brand and the publishers with a listing
        for product, publisher, _, peer, _, via in links:
            self.links[via][product][self.storages[publisher]].add(self.storages[peer])
            self.holders[product] |= {self.storages[publisher], self.storages[peer]}
        categories = json.loads(Path(dconf.path("categories.json")).read_text())
        self.type_brands = {t: {self.storages[b] for b in brands} for t, brands in categories.items()}
        markets = json.loads(Path(dconf.path("markets.json")).read_text())
        self.market = {self.storages[n]: market for n, market in markets["publishers"].items()}

    def storage_of(self, iri):
        """The storage root that holds an IRI, or None."""
        if not iri.startswith(self.base):
            return None
        name, slash, _ = iri[len(self.base):].partition("/")
        return f"{self.base}{name}/" if slash else None

    def follow_links(self, product, reached, link_types):
        """The new publishers with a listing of a product, found through links from the reached ones."""
        graphs = [self.links[via][product] for via in link_types if product in self.links[via]]
        if not graphs:
            return set()
        found = self.holders[product] & reached
        frontier = found
        while frontier:
            frontier = set().union(*(graph.get(o, ()) for graph in graphs for o in frontier)) - found
            found = found | frontier
        return found - reached

    def reach(self, patterns, row, known):
        """The publishers an engine reaches while it derives an answer, and in how many rounds."""
        constants = {t[1:-1] for pattern in patterns for t in pattern if t.startswith("<")}
        link_types = ["seeAlso"]
        if any(p == f"<{FS}listingOf>" for _, p, _ in patterns):
            link_types.append("listingOf")   # engines only follow these triples if they match a pattern
        reached = known | set(filter(None, map(self.storage_of, constants)))
        reached = reached.union(*(self.type_brands.get(c, ()) for c in constants))
        rounds = 1
        while True:
            # The IRIs in the triples of the reached publishers lead to the next ones
            iris = set(constants)
            for i, pattern in enumerate(patterns, start=1):
                if row.get(f"g{i}") in reached:
                    iris |= {row.get(t[1:]) for t in pattern if t.startswith("?")}
            new = set()
            for iri in filter(None, iris):
                storage = self.storage_of(iri)
                if storage:
                    new.add(storage)
                new |= self.follow_links(iri, reached | new, link_types)
            new -= reached
            if not new:
                return reached, rounds
            reached |= new
            rounds += 1

    def names(self, storages):
        """The sorted names of publishers."""
        return sorted(s[len(self.base):].rstrip("/") for s in storages)

    def analyse(self, projection, patterns, rows, known):
        """Analyse the derivations of a query that names the known publishers.

        Returns the record for analysis.json and the set of reachable answers.
        """
        known = set(known)
        solutions = defaultdict(Solution)
        in_answer, reached_any, max_rounds = set(), set(), 0
        for row in rows:
            graphs = {row[f"g{i}"] for i in range(1, len(patterns) + 1) if row.get(f"g{i}")}
            in_answer |= graphs
            reached, rounds = self.reach(patterns, row, known)
            is_reachable = graphs <= reached
            if is_reachable:
                reached_any |= reached - known
                max_rounds = max(max_rounds, rounds)
            answer = tuple(row.get(v, "") for v in projection)
            solutions[answer].add(graphs & known, graphs - known, is_reachable)

        total = len(solutions)
        needing_discovery = [s for s in solutions.values() if not s.known_only]
        needed = set().union(*(s.needed for s in needing_discovery))
        reachable = sum(s.reachable for s in solutions.values())
        markets = sorted({self.market[s] for s in in_answer if s in self.market})
        record = {
            "category": categorize(solutions.values()),
            "solutions": total,
            "derivations": len(rows),
            "known_only_solutions": total - len(needing_discovery),
            "solutions_needing_discovery": len(needing_discovery),
            "solutions_needing_reviewers": sum(bool(s.needed & self.reviewers) for s in needing_discovery),
            "solutions_needing_lookup_only": sum(bool(s.needed & self.lookup_only) for s in needing_discovery),
            "mixed_solutions": sum(s.mixed for s in solutions.values()),
            "discoverable_solutions": reachable,
            "reachable_share": round(reachable / total, 3) if total else 0,
            "reachable_needing_discovery": sum(s.reachable for s in needing_discovery),
            "reachable_mixed": sum(s.reachable_mixed for s in needing_discovery),
            "storages_in_answer": self.names(in_answer),
            "known": self.names(known),
            "discovered_in_answer": len(in_answer - known),
            "storages_needed": self.names(needed),
            "brands_needed": len(needed & self.brands),
            "lookup_only_needed": len(needed & self.lookup_only),
            "storages_reached_best_case": len(reached_any),
            "link_rounds": max_rounds,
            "markets_in_answer": markets,
            "markets_touched": len(set(markets) - {"global"}),
        }
        return record, {answer for answer, s in solutions.items() if s.reachable}

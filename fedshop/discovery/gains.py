"""Measure how much smaller an answer gets when a query service joins several triple patterns itself."""
import re
from collections import defaultdict

from .common import sparql_csv
from .provenance import OPTIONAL_LINE, is_pattern

FILTER = re.compile(r"FILTER\s*\(.*\)\s*$|FILTER\s+regex\(.*\)\s*$", re.M | re.I)
OPTIONAL_OPEN = re.compile(r"^OPTIONAL\s*\{\s*$", re.I)
UNION = re.compile(r"^\}\s*UNION\s*\{$", re.I)


def variables(text):
    """The variables in a piece of a query."""
    return set(re.findall(r"\?\w+", text))


def optional_patterns(query):
    """Whether each triple pattern of a query is optional, in order."""
    result = []
    groups = []   # for each open group, whether it is an OPTIONAL
    body = query[re.search(r"SELECT\s.*?\sWHERE", query, re.S | re.I).end():]
    for line in map(str.strip, body.splitlines()):
        if OPTIONAL_LINE.match(line):
            result.append(True)
        elif UNION.match(line):
            continue
        elif line.endswith("{"):
            groups.append(bool(OPTIONAL_OPEN.match(line)))
        elif line.startswith("}"):
            groups.pop()
        elif is_pattern(line):
            result.append(any(groups))
    return result


def service_subqueries(patterns_required, rows, services):
    """For each service, the sets of patterns that it supplies together in some derivation."""
    subqueries = defaultdict(set)
    for row in rows:
        by_service = defaultdict(list)
        for i in patterns_required:
            if row.get(f"g{i}") in services:
                by_service[row[f"g{i}"]].append(i)
        for graph, indexes in by_service.items():
            if len(indexes) >= 2:
                subqueries[graph].add(tuple(indexes))
    return subqueries


def measure(dconf, publishers, query, patterns, rows, known, per_service=3):
    """The gain of joining patterns at each service, for its largest sub-queries.

    The gain is the number of matches of the separate patterns divided by the number of joined results.
    """
    optional = optional_patterns(query)
    if len(optional) != len(patterns):
        return []
    required = [i for i, is_optional in enumerate(optional, start=1) if not is_optional]
    services = {info["storage"]: name for name, info in publishers.items() if info["service"]}
    filters = [m.group(0) for m in FILTER.finditer(query)]

    def count(graph, indexes):
        body = " ".join(f"{' '.join(patterns[i - 1])} ." for i in indexes)
        applicable = " ".join(f for f in filters if variables(f) and variables(f) <= variables(body))
        count_query = f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{graph}> {{ {body} {applicable} }} }}"
        return int(sparql_csv(dconf.endpoint, count_query)[0]["n"])

    gains = []
    for graph, subqueries in sorted(service_subqueries(required, rows, services).items()):
        for indexes in sorted(subqueries, key=len, reverse=True)[:per_service]:
            singles = [count(graph, [i]) for i in indexes]
            joined = count(graph, indexes)
            gains.append({"service": services[graph], "patterns": list(indexes), "singles": singles, "joined": joined,
                          "gain": round(sum(singles) / max(joined, 1), 1), "known": graph in known})
    return gains

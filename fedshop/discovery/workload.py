"""Generate the workload: instances of the query templates, with their reference answers and analysis.

The first lines of a template state its kind, the range of its number of answers (rows) and the least number of
discovered publishers in its answer (discovered). docs/workload.md describes the templates and the output.
"""
import csv
import io
import json
import random
import re
import shutil
from pathlib import Path

from . import gains
from .candidates import Candidates, Values
from .common import LOGGER, load_publishers, sparql_raw_csv
from .provenance import MODIFIERS, SERVICE_OPEN, Analyzer, derivations, rewrite, service_endpoints
from .publishing import read_links

SUMMARY_FIELDS = [
    "query", "instance", "kind", "selected", "reason", "category", "solutions", "reachable_share",
    "reachable_needing_discovery", "reachable_mixed", "discovered_in_answer", "solutions_needing_reviewers",
    "solutions_needing_lookup_only", "brands_needed", "lookup_only_needed", "storages_needed",
    "storages_reached_best_case", "link_rounds", "markets_touched", "max_gain", "gain_at", "reference_rows",
    "values", "error"]


# ----- queries -----
def template_meta(text):
    """What a template states about itself."""
    meta = dict(re.findall(r"^#\s*(kind|rows|discovered):\s*(\S+)", text, re.M))
    lo, hi = meta["rows"].split("-")
    return {"kind": meta["kind"], "rows": (int(lo), int(hi)), "discovered": int(meta["discovered"])}


def fill(template, values):
    """Replace the {{placeholders}} of a template."""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values[m.group(1)]), template)


def reference_query(text, services):
    """The query that computes the reference answer over the graphs of all publishers."""
    rewritten, _, patterns = rewrite(text, services)
    lines = rewritten.splitlines()
    prefixes = [line for line in lines if line.strip().upper().startswith("PREFIX")]
    inner = "\n".join(line for line in lines if line not in prefixes)
    # A triple in two graphs must count once, so drop the graph variables before the query's own projection
    own_variables = sorted({t for pattern in patterns for t in pattern if t.startswith("?")})
    inner = inner.replace("SELECT DISTINCT * WHERE", f"SELECT DISTINCT {' '.join(own_variables)} WHERE", 1)
    select = re.search(r"SELECT\s+.*?(?=\s+WHERE)", text, re.S | re.I).group(0)
    modifiers = "\n".join(m.group(0) for m in MODIFIERS.finditer(text))
    return "\n".join(prefixes) + f"\n{select} WHERE {{\n{{ {inner} }}\n}}\n{modifiers}\n"


def plain_query(text):
    """The query without its SERVICE clauses, whose patterns stay."""
    out = []
    depth = 0   # of the open groups in the current SERVICE clause, itself included
    for line in text.splitlines():
        stripped = line.strip()
        if not depth:
            if SERVICE_OPEN.match(stripped):
                depth = 1
            else:
                out.append(line)
            continue
        depth += stripped.endswith("{") - stripped.startswith("}")
        if depth:
            out.append(line[4:] if line.startswith("    ") else line)
    return "\n".join(out) + "\n"


# ----- analysis -----
def service_graphs(publishers):
    """Maps every endpoint to the graph of its publisher."""
    return {info["endpoint"]: info["storage"] for info in publishers.values() if info["service"]}


def analyse(dconf, publishers, analyzer, text):
    """Analyse a query. Returns its record, its projected variables and its reachable answers."""
    services = service_graphs(publishers)
    known = {services[e] for e in service_endpoints(text) if e in services}
    projection, patterns, rows = derivations(dconf.endpoint, text, dconf.workload_conf["max_rows"], services)
    record, reachable = analyzer.analyse(projection, patterns, rows, known)
    record["gains"] = gains.measure(dconf, publishers, text, patterns, rows, known)
    best = max((g for g in record["gains"] if not g["known"]), key=lambda g: g["gain"], default=None)
    record["max_gain"] = best["gain"] if best else 0
    record["gain_at"] = best["service"] if best else ""
    return record, projection, reachable


def rejection(record, meta):
    """Why a candidate does not fit its template, or None if it does."""
    lo, hi = meta["rows"]
    if record["solutions"] == 0:
        return "empty"
    if not lo <= record["solutions"] <= hi:
        return f"{record['solutions']} rows, not {lo}-{hi}"
    if meta["kind"] == "control":   # answered by known publishers alone
        return None
    if record["reachable_needing_discovery"] == 0:
        return "no reachable answer needs discovery"
    if record["discovered_in_answer"] < meta["discovered"]:
        return f"{record['discovered_in_answer']} discovered publishers, not {meta['discovered']}"
    return None


# ----- output -----
def write_reachable(path, reference, projection, reachable):
    """Write the reachable part of a reference answer."""
    header, *rows = csv.reader(io.StringIO(reference))
    with open(path, "w", newline="") as fs:
        writer = csv.writer(fs)
        writer.writerow(header)
        for row in rows:
            answer = dict(zip(header, row))
            if tuple(answer.get(v, "") for v in projection) in reachable:
                writer.writerow(row)


def write_instance(dconf, outdir, text, services, record, projection, reachable):
    """Write a query instance in both forms, with its answers and analysis."""
    outdir.mkdir(parents=True, exist_ok=True)
    reference = sparql_raw_csv(dconf.endpoint, reference_query(text, services))
    record["reference_rows"] = max(len(reference.strip().splitlines()) - 1, 0)
    (outdir / "injected.sparql").write_text(text)
    (outdir / "results.csv").write_text(reference)
    write_reachable(outdir / "reachable.csv", reference, projection, reachable)
    (outdir / "analysis.json").write_text(json.dumps(record, indent=2))

    # Without SERVICE clauses, the patterns match every publisher, so the answer can differ
    plain = plain_query(text)
    plain_reference = reference
    if plain != text:
        plain_reference = sparql_raw_csv(dconf.endpoint, reference_query(plain, services))
    (outdir / "plain.sparql").write_text(plain)
    (outdir / "plain-results.csv").write_text(plain_reference)


def write_sources(dconf, publishers):
    """Write the publishers known up front, for engines, and the others, for analysis."""
    outdir = dconf.dir("sources")
    known = {n: info for n, info in publishers.items() if info["known"]}
    with open(outdir / "known-endpoints.tsv", "w") as fs:
        for name, info in known.items():
            fs.write(f"{name}\t{info['storage']}\t{info['endpoint']}\n")
    with open(outdir / "known-fedx.ttl", "w") as fs:
        fs.write("@prefix sd: <http://www.w3.org/ns/sparql-service-description#> .\n"
                 "@prefix fedx: <http://rdf4j.org/config/federation#> .\n\n")
        for info in known.values():
            fs.write(f'<{info["storage"]}> a sd:Service ;\n    fedx:store "SPARQLEndpoint";\n'
                     f'    sd:endpoint "{info["endpoint"]}";\n    fedx:supportsASKQueries true .\n\n')
    with open(outdir / "discoverable-storages.tsv", "w") as fs:
        for name, info in publishers.items():
            if not info["known"]:
                fs.write(f"{name}\t{info['storage']}\t{info.get('endpoint') or ''}\n")


def write_summary(dconf, records):
    """Write a row for every candidate, also the rejected ones."""
    with open(Path(dconf.outdir, "workload-summary.csv"), "w", newline="") as fs:
        writer = csv.DictWriter(fs, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow({
                **record,
                "instance": record["instance"] if record["selected"] else "",
                "storages_needed": " ".join(record.get("storages_needed", [])),
                "values": json.dumps(record["values"]),
            })


# ----- steps -----
def build_query(dconf, publishers, analyzer, values, template_file, outdir):
    """Write the instances of one template. Returns the records of all candidates."""
    conf = dconf.workload_conf
    query, template = template_file.stem, template_file.read_text()
    meta = template_meta(template)
    rng = random.Random(f"{conf['seed']}-{query}")
    candidates = getattr(Candidates(values, rng, conf["max_candidates"], meta["rows"]), query)
    records, kept = [], 0
    for placeholders in candidates():
        if kept == conf["per_template"]:
            break
        text = fill(template, placeholders)
        record = {"query": query, "instance": kept, "kind": meta["kind"], "values": placeholders}
        records.append(record)
        try:
            result, projection, reachable = analyse(dconf, publishers, analyzer, text)
        except (OverflowError, RuntimeError, ValueError) as e:
            record.update({"selected": False, "reason": "error", "error": str(e)[:300]})
            continue
        record.update(result)
        reason = rejection(record, meta)
        record["selected"] = not reason
        record["reason"] = reason or "kept"
        if not reason:
            write_instance(dconf, outdir / query / f"instance_{kept}", text, service_graphs(publishers), record,
                           projection, reachable)
            kept += 1
    LOGGER.info(f"{query}: kept {kept}/{conf['per_template']} after {len(records)} candidates")
    return records


def build(dconf):
    """Write the workload. Returns the records of all candidates."""
    publishers = load_publishers(dconf)
    analyzer = Analyzer(dconf, publishers, read_links(dconf))
    values = Values(dconf, publishers)
    outdir = Path(dconf.outdir, "workload")
    shutil.rmtree(outdir, ignore_errors=True)
    records = []
    for template_file in sorted(Path(dconf.workload_conf["templates_dir"]).glob("q*.sparql")):
        records += build_query(dconf, publishers, analyzer, values, template_file, outdir)
    write_sources(dconf, publishers)
    write_summary(dconf, records)
    return records


def check(dconf, text):
    """Analyse one query."""
    publishers = load_publishers(dconf)
    analyzer = Analyzer(dconf, publishers, read_links(dconf))
    record, _, _ = analyse(dconf, publishers, analyzer, text)
    return record

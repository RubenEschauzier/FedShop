"""Run the query services in two Virtuoso containers, with a graph per publisher.

The known container has the publishers known up front. The main container has every publisher and the services of
the discoverable ones. They are separate so that the proxy can measure their CPU and memory use separately.
"""
import os
import subprocess
from pathlib import Path

from .common import LOGGER, sparql_csv, wait_for

ISQL = "/opt/virtuoso-opensource/bin/isql"
DATA = "/usr/share/proj"   # where the containers mount data/


def containers(dconf):
    """The name, isql port, HTTP port and host of each container."""
    v = dconf.virtuoso
    return {"main": (v["container"], v["isql_port"], v["http_port"], v["host"]),
            "known": (v["known_container"], v["known_isql_port"], v["known_http_port"], v["known_host"])}


def held_by(publishers, which):
    """The publishers whose graphs a container has."""
    return [n for n, info in publishers.items() if which == "main" or info["known"]]


def isql(dconf, statements, which="main"):
    """Run SQL statements in a container."""
    container, port, _, _ = containers(dconf)[which]
    script = "\n".join(statements) + "\ncheckpoint;\n"
    proc = subprocess.run(["docker", "exec", "-i", container, ISQL, str(port), "dba", "dba"],
                          input=script, text=True, capture_output=True)
    output = proc.stdout + proc.stderr
    if proc.returncode != 0 or "*** Error" in output:
        raise RuntimeError(f"isql failed: {output[-2000:]}")


def compose(dconf, *args):
    """Run docker compose on the two containers."""
    env = {**os.environ, "FEDSHOP_DISCOVERY_DATA": str(dconf.dir("data"))}
    subprocess.run(["docker", "compose", "-f", dconf.virtuoso["compose_file"], *args], check=True, env=env)


def start(dconf):
    """Start the containers, unless they are managed externally, and wait until they answer."""
    if not dconf.virtuoso["external"]:
        compose(dconf, "up", "-d")
    for _, _, http_port, host in containers(dconf).values():
        wait_for(f"http://{host}:{http_port}/sparql", timeout=int(dconf.virtuoso["wait_timeout"]))


def load_statements(dconf, publishers, which):
    """The SQL that loads the graphs of a container."""
    statements = []
    for name in held_by(publishers, which):
        info = publishers[name]
        file = Path(info["file"])
        if Path(dconf.dir("data"), file).exists():
            statements.append(f"ld_dir('{Path(DATA, file.parent)}', '{file.name}', '{info['storage']}');")
    return statements + ["rdf_loader_run();"]


def service_statements(dconf, publishers, which):
    """The SQL that defines the query services of a container."""
    # Queries with VALUES need these views, which the SPARQL user cannot read by default
    statements = ['GRANT SELECT ON DB.DBA.SPARQL_SINV_2 TO "SPARQL";',
                  'GRANT EXECUTE ON DB.DBA.SPARQL_SINV_IMP TO "SPARQL";']
    for name, info in publishers.items():
        if info["service"] and info["known"] == (which == "known"):
            # All services share one port and are told apart by their Host header. With a port each, Virtuoso
            # crashes above 1024 services, the limit of select().
            statements += [
                f"DB.DBA.VHOST_DEFINE(vhost=>'{dconf.service_name(info)}', lhost=>':{dconf.service_port(info['known'])}', "
                f"lpath=>'/{name}/sparql', ppath=>'/!sparql/', is_dav=>1, vsp_user=>'dba', "
                f"opts=>vector('browse_sheet', '', 'noinherit', 'yes'));",
                f"INSERT REPLACING DB.DBA.SYS_SPARQL_HOST (SH_HOST, SH_GRAPH_URI) "
                f"VALUES ('{dconf.service_host(info)}', '{info['storage']}');",
            ]
    return statements


def load(dconf, publishers):
    """Recreate both containers, load the graphs and define the services."""
    compose(dconf, "down", "-v")
    start(dconf)
    for which in ("main", "known"):
        graphs = load_statements(dconf, publishers, which)
        LOGGER.info(f"Loading {len(graphs) - 1} files into {containers(dconf)[which][0]}...")
        isql(dconf, graphs, which)
        isql(dconf, service_statements(dconf, publishers, which), which)
    return check(dconf, publishers)


def write_load_scripts(dconf, publishers):
    """Write what `load` does as a script per container, for its initdb.d directory."""
    paths = []
    for which in ("main", "known"):
        path = Path(dconf.path("virtuoso", which, "load.sql"))
        path.write_text("\n".join(load_statements(dconf, publishers, which)
                                  + service_statements(dconf, publishers, which) + ["checkpoint;"]) + "\n")
        paths.append(str(path))
    return paths


def check_graphs(dconf, publishers, which):
    """Check the size of every graph in a container. Returns the number of triples."""
    container, _, http_port, host = containers(dconf)[which]
    rows = sparql_csv(f"http://{host}:{http_port}/sparql",
                      "SELECT ?g (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } } GROUP BY ?g")
    counts = {r["g"]: int(r["n"]) for r in rows}
    loaded = {n: counts.get(publishers[n]["storage"], 0) for n in held_by(publishers, which)}
    wrong = [(n, count, publishers[n]["triples"]) for n, count in loaded.items() if count != publishers[n]["triples"]]
    if wrong:
        raise RuntimeError(f"{container}: graphs disagree with publishers.json (name, loaded, expected): {wrong[:5]}")
    return sum(loaded.values())


def check_service(dconf, name, info):
    """Check that a service answers over the graph of its publisher only."""
    host = containers(dconf)["known" if info["known"] else "main"][3]
    url = f"http://{host}:{dconf.service_port(info['known'])}/{name}/sparql"
    rows = sparql_csv(url, "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }", host=dconf.service_host(info))
    count = int(rows[0]["n"])
    if count != info["triples"]:
        raise RuntimeError(f"{info['endpoint']} answers {count} triples, {name} holds {info['triples']}")


def check(dconf, publishers):
    """Check the graphs and services of both containers."""
    triples = check_graphs(dconf, publishers, "main")
    check_graphs(dconf, publishers, "known")
    services = {n: info for n, info in publishers.items() if info["service"]}
    for name, info in services.items():
        check_service(dconf, name, info)
    LOGGER.info(f"{len(publishers)} graphs loaded ({triples} triples), {len(services)} services answer for their own graph")
    return {"graphs": len(publishers), "services": len(services)}

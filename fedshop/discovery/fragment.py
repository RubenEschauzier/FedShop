"""Write every publisher's triples as documents for the Solid server (web/)."""
import shutil
import subprocess
from pathlib import Path

from . import fragmenter
from .common import LOGGER, PIM_STORAGE, RDF_TYPE, VOID_ENDPOINT, nt

VOID_DATASET = "http://rdfs.org/ns/void#Dataset"
VOID_IN_DATASET = "http://rdfs.org/ns/void#inDataset"
ACL = "http://www.w3.org/ns/auth/acl#"
FOAF_AGENT = "http://xmlns.com/foaf/0.1/Agent"

BATCH = 200   # files per fragmenter run: Components.js overflows its stack on longer lists


def own_triples(dconf, info):
    """A file with only a publisher's triples about its own resources."""
    path = Path(dconf.dir("data"), info["file"])
    with open(path) as fs:
        lines = fs.readlines()
    own = [line for line in lines if line.startswith(f"<{info['storage']}")]
    if len(own) == len(lines):
        return path
    copy = Path(dconf.path("fragmenter", "own", info["file"]))
    copy.write_text("".join(own))
    return copy.resolve()


def fragment_by_subject(dconf, publishers, web_dir):
    """Put every triple in the document of its subject."""
    # Triples about another publisher's resources would end up in that publisher's storage.
    # They get their document from placements.nq instead.
    files = [own_triples(dconf, info) for info in publishers.values()]
    batches = [files[i:i + BATCH] for i in range(0, len(files), BATCH)]
    LOGGER.info(f"Fragmenting every publisher's data with rdf-dataset-fragmenter ({len(batches)} runs)...")
    for i, batch in enumerate(batches):
        fragmenter.run(
            dconf, dconf.path("fragmenter", f"config-{i}.json"),
            source={"@type": "QuadSourceComposite", "sources": [fragmenter.file_source(f) for f in batch]},
            strategy={"@type": "FragmentationStrategySubject"},
            extension=".nq",
            iri_to_path={f"^{fragmenter.escape_regex(dconf.base)}": f"{web_dir}/"})


def place(dconf, web_dir):
    """Append the triples of placements.nq to the documents that their graphs name."""
    placements = Path(dconf.path("placements.nq")).resolve()
    subprocess.run(["node", dconf.tool("fragmenter", "place.js"), str(placements), dconf.base, str(web_dir)], check=True)


def link_datasets(dconf, publishers, web_dir):
    """Link every document to its storage root with void:inDataset. Returns the number of documents."""
    linked = 0
    for name, info in publishers.items():
        for path in sorted(Path(web_dir, name).rglob("*.nq")):
            document = dconf.base + path.relative_to(web_dir).as_posix()[:-len(".nq")]
            with open(path, "a") as fs:
                fs.write(nt(f"<{document}>", f"<{VOID_IN_DATASET}>", f"<{info['storage']}>"))
            linked += 1
    return linked


def write_storage_metadata(publishers, web_dir, dataset_links):
    """Describe every storage root in its .meta file, which the Solid server adds to the root's own triples."""
    for name, info in publishers.items():
        root = f"<{info['storage']}>"
        meta = [nt(root, f"<{RDF_TYPE}>", f"<{PIM_STORAGE}>")]
        if dataset_links:
            meta.append(nt(root, f"<{RDF_TYPE}>", f"<{VOID_DATASET}>"))
        if info["service"]:
            meta.append(nt(root, f"<{VOID_ENDPOINT}>", f"<{info['endpoint']}>"))
        Path(web_dir, name).mkdir(exist_ok=True)
        Path(web_dir, name, ".meta").write_text("".join(meta))


def write_acl(dconf, web_dir):
    """Give everyone read access to the storages."""
    # Only acl:default, so the server root itself stays unreadable and cannot serve as an index of all storages
    rule = f"<{dconf.base}.acl#children>"
    Path(web_dir, ".acl.nq").write_text(
        nt(rule, f"<{RDF_TYPE}>", f"<{ACL}Authorization>")
        + nt(rule, f"<{ACL}agentClass>", f"<{FOAF_AGENT}>")
        + nt(rule, f"<{ACL}default>", f"<{dconf.base}>")
        + nt(rule, f"<{ACL}mode>", f"<{ACL}Read>"))


def run(dconf, publishers):
    """Write all documents and return their counts."""
    shutil.rmtree(dconf.dir("web"))
    web_dir = dconf.dir("web")
    fragment_by_subject(dconf, publishers, web_dir)
    place(dconf, web_dir)

    dataset_links = bool(dconf.layout_conf.get("dataset_links"))
    linked = link_datasets(dconf, publishers, web_dir) if dataset_links else 0
    write_storage_metadata(publishers, web_dir, dataset_links)
    write_acl(dconf, web_dir)

    documents = sum(1 for _ in web_dir.rglob("*.nq")) - 1   # without .acl.nq
    LOGGER.info(f"{documents} documents in {len(publishers)} storages under {web_dir}")
    return {"documents": documents, "storages": len(publishers), "dataset_links": linked}

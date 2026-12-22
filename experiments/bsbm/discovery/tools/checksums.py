#!/usr/bin/env python3
"""Checksums of a generated benchmark, to check that a build is the published one.

    checksums.py write <benchmark directory> <checksums file> [--base-url URL]
    checksums.py check <benchmark directory> <checksums file> [--base-url URL]

The checksums cover the data (data/, placements, links, categories, markets, publishers), the documents (web/, one
checksum per storage) and the workload (queries, reference answers, known endpoints). Lines are sorted before hashing,
as Virtuoso returns rows in no fixed order. The base URL is replaced by a placeholder, so builds that only differ in
where they are served have the same checksums; it is read from publishers.json unless --base-url gives it.

Needs Python 3.8 or later and no packages.
"""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

PLACEHOLDER = b"{base}/"
FILES = ["placements.nq", "links.tsv", "categories.json", "markets.json", "publishers.json",
         "sources/known-endpoints.tsv"]
WORKLOAD = ["injected.sparql", "results.csv", "plain.sparql", "plain-results.csv"]


def file_hash(path, replacements):
    """SHA-256 of a file's sorted lines, with the base URL replaced."""
    data = path.read_bytes()
    for old, new in replacements:
        data = data.replace(old, new)
    return hashlib.sha256(b"\n".join(sorted(data.splitlines()))).hexdigest()


def storage_hash(job):
    """One hash over all files of a directory: their relative paths and contents."""
    directory, replacements = job
    lines = [f"{path.relative_to(directory).as_posix()} {file_hash(path, replacements)}"
             for path in sorted(directory.rglob("*")) if path.is_file()]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def checksums(root, base_url=None):
    """Every checksum of a build, by path relative to its directory."""
    if base_url is None:
        storage = next(iter(json.loads((root / "publishers.json").read_text()).values()))["storage"]
        base_url = storage.rstrip("/").rsplit("/", 1)[0] + "/"
    host = base_url.rstrip("/").rsplit(":", 1)[0]   # the query services are on the same host, on their own ports
    replacements = [(base_url.encode(), PLACEHOLDER), (host.encode() + b":", b"{host}:")]

    files = [root / name for name in FILES]
    files += sorted((root / "data").rglob("*.nt"))
    files += sorted(path for name in WORKLOAD for path in (root / "workload").glob(f"q*/instance_*/{name}"))
    result = {path.relative_to(root).as_posix(): file_hash(path, replacements) for path in files}

    storages = sorted(path for path in (root / "web").iterdir() if path.is_dir())
    with ProcessPoolExecutor() as pool:
        hashes = pool.map(storage_hash, [(path, replacements) for path in storages], chunksize=16)
        result.update({f"web/{path.name}/": digest for path, digest in zip(storages, hashes)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["write", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("file", type=Path)
    parser.add_argument("--base-url")
    args = parser.parse_args()

    actual = checksums(args.directory, args.base_url)
    if args.action == "write":
        args.file.write_text("".join(f"{digest}  {path}\n" for path, digest in sorted(actual.items())))
        print(f"{len(actual)} checksums written to {args.file}")
        return 0

    expected = dict(reversed(line.split("  ", 1)) for line in args.file.read_text().splitlines())
    problems = [f"missing: {path}" for path in expected.keys() - actual.keys()]
    problems += [f"extra: {path}" for path in actual.keys() - expected.keys()]
    problems += [f"differs: {path}" for path in expected.keys() & actual.keys() if expected[path] != actual[path]]
    if problems:
        print("\n".join(sorted(problems)[:50]))
        print(f"{len(problems)} of {len(expected)} checksums do not match")
        return 1
    print(f"All {len(expected)} checksums match")
    return 0


if __name__ == "__main__":
    sys.exit(main())

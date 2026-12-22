"""Runs of rdf-dataset-fragmenter."""
import json
import re
import subprocess
from pathlib import Path

CONTEXT = "https://linkedsoftwaredependencies.org/bundles/npm/rdf-dataset-fragmenter/^2.0.0/components/context.jsonld"


def escape_regex(text):
    """Escape text for a JavaScript regular expression."""
    return re.sub(r"([.*+?^${}()|\[\]\\])", r"\\\1", text)


def file_source(path):
    """A quad source that reads one file."""
    return {"@type": "QuadSourceFile", "filePath": str(path)}


def run(dconf, configfile, source, strategy, extension, iri_to_path, transformers=()):
    """Write a fragmenter config and run it."""
    config = {
        "@context": CONTEXT,
        "@id": "urn:rdf-dataset-fragmenter:default",
        "@type": "Fragmenter",
        "quadSource": source,
        "transformers": list(transformers),
        "fragmentationStrategy": strategy,
        "quadSink": {
            "@type": "QuadSinkFile",
            "log": False,
            "outputFormat": "application/n-quads",
            "fileExtension": extension,
            "iriToPath": iri_to_path,
        },
    }
    configfile = Path(configfile).resolve()
    configfile.write_text(json.dumps(config, indent=2))
    runner = dconf.tool("fragmenter", "node_modules", "rdf-dataset-fragmenter", "bin", "runner.js")
    subprocess.run(["node", runner, str(configfile)], check=True)

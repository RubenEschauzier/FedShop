// Appends every triple of an N-Quads file to the document that its graph names.
// Usage: node place.js <placements.nq> <base URL> <output directory>
const path = require('node:path');
const { DataFactory } = require('rdf-data-factory');
const { Fragmenter, QuadSinkFile, QuadSourceFile } = require('rdf-dataset-fragmenter');
const { FragmentationStrategyStreamAdapter } = require('rdf-dataset-fragmenter/lib/strategy/FragmentationStrategyStreamAdapter');

const DF = new DataFactory();
const escapeRegex = text => text.replace(/[.*+?^${}()|[\]\\]/gu, '\\$&');

class FragmentationStrategyGraph extends FragmentationStrategyStreamAdapter {
  async handleQuad(quad, quadSink) {
    await quadSink.push(quad.graph.value, DF.quad(quad.subject, quad.predicate, quad.object));
  }
}

async function main() {
  const [placements, base, outDir] = process.argv.slice(2);
  await new Fragmenter({
    quadSource: new QuadSourceFile({ filePath: path.resolve(placements) }),
    transformers: [],
    fragmentationStrategy: new FragmentationStrategyGraph(),
    quadSink: new QuadSinkFile({
      outputFormat: 'application/n-quads',
      fileExtension: '.nq',
      iriToPath: { [`^${escapeRegex(base)}`]: `${path.resolve(outDir)}/` },
      log: false,
    }),
  }).fragment();
  process.stdout.write(`Placed the triples of ${placements}\n`);
}

main().catch((error) => {
  process.stderr.write(`${error.stack}\n`);
  process.exit(1);
});

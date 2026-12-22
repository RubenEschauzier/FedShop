# Running engines

[Back to the overview](../README.md)

## With jbr

[`@rubeneschauzier/jbr-experiment-fedshop-discovery`](https://github.com/RubenEschauzier/jbr-experiment-fedshop-discovery) is an experiment type for [jbr](https://github.com/rubensworks/jbr.js). It generates the benchmark, serves it, runs an engine on every query instance and records the results. Everything runs in Docker containers, so it only needs Node.js and Docker.

```bash
npx -p jbr -p @rubeneschauzier/jbr-experiment-fedshop-discovery fedshop-discovery-init my-experiment
cd my-experiment
npx jbr set-hook hookSparqlEndpoint sparql-endpoint-comunica
```

Then configure the experiment:

1. **The generator.** Set `generatorImage` in `jbr-experiment.json` to `rubeneschauzier/fedshop-discovery-generator:0.4.0`. This image has the code of this repository.
2. **The parameters.** `input/discovery-overrides.yaml` has the parameters of the default scale. Before version 0.8.1, the package created this file with other values. With an older version, replace it with [`jbr-overrides.yaml`](../jbr-overrides.yaml).
3. **The engine.** The [README of the package](https://github.com/RubenEschauzier/jbr-experiment-fedshop-discovery#engine) describes how to configure Comunica.

```bash
npx jbr prepare   # generate the benchmark
npx jbr run       # run the queries
```

`output/query-executions.csv` has a row per execution with its time, the arrival time of every answer, its recall and precision, the requests to known and discovered stores, and the CPU time and memory of every component.

### Settings for a comparison

The default settings do not limit the servers. These settings in `jbr-experiment.json` give every engine the same resources on a machine with 8 cores:

| Setting | Value | Effect |
|---|---|---|
| `cpusDiscovered` | `"0-1"` | 2 cores for the document server and the endpoints of the discovered stores |
| `cpusKnown` | `"2-3"` | 2 cores for the endpoints of the known stores |
| `cpusOther` | `"4-7"` | the other cores for the engine and the proxy |
| `virtuosoThreadsPerQuery` | `1` | one thread per query in Virtuoso, which avoids large differences between runs under many concurrent requests (package version 0.8.1 or later) |
| `queryForm` | `"plain"` | the queries without `SERVICE` clauses |
| `queryRunnerWarmupRounds`, `queryRunnerReplication` | `1`, `6` | one round to warm up, then 6 measured rounds |

### Federation engines

A federation engine such as FedX expects all its sources before execution. The package has query forms for such engines:

| `queryForm` | Sources |
|---|---|
| `federation` | the endpoints of all stores |
| `federation-reached` | per query instance, the endpoints that a traversal engine reached in an earlier run |
| `federation-reached-documents` | the same, and the documents that it fetched from stores without an endpoint |

Reviewers and the taxonomy have no endpoint. With the first two forms, the answers to queries that need their data are therefore incomplete.

## With your own runner

[Generate and serve](../README.md#quick-start) the benchmark, and do the following for every directory `workload/<query>/instance_<i>/`:

1. **Reset the measurements** with `POST http://localhost:3999/reset`.
2. **Run the query.** Use `plain.sparql` and give the engine the known endpoints in `sources/known-endpoints.tsv`, or use `injected.sparql`, which names the known endpoints itself. A traversal engine starts from the IRIs in the query.
3. **Read the measurements** with `GET http://localhost:3999/stats`.
4. **Compare the answers**, as a set, with `plain-results.csv` or `results.csv`.

Do not give an engine `publishers.json` or `sources/discoverable-storages.tsv`. They list the stores that it has to discover.

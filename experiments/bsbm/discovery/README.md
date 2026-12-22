# FedShop-discovery

FedShop-discovery is a benchmark for SPARQL engines that know **part of a federation** and have to **discover the rest** while they execute a query. It publishes the e-commerce data of [FedShop](https://github.com/GDD-Nantes/FedShop) as linked documents, and gives most stores a SPARQL endpoint next to their documents.

- **Hybrid.** An engine starts from 10 shops and 10 review sites it knows, and finds all other stores by following links.
- **Two ways to get the data.** Every store publishes documents. Shops, review sites and brands also expose a SPARQL endpoint, which an engine only learns about from the store's documents.
- **Complete answers.** Every query instance comes with its reference answer over the data of all stores.
- **Measured per source.** A proxy counts requests, bytes, CPU time and memory, separately for known and discovered stores.
- **Reproducible.** Generation is seeded, and checksums tell whether a build equals the published one.

```mermaid
flowchart LR
  Engine((Engine))
  subgraph known [Known before execution]
    KS[10 shops]
    KR[10 review sites]
  end
  subgraph discovered [Discovered through links]
    B[400 brands]
    S[10 shops]
    R[10 review sites]
    U[1,043 reviewers]
    T[Product taxonomy]
  end
  Engine -->|SPARQL| KS & KR
  KS -->|listing of a product| B
  KR -->|listing of a product| B
  KR -->|review written by| U
  B -->|listed at| S & R
  B <-->|types and features| T
  R -->|review written by| U
```

## The data

The default scale has **1,961,914 triples** in **69,411 documents** over **1,484 stores**.

| Store | Number | Known | SPARQL endpoint | Publishes | Triples |
|---|--:|---|---|---|--:|
| Shop | 20 | 10 of 20 | yes | its record, a page per product with its offers | 116,068 |
| Review site | 20 | 10 of 20 | yes | its record, its reviews | 677,253 |
| Brand | 400 | no | yes | its record, its products with their specifications | 983,187 |
| Reviewer | 1,043 | no | no | a profile with name, country and reviews written | 59,895 |
| Taxonomy | 1 | no | no | product types, product features, countries | 125,511 |

Stores are spread over 5 markets, which are groups of countries. Shops, review sites and brands only deal within their market. This bounds the number of documents a query can reach, so that engines that only follow links can also complete queries. The [data model](docs/data-model.md) describes the documents, the links between them and how the data is generated.

## The queries

16 templates give 78 query instances. Templates q01 to q12 adapt the 12 templates of FedShop, and q13 to q16 are new.

| Query | Asks for | Joins data of | Instances | Answers |
|---|---|---|--:|--:|
| [q01](queries/q01.sparql) | products of a type above a numeric bound, offered at a shop | brands, shops | 5 | 21–64 |
| [q02](queries/q02.sparql) | the details of one product | brand, taxonomy | 5 | 9 |
| [q03](queries/q03.sparql) | products of a type within two numeric bounds, offered at a shop | brands, shops | 5 | 26–70 |
| [q04](queries/q04.sparql) | products of either of two types, each with its own bound, offered at a shop | brands, shops | 5 | 20–42 |
| [q05](queries/q05.sparql) | products of the same type with similar numeric values | brands | 5 | 10–114 |
| [q06](queries/q06.sparql) | products at one shop whose label contains a word | brands, shop | 5 | 14–34 |
| [q07](queries/q07.sparql) | a product with its valid offers and its reviews | brand, shops, review sites, reviewers | 5 | 14–52 |
| [q08](queries/q08.sparql) | the English reviews of a product, with reviewers | brand, review sites, reviewers | 5 | 10 |
| [q09](queries/q09.sparql) | the reviewer of a review | review site, reviewer | 5 | 1 |
| [q10](queries/q10.sparql) | valid offers of a product with fast delivery | brand, shops | 5 | 1 |
| [q11](queries/q11.sparql) | everything a shop says about an offer | shop | 5 | 10 |
| [q12](queries/q12.sparql) | an offer with its shop and the product's label | shop, brand | 5 | 1 |
| [q13](queries/q13.sparql) | the other products of a product's brand, with their offers | brand, shops | 5 | 31–168 |
| [q14](queries/q14.sparql) | well-rated reviews of other products of the same type | brands, review sites | 5 | 27–82 |
| [q15](queries/q15.sparql) | reviews of a product by reviewers from the country of a shop that offers it | brand, shop, review sites, reviewers | 3 | 8–26 |
| [q16](queries/q16.sparql) | well-rated reviews of the products of a type that a shop offers | shop, brands, review sites | 5 | 58–384 |

The numbers of answers are for the plain form of the queries, in which no source is named. The [workload](docs/workload.md) page describes this form, the form with `SERVICE` clauses, and how instances are selected.

## Quick start

The commands below generate and serve a small version of the benchmark with the same structure, which takes about 3 minutes after the installation. Run them from the root of the repository. They need Linux, Docker with `docker compose`, [uv](https://docs.astral.sh/uv/), Node.js 20, a C++ compiler, Boost and the word lists in `/usr/share/dict`. On Ubuntu, `apt install build-essential libboost-all-dev wamerican wbritish` installs the last three.

```bash
# Once: install the tools
git submodule update --init generators/watdiv
uv sync && scripts/build-watdiv.sh
(cd experiments/bsbm/discovery/tools/css && npm ci)
(cd experiments/bsbm/discovery/tools/fragmenter && npm ci)

# Generate the data, the documents and the queries, and load the endpoints
uv run fedshop-discovery all experiments/bsbm/snakefile/config_small.yaml

# Serve the documents and the endpoints (keeps running)
uv run fedshop-discovery serve experiments/bsbm/snakefile/config_small.yaml
```

A store and its endpoint can then be queried:

```bash
curl -H "Accept: text/turtle" http://localhost:3000/vendor0/
curl -H "Accept: text/csv" --data-urlencode "query=SELECT * WHERE { ?s ?p ?o } LIMIT 5" http://localhost:34320/vendor0/sparql
```

Use `config.yaml` instead of `config_small.yaml` for the default scale.

## Evaluate an engine

- **With [jbr](https://github.com/rubensworks/jbr.js).** The experiment type [`@rubeneschauzier/jbr-experiment-fedshop-discovery`](https://github.com/RubenEschauzier/jbr-experiment-fedshop-discovery) generates the benchmark, runs an engine on it and records answers, correctness, requests, CPU time and memory. It only needs Node.js and Docker.
- **With your own runner.** Each instance has its query, its known endpoints and its reference answer in a directory.

[Running engines](docs/running-engines.md) describes both.

## Documentation

| Page | Contents |
|---|---|
| [Data model](docs/data-model.md) | stores, documents, links, markets, and how an engine discovers stores |
| [Workload](docs/workload.md) | query forms, known sources, selection of instances, reference answers |
| [Running engines](docs/running-engines.md) | jbr, your own runner, server resources |
| [Serving and measuring](docs/serving.md) | servers, ports, the counting proxy and its API |
| [Configuration](docs/configuration.md) | generation steps, parameters, scaling, output files, checksums |
| [Differences from FedShop](docs/differences-from-fedshop.md) | every change to the data, the federation and the queries, with its reason |

## Citation

FedShop-discovery builds on FedShop. Please cite the FedShop paper when you use it:

```bibtex
@inproceedings{dang2023fedshop,
  title={FedShop: A Benchmark for Testing the Scalability of SPARQL Federation Engines},
  author={Dang, Minh-Hoang and Aimonier-Davat, Julien and Molli, Pascal and Hartig, Olaf and Skaf-Molli, Hala and Le Crom, Yotlan},
  booktitle={International Semantic Web Conference},
  pages={285--301},
  year={2023},
  organization={Springer}
}
```

## License

FedShop-discovery is part of a fork of FedShop and has the same [license](../../../LICENSE), GPL-3.0.

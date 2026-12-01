# Discovery-based FedShop

A marketplace built from FedShop's data and published as Linked Data: shops, review sites, brands, a taxonomy and reviewers each publish their data as documents, and many of them also run a SPARQL endpoint (the taxonomy and reviewers never do). A query engine starts from the query services it knows up front and has to discover the rest through references in the data.

## Publishers

| Publisher | Publishes | Query service | Known up front | Full config | Small config |
|---|---|---|---|---|---|
| Taxonomy | product types, product features, countries, links to the brands' category pages | yes | yes | 1 (434,538 triples) | 1 |
| Brand (producer) | its products and their specification, its own record | some (`services`): the largest quarter by default | never | 400 (100 with a service), 27 to 3,295 products each | 40 (10) |
| Shop (vendor) | its record, its offers, one listing per product it sells | known: yes; discovered: `services.shops` (all by default) | half (`known.ratio`) | 20, ≈14,600 triples each | 20, ≈155 each |
| Review site | its record, its reviews, one page per product it reviews | known: yes; discovered: `services.review_sites` (all by default) | half | 20, ≈76,600 triples each | 20, ≈730 each |
| Reviewer | their profile | no | never | 9,277 | 87 |

`config.yaml` is the benchmark: 20 shops and 20 review sites (FedShop's batch 1) at FedShop's full per-member rates. `config_small.yaml` uses FedShop's small rates for development.

Every publisher has a storage `<base_url><publisher>/` (`http://localhost:3000/vendor13/`) that lists its record and the containers holding its documents, and publishers with a service also run a SPARQL endpoint over the same data.

An entity's IRI is the URL of its document plus a fragment: the offer `vendor13/Offer7#it` is described in the document `vendor13/Offer7`. What the server says about a document (its type, size, modification date) is then not about the entity. Below, entities are named by their document.

**Every publisher is entered through its own record** A brand's, shop's or review site's record (`producer22/Producer22#it`, `vendor13/Vendor0#it`, `ratingsite2/RatingSite0#it`) and a reviewer's profile (`reviewer7/profile#it`) name the publisher's storage with `pim:storage`, and the storage root lists the containers that list every document with `ldp:contains`. Every entity points to its publisher's record (`bsbm:producer`, `bsbm:vendor`, `dc:publisher`, `rev:reviewer`), and the query templates follow those links. So a publisher the query reaches is reachable as a whole, by traversal as by its service.

A publisher groups its entities into documents in one of these ways (`layout`); every IRI still resolves to the document that describes it:

| Layout | Who (full config) | An entity and its document |
|---|---|---|
| **Product pages**: the listing holds its offers or reviews, as web shops publish product pages | every shop, half the review sites | `vendor13/products/0/Product42#Offer7` in `vendor13/products/0/Product42` |
| **By day**: a document per review date, as SolidBench groups messages per day | the other half of the review sites | `ratingsite2/reviews/2007-03-05#Review9` in `ratingsite2/reviews/2007-03-05` |
| **By month**: a document per publish month of the products | every brand | `producer22/products/2005-06#Product77` in `producer22/products/2005-06` |
| **Per resource**: a document per offer or review, next to a listing per product | none in the full config (`config_small.yaml`: half the shops and review sites) | `vendor13/offers/Offer7#it` in `vendor13/offers/Offer7` |

**Containers** (since 2026-11-25, `layout.max_container_entries`). A storage root lists only the publisher's record (and the taxonomy's `countries`) and containers. Every other document is in a container for its kind: `products/` (listings, product pages, and a per-product brand's products), `offers/`, `reviews/`, and the taxonomy's `types/` and `features/`. If some publisher has more documents of a kind than the cap (1,000), that kind is spread over numbered sub-containers by the document's number, `features/<n mod buckets>/ProductFeature<n>`; review days are then nested by year (`reviews/2007/2007-03-05`). With the full config: 2 buckets of products (the largest review site has 1,326 product pages), 18 of features, one container of 512 types; no container lists more than 991 documents, and every storage root 2 or 3. rdf-dataset-fragmenter rewrites these IRIs in the publish step (`layout.py`), in every graph, the placements, `links.tsv`, `categories.json` and `markets.json`, so the services, the workload and the reference answers use them too.

*Why:* before, every document sat directly under its storage root. The taxonomy's root listed its 18,008 documents in 16.6 MB, and the review sites' roots up to 1,328 in 1.2 MB, which CSS took 12 and 4 seconds to serve. Every engine that reads a storage root to find its service paid that, and while CSS serialised the taxonomy's root its event loop was blocked for seconds, which made reused connections fail (see the proxy under [Counting requests](#counting-requests)). An engine that follows `ldp:contains` now walks one or two container levels more.

## Data model

- **Generation.** Everything comes from FedShop's own WatDiv templates, run by the benchmark into its own folder; FedShop's datasets are not used or changed.
  - **Product catalog:** FedShop's product template for `brands.products` products (40,000 full, 20,000 small) and `brands.count` producers. Numbers of types and features follow from the catalog size by FedShop's formulas.
  - **Shops and review sites:** FedShop's vendor and rating-site templates, one run per member, against that catalog. Each member deals in the catalog's first `members.pool` products (20,000 full, 200 small): about 1 offer and 5 reviews per product, so not every member sells everything. Offers and reviews per member are drawn like FedShop's `normal_dist` (average 2,000 and 10,000 in the full config, as FedShop's full config), but seeded. A review site has one reviewer per `members.reviews_per_reviewer` reviews.
- **Markets** (`markets`, off by default). Shops, review sites, their reviewers and brands get a home market, a group of countries (`markets.countries`, e.g. US · UK/FR/ES · DE/AT/RU · JP/KR · CN). Members deal only in their market's products, so crawling a whole shop no longer reaches products of nearly every brand.
  - **Brands:** the `markets.global_brands` largest brands are global; the others are dealt out over the markets by size rank, so every market gets a similar mix of big and small brands.
  - **Pools:** each market has a pool of `members.pool / markets.count` products: its own brands' products, plus a share (`markets.global_share`) of the global brands' products, the same ones in every market. A member's WatDiv run deals in the first that many catalog products, and its local product k becomes product k of its market's pool (1:1, so no shop lists a product twice). The listing is named after the product it lists (`vendor13/Product4711`). Per product there are as many offers and reviews as without markets.
  - **Known members** are drawn per market, so every market has known shops and review sites.
  - **Countries:** the records of shops, review sites, reviewers and local brands get a country of their market; global brands keep WatDiv's.
  - **Types** (`brands.type_spread`): every product type is available in one market, two, or all of them, and a product's types (WatDiv's 9) are redrawn from those available in its brand's market; products of global brands get types available everywhere. A query over a type then touches as many markets as the type is available in.
  - `markets.json` lists every publisher's market and every type's markets.
- **Brands.** A brand's product `producer22/products/2005-06#Product77` carries the full BSBM specification: label, comment, types, features, numeric and textual properties, producer. Brand sizes follow rank^-`zipf` (0.8) with at least `min_products`: in the full config 3,295 products for the largest brand and 27 for the smallest, so 20 to 77 documents per brand by month.
- **Listings.** A shop or review site keeps FedShop's local product IRI (`vendor13/Product77`, in its `products/` container: `vendor13/products/1/Product77`) as its listing (or review page). The listing no longer repeats the product; it says `fs:listingOf <producer22/products/2005-06#Product77>`. Offers and reviews point to the listing, as in FedShop, and state their local name (`dcterms:identifier "Offer7"`), from which the product-page layout makes their IRI.
- **Layouts.** Which shops and review sites have which layout is drawn per kind and per known or not (`layout.shops`, `layout.review_sites`), so known and discovered publishers are split alike; brands all have one (`layout.brands`). A layout changes IRIs, not triples, so the services, the workload and the reference answers use the IRIs the documents use:
  - **by day and by month:** the IRIs are minted from the review's `bsbm:reviewDate` and the product's `bsbm:publishDate` (`fedshop/discovery/publishing.py`);
  - **product pages:** rdf-dataset-fragmenter rewrites the offers and reviews to `<listing>#<identifier>` in the graph files, with its `QuadTransformerRemapResourceIdentifier` (`fedshop/discovery/layout.py`), before they are loaded. Reviewers' `foaf:made` links follow.
- **Reviewers.** Reviewer profiles move out of the review sites into `reviewer<k>/profile`. Reviews point to them with `rev:reviewer`, and a profile lists the reviews its reviewer wrote, at any review site, with `foaf:made`.
- **Taxonomy.** FedShop's types and features, without copies, plus every country as `taxonomy/countries#US`. Each type links with `rdfs:seeAlso` to the records of the brands that make it.
- **Links.** `rdfs:seeAlso` between listings of the same product: a shop's listing to `reviews` (2) review pages, a review page to `where_to_buy` (3) listings, a review page to `also_reviewed` (0) other pages. A brand's product links to `brand_where_to_buy` (2) listings and to every review page of the product (`brand_reviews: all`, "reviewed at"). Peers are drawn per listing, seeded. Shops never link to shops, and review sites don't link to each other.
  - **Listings at the brand** (`links.brand_listings`). A traversal engine follows `rdfs:seeAlso` whatever the query, so these links make almost every listing reachable from any product. With `brand_listings`, the brand instead states `<vendor13/Product77#it> fs:listingOf <producer22/products/2005-06#Product77>` for every listing of its product: in its graph (so its service has it) and in the product's document, not in the listing's (which states the same triple itself). An engine following the query's patterns only uses these triples when the query asks for listings (`?listing fs:listingOf …`, with a variable as subject, so the engine follows the listing). The traversal-feasible configuration sets every seeAlso count to 0 with it.
- **Documents for traversal.** Some documents repeat triples their publisher already states in another document, so that a traversal engine following the query's patterns (cMatch: a triple matching a pattern leads to the IRIs in it) gets from one document to the next. The data behind the services doesn't change.
  - **Listings and review pages** repeat `<offer> bsbm:product <listing>` of each of their offers and `<review> bsbm:reviewFor <page>` of each of their reviews, so a reached listing leads to its offers and a review page to its reviews. Product pages hold their offers and reviews already.
  - **Brand records.** A brand's own record (`producer22/Producer22`) repeats `<product> bsbm:producer <record>` of each of its products, as a brand's catalog page lists its range.

`fs:` is `http://fedshop.example.org/vocab#`; everything else is BSBM's vocabulary.

## Reference answers

The reference answer of every instance (`results.csv`) is its answer over all published data, computed on the analysis endpoint with every publisher's graph: a pattern outside `SERVICE` matches any publisher, and a pattern inside a `SERVICE` clause gets what that service holds.

## Serving

| What | Software | Where |
|---|---|---|
| Documents and storage roots | Community Solid Server 7.2.0 (`tools/css`, `css-config.json`), behind the proxy | `http://localhost:3000/` |
| Query services of the known publishers | Virtuoso, container `fedshop-discovery-virtuoso-known` (`docker/virtuoso.yml`), behind the proxy | `http://localhost:343xx/<publisher>/sparql` |
| Query services of the other publishers (discovered) | Virtuoso, container `fedshop-discovery-virtuoso`, behind the proxy | `http://localhost:343xx/<publisher>/sparql` |
| Request counts, CPU and memory per component | the counting proxy (`tools/proxy/proxy.js`) | control API on `http://localhost:3999/` |
| Every publisher's graph, for the analysis only | container `fedshop-discovery-virtuoso`, not proxied | `http://localhost:8891/sparql` |

- **Documents.** rdf-dataset-fragmenter 2.10.0 (`tools/fragmenter`) writes them with its subject strategy: each triple goes to the document of its subject. Triples that go in another document than their subject's (`placements.nq`: the repeated triples for traversal) are placed in one more fragmenter run, with a strategy that sends each quad to the document named by its graph (`tools/fragmenter/place.js`).
- **Storage roots.** Each publisher's directory is a container. Its `.meta` types it as `pim:Storage` (CSS advertises that with `Link: <…pim/space#Storage>; rel="type"`) and names its service with `void:sparqlEndpoint`. CSS lists the documents with `ldp:contains`.
- **The server root** (`/`) is not readable, so it can't be used as an index of all storages.
- **Query services.** Each service is a Virtuoso virtual endpoint whose default graph is its publisher's graph, built the way FedShop builds its member endpoints. Its data equals the union of its publisher's documents. Since 2026-12-01 the services of a container share one port and are told apart by host name (see "Counting requests"); before, each listened on its own port, as FedShop's do. *Why:* Virtuoso watches its sockets with `select()`, which handles at most 1024 (`FD_SETSIZE`, fixed when Virtuoso is compiled), so with 4 times the pods (1680 services in the main container) it failed with `Exceeded maximum number of FD_SETSIZE` and crashed on start. The engines see the same URLs, and the services already shared the container's HTTP threads; only how Virtuoso finds the service changed.
- **Containers.** Two Virtuoso containers, so CPU and memory can be told apart: `fedshop-discovery-virtuoso-known` holds the known publishers' graphs and serves their services; `fedshop-discovery-virtuoso` holds every publisher's graph (the analysis endpoint) and serves the discoverable publishers' services. They run next to FedShop's own containers, on their own ports (isql 1112 and 1113, HTTP 8891 and 8892, services on 8893 and 8894 behind the proxy), and never touch them. Their connection limits are raised (64 HTTP threads, 64 idle keep-alive connections): at Virtuoso's defaults (20 threads, 10 idle keep-alive connections) reused connections are dropped without notice, and engines fail with errors like "fetch failed".

### Counting requests

The proxy holds the public ports: 3000 for documents and every service's port from 34300. The Solid server listens on its public port + `proxy.port_offset` (13000), and the services of each Virtuoso container share one port (`virtuoso.service_port` 8893 and `known_service_port` 8894), each under its own host name, `service-<public port>`: the proxy forwards a service's requests with that `Host` header, by which Virtuoso picks the service and its default graph. So every engine reaches them only through the proxy and is counted the same way, whatever it is written in. Requests are forwarded as they arrive, nothing waits in the proxy; requests to Virtuoso and to the Solid server go over a fresh connection each, without a limit on how many are open. (Before 2026-11-20 the proxy opened at most 64 connections to the Solid server and held further document requests back until one was free, out of sight of both the engine and the server; results measured before then include that wait.) (Before 2026-11-25 the proxy reused connections to the Solid server. While the server's event loop was blocked, for example for several seconds when it serialised the taxonomy's storage root, an 18,008-entry container listing of 16.6 MB, the keep-alive timeouts of idle connections expired, and the server then closed them before reading the requests sent on them meanwhile. The proxy answered those with 502, in bursts of 50–60 document requests. An engine that skips failed requests then misses the rows in those documents: q04 lost one of its 20 rows in about 1 of 6 runs on 2026-11-24/25. Results measured before then can include such failures, counted as `errors` in the proxy statistics.)

The services' ports listen on every address of the proxy's network interfaces, loopback included, rather than on all addresses at once. *Why (since 2026-11-30):* the service ports lie in Linux's ephemeral range (32768–60999), and in a container on a user-defined Docker network, Docker's DNS server already listens on 127.0.0.11 at a random port of that range. A listener on all addresses then fails on that port with `EADDRINUSE`, which happened in about 1 of 60 proxy starts (440 of some 28,000 ports) and stopped the full experiment of 2026-11-25 at its second combination; a listener on the interfaces' addresses does not, as 127.0.0.11 is none of them.

Every request is counted by source and by kind:

| | Values |
|---|---|
| Source | `known`: a publisher in the known set (the known publishers by default, or the publishers a query's `SERVICE` clauses name); `discovered`: any other publisher; `other`: no publisher (the server root) |
| Kind | `document`, `storage-root` (`/<publisher>/`), `container` (another path ending in `/`), `server-root` (`/`), `sparql` (a query service) |

`GET /stats` gives the counts since the last reset: `total`, `known_sources`, `discovered_sources` and `other`, each with requests, bytes, errors (status 500 and up: the server failed or broke its answer off) and aborted (status 499: the engine closed the connection before the answer ended) per kind, plus counts per publisher. *Why `aborted` (since 2026-11-30):* such an answer is lost to the engine, which skips it with `--lenient`, but was counted as neither an error nor a success; q15 instance 0 lost half its rows in 1 of 6 runs of the full experiment of 2026-11-25 without any request error. So requests to known sources against discovered ones are `known_sources.requests` and `discovered_sources.requests`, and the discovery work itself (documents and storage roots) against querying (`sparql`) is the split by kind.

```bash
curl -X POST localhost:3999/reset -d '{"label": "q07-2", "known": ["vendor13", "ratingsite2"]}'   # before an instance
curl localhost:3999/stats                                                                     # after it
```

`serve --request-log requests.jsonl` also writes every request as one JSON line, when it finishes (the fields are documented at the top of `tools/proxy/proxy.js`):

| Field | Meaning |
|---|---|
| `label`, `method`, `url`, `publisher`, `kind`, `source` | what was asked, and of whom |
| `t` | when the proxy received (and forwarded) it, epoch ms |
| `status`, `bytes`, `ms` | the answer, and ms until it ended |
| `headers_ms`, `first_byte_ms` | ms until the answer's headers and its first byte: how long the server took before it began to answer |
| `in_flight` | requests to the same server (the Solid server, or one Virtuoso container) still open when this one arrived |
| `query_form`, `query`, `query_chars` | for services: `SELECT`/`CONSTRUCT`/`ASK`/`DESCRIBE`, the query's text (cut at the proxy map's `log_query_chars`, default 4096) and its full length |

With the query text, an engine's sub-queries can be told apart (for example a delegated sub-query from a single pattern), and with `headers_ms`, `in_flight` and the engine's own timeline, a slow answer can be split into waiting in the engine, at the server and in transfer. Without a request log the proxy reads no request bodies. The `headers_ms` to `query_chars` fields were added on 2026-11-20.

### CPU and memory per component

`GET /stats` also has `resources`: CPU and memory since the last reset for each component, so they can be attributed to the instance that ran between `POST /reset` and `GET /stats`.

| Component | What is measured |
|---|---|
| `css` | the Solid server's process: CPU of all its threads, resident memory |
| `known_endpoints` | the known container's cgroup: CPU, memory (`memory.current` − `inactive_file`, as `docker stats` reports it) |
| `discovered_endpoints` | the main container's cgroup, the same way |
| `proxy` | the proxy itself, including its own sampling (about 2% of a core at 50 ms) |

For each: `cpu_seconds` and `cpu_percent.avg` are exact, from the CPU counters read at the reset and at `/stats`, so even an instance of a few milliseconds is measured (tested: 20 ms of work measured as 0.0206 s). `cpu_percent.min`/`max` and `memory_bytes.min`/`max`/`avg` come from samples every `proxy.sample_ms` (50 ms), plus one at the reset and one at `/stats`; `samples` says how many. A peak shorter than the interval can be missed by min/max, never by the totals. 100% CPU is one core. `GET /stats?samples=1` adds every sample (`series`).

## How an engine finds things

An engine is given a query. Its `SERVICE` clauses name the endpoints the user knows (known publishers: half of the shops and review sites). The engine gets no list of endpoints and discovers the rest from the data:
- **A publisher's record leads to its storage.** Its `pim:storage` names the storage root, which lists every document (`ldp:contains`) and names the service, if any. The templates reach the record of every entity they use: a product's `bsbm:producer`, an offer's `bsbm:vendor`, a review's `dc:publisher`, a review's `rev:reviewer`.
- **Any IRI leads to its storage**, also without the record: dereference it at CSS and walk up to the storage root. With `layout.dataset_links`, without walking up: every document links to its storage root (`<vendor13/products/0/Product42> void:inDataset <vendor13/>`). The root's own representation holds what its `.meta` says (`pim:Storage`, `void:Dataset`, `void:sparqlEndpoint`), as CSS includes a container's metadata in it, so a client never needs to fetch the `.meta` itself.
- **A product leads to other members.** Through the `rdfs:seeAlso` links of reached listings, and of the brand itself, it leads to the other shops' and review sites' listings of that product. With `links.brand_listings`, through the brand's `fs:listingOf` triples instead, for queries that ask for listings.
- **A listing leads to its offers, a review page to its reviews.** Through the repeated `bsbm:product` and `bsbm:reviewFor` triples, which match the queries' patterns.
- **A reviewer leads to their reviews.** Their profile's `foaf:made` triples, for queries that ask for a reviewer's reviews.
- **A brand leads to its products.** Its record's `bsbm:producer` triples match patterns like `?product bsbm:producer ?producer`.
- **A type leads to its products.** The taxonomy's type links to the records of the brands that make it, and so to their storages. The taxonomy is a vocabulary published as documents only, without a service, so its types and features are always dereferenced.

So an engine can answer a query either from documents alone, following links (up to every document of the publishers it reaches), or by finding the services and sending them sub-queries.

## Workload

Templates in `queries/`, with `{{Name}}` placeholders. q01–q12 follow FedShop's templates; q13–q16 are new.

**Publisher patterns.** Every template also asks for the publisher of each entity it uses from another storage (`?product bsbm:producer ?brand`, `?offer bsbm:vendor ?vendor`, `?review dc:publisher ?site`), as SolidBench's queries go through a person's profile. Every entity has exactly one publisher and these variables aren't projected, so the answers don't change; the patterns make a traversal engine reach each publisher's record, and so all of its documents.

**Known and open parts.** The part of a query whose sources the user knows sits in `SERVICE` clauses on known publishers' endpoints (`{{Shop}}`, `{{Site}}`), as in FedShop's reference source assignment (RSA) queries. The rest names no source: the engine has to find it, through documents and links or through the services of the publishers it discovers. Federation over the known part is therefore a few targeted requests, and the work that varies is discovery and delegation to discovered services.

| Query | Kind | Known part (`SERVICE`) | Open part |
|---|---|---|---|
| q01 | analytical | – | products of a type above a numeric bound, offered somewhere |
| q02 | lookup | feature labels (taxonomy) | one product's details, at its brand |
| q03 | analytical | – | products of a type within two numeric bounds, offered somewhere |
| q04 | analytical | – | products of either of two types, each with its own bound, offered somewhere |
| q05 | analytical | – | products of the same type with close numeric values |
| q06 | analytical | my shop's products and prices | those whose label contains a word |
| q07 | product | my shop's offers for a product still valid at a date, if any (my shop is in the US) | its label, its reviews at every site with reviewer names, if any |
| q08 | product | – | a product's English reviews at every site, with reviewers |
| q09 | lookup | a review at my review site | its reviewer's name and country |
| q10 | product | – | a product's offers at every shop from vendors in the US, delivered within 3 days and still valid at a date |
| q11 | control | everything my shop says about an offer | – |
| q12 | lookup | an offer at my shop, its vendor | the product's label, at its brand |
| q13 | analytical | – | the other products of a product's brand, with their offers |
| q14 | analytical | – | well-rated reviews of other products of the same type |
| q15 | product | my shop's offer for a product, its vendor's country | reviews of the product by reviewers from that country |
| q16 | analytical | my shop's products and prices | the well-rated reviews of those of a type |

Each template's header gives its kind, the range of answer sizes (`# rows:`) and how many publishers outside its `SERVICE` clauses an answer must involve (`# discovered:`). Values are chosen per template from the data, seeded, aiming at that range: thresholds come from the values of the products they filter, rating bounds from the rating distribution, and the multi-member templates use products with enough reviews or offers. Every candidate is run once with each pattern in its own `GRAPH ?g`, which tells which publisher supplied each pattern. A candidate is kept when:
- **Its answer size is within range.**
- **It needs discovery** (except q11, the control): part of the answer needs a publisher the query doesn't name, is reachable, and involves at least `discovered` such publishers.

With markets, the templates over a product type (q01, q03, q04, q14, q16) take their types in turns by spread: a type of one market, of two, of all, and again. Their instances so touch one market, two or all of them; q04's second type is one available where the first is. `analysis.json` reports `markets_in_answer` and `markets_touched` (the global brands not counted).

Delegation gains are reported, not selected on: for every service sub-query in the answer, the matches of its patterns one by one divided by the solutions of the sub-query as a whole.

The numbers below are from the full config before the 40,000-product catalog, the layouts and the publisher patterns; they are to be rebuilt.

The full config gives 80 instances (5 per template): 40 hybrid-join, 35 discovery-only and 5 known-only (q11).

| Template | Rows | Publishers beyond the named ones | Median best gain (where) |
|---|---|---|---|
| q01 / q03 / q04 / q05 | 20–81 / 56–82 / 34–54 / 24–144 | 29–112 | 942× / 670× / 2,350× / 1,545× (brands) |
| q06 | 10–18 | 14–29 | – |
| q07 / q08 | 10–26 / 10–14 | 18–24 | 21,766× / 32,668× (review sites) |
| q10 | not rebuilt yet | | |
| q13 | 59–345 | 20–21 | 3× |
| q14 / q16 | 24–88 / 10–35 | 14–54 | 133× / 31× (review sites) |
| q15 | 6–18 | 11–30 | 2,601× (review sites) |
| q02, q09, q12 (lookups) | 1–72 | 1–5 | – |
| q11 (control) | 9 | 0 | – |

## Pipeline

Run every command from the FedShop root. Each step is one self-contained command that names its config; it reads the outputs of the steps before it and the parameters listed below. `uv run fedshop-discovery all <config>` runs steps 1–7 in one go.

**Once:** build FedShop's WatDiv generator and install the two Node tools.

```bash
scripts/build-watdiv.sh
(cd experiments/bsbm/discovery/tools/css && npm ci)
(cd experiments/bsbm/discovery/tools/fragmenter && npm ci)
```

**Generation**, with the full config (for development, use `experiments/bsbm/snakefile/config_small.yaml` instead):

```bash
# 1. Product catalog: FedShop's product template, once (--force regenerates) -> catalog/
uv run fedshop-discovery catalog experiments/bsbm/snakefile/config.yaml

# 2. Shops and review sites: FedShop's vendor and rating-site templates, one run per member;
#    existing members are kept (--force regenerates) -> members/
uv run fedshop-discovery members experiments/bsbm/snakefile/config.yaml

# 3. Publishers: FedShop's data restructured into publishers, links, placements, categories, and
#    the product pages' IRIs rewritten with rdf-dataset-fragmenter (layout/)
#    -> data/known/, data/discoverable/, publishers.json, links.tsv, placements.nq, categories.json
uv run fedshop-discovery publish experiments/bsbm/snakefile/config.yaml

# 4. Query services: (re)create the Virtuoso container from data/ (needs Docker)
uv run fedshop-discovery load experiments/bsbm/snakefile/config.yaml

# 5. Documents: rdf-dataset-fragmenter, plus the storage roots' metadata -> web/
uv run fedshop-discovery fragment experiments/bsbm/snakefile/config.yaml

# 6. Workload: instantiate the templates, analyse and select the instances, each with its plain
#    form (starts Virtuoso) -> workload/, workload-summary.csv, sources/
uv run fedshop-discovery build-workload experiments/bsbm/snakefile/config.yaml
```

**Serving** the documents and services behind the counting proxy (keeps running; starts the Virtuoso container if needed):

```bash
uv run fedshop-discovery serve experiments/bsbm/snakefile/config.yaml --log-level warn
```

`fedshop-discovery check <config> query.sparql` analyses any query. FedShop's own data and Virtuoso containers are not used.

**Overrides.** `fedshop-discovery --overrides file.yaml <step> <config>` merges the YAML file (keys of the `discovery` section) over the config; `--overrides` can be repeated and is applied in order. Give the same overrides to every step.

### Parameters

Every parameter comes from the config's `discovery` section. These are the values that give the benchmark described here; a key left out of the config falls back to `DEFAULTS` in `fedshop/discovery/common.py`, which are the full values. Step 6 also needs the Virtuoso ports of step 4.

| Key | Full | Small | Read by | Meaning |
|---|---|---|---|---|
| `workdir` | `benchmark/discovery` | `benchmark/discovery-small` | all | outputs, under `experiments/bsbm/` |
| `base_url` | `http://localhost:3000/` | same | publish, fragment, build-workload, serve | storage root of each publisher: `<base_url><publisher>/` |
| `brands.products` | 40,000 | 20,000 | catalog, publish | products in the catalog, over all brands (a changed size needs `catalog --force`) |
| `brands.count` | 400 | 40 | catalog, publish | brands (FedShop's `producer_n`) |
| `brands.zipf` | 0.8 | same | publish | brand size ∝ rank^-zipf |
| `brands.min_products` | 20 | same | publish | products of the smallest brand |
| `brands.seed` | 42 | same | publish | product → brand assignment |
| `brands.type_spread` | – | same | publish | with markets: shares of types available in 1, 2, … markets or `all`, e.g. `{1: 0.6, 2: 0.3, all: 0.1}` |
| `services.select` | `largest` | same | publish | how the discoverable brands, shops and review sites with a service are chosen, per kind. `largest`: the largest ones (by products, offers or reviews), the share of their number. `data`: in a seeded random order, as many as it takes to hold the share of the kind's products, offers or reviews (overshooting by less than one publisher); a larger share keeps every service of a smaller one. Known shops and review sites always have a service, the taxonomy and reviewers never |
| `services.brands` | 0.25 | same | publish | share of the brands (`largest`) or of their products (`data`) with a service |
| `services.shops` | 1 | same | publish | share of the discovered shops, or of their offers, with a service |
| `services.review_sites` | 1 | same | publish | share of the discovered review sites, or of their reviews, with a service |
| `services.seed` | 42 | same | publish | the order of `data` (one per kind) |
| `members.shops` | 20 | 20 | members, publish | shops (`vendor0`…) |
| `members.review_sites` | 20 | 20 | members, publish | review sites (`ratingsite0`…) |
| `members.pool` | 20,000 | 200 | members, publish | the catalog's first products, which members deal in |
| `members.offers` | 2,000 | 20 | members | average offers per shop (`normal_dist(3, 1, avg)`) |
| `members.reviews` | 10,000 | 100 | members | average reviews per review site |
| `members.reviews_per_reviewer` | 20 | same | members | reviewers per site = reviews / this |
| `members.seed` | 42 | same | members | each member's offer or review count |
| `known.ratio` | 0.5 | same | publish | share of shops and of review sites known up front |
| `known.members` | – (drawn) | same | publish | an explicit list of known shops and review sites instead of drawing them |
| `known.seed` | 42 | same | publish | which shops and review sites are known |
| `layout.shops.product_pages` | 1 | 0.5 | publish | share of shops, known and not, with product pages; the rest a document per offer |
| `layout.review_sites.product_pages` | 0.5 | same | publish | share of review sites, known and not, with product pages |
| `layout.review_sites.by_day` | 0.5 | 0 | publish | share of review sites, known and not, with a document per review date; the rest a document per review |
| `layout.brands` | `by-month` | `per-product` | publish | a document per publish month, or per product |
| `layout.max_container_entries` | 1,000 | same | publish | the most documents a container lists before its kind is spread over numbered sub-containers (see Containers) |
| `layout.dataset_links` | false | same | fragment | every document links to its publisher's storage root with `void:inDataset`, and the root is a `void:Dataset` |
| `layout.seed` | 42 | same | publish | which shops and review sites have which layout |
| `links.reviews` | 2 | same | publish | shop listing → review pages |
| `links.where_to_buy` | 3 | same | publish | review page → shop listings |
| `links.also_reviewed` | 0 | same | publish | review page → other review pages |
| `links.brand_where_to_buy` | 2 | same | publish | brand product → shop listings |
| `links.brand_reviews` | `all` | same | publish | brand product → review pages |
| `links.brand_listings` | false | same | publish | the brand states `<listing> fs:listingOf <product>` for every listing of its products |
| `links.seed` | 42 | same | publish | peers per listing |
| `markets.count` | 1 (none) | same | members, publish | markets; members deal in `members.pool / count` products (a change needs `members --force`) |
| `markets.countries` | – | same | publish | one list of country codes per market |
| `markets.global_brands` | 0 | same | publish | largest brands sold in every market |
| `markets.global_share` | 0 | same | publish | share of a market's pool from the global brands |
| `markets.seed` | 42 | same | publish | pools' order, countries, types' markets |
| `virtuoso.compose_file` | `discovery/docker/virtuoso.yml` | same | load, and steps that start Virtuoso | |
| `virtuoso.container` | `fedshop-discovery-virtuoso` | same | load, serve | every graph (analysis) and the discovered services |
| `virtuoso.isql_port` / `http_port` | 1112 / 8891 | same | load, build-workload, check | |
| `virtuoso.known_container` | `fedshop-discovery-virtuoso-known` | same | load, serve | the known publishers' graphs and services |
| `virtuoso.known_isql_port` / `known_http_port` | 1113 / 8892 | same | load, check | |
| `virtuoso.external` | false | same | load, build-workload, check | the containers are run by someone else (jbr): steps only wait for them |
| `virtuoso.host` / `known_host` | `localhost` / `localhost` | same | build-workload, check, serve | where the containers are reached |
| `virtuoso.wait_timeout` | 600 | same | steps that start Virtuoso | seconds to wait for the containers |
| `virtuoso.first_service_port` | 34300 | same | publish, load, serve | public port of the first shop, review site or brand; every one of them has its own port, also without a service, so an endpoint's URL doesn't depend on which others run one |
| `css.port` / `css.config` | 3000 / `discovery/css-config.json` | same | serve | public port of the documents |
| `virtuoso.service_port` / `known_service_port` | 8893 / 8894 | same | load, serve | the port all services of the main / known container listen on, behind the proxy |
| `proxy.port_offset` | 10000 | same | serve | the Solid server listens on its public port + this |
| `proxy.control_port` | 3999 | same | serve | `GET /stats`, `POST /reset` |
| `proxy.sample_ms` | 50 | same | serve | CPU and memory sampling interval, for min and max |
| `workload.templates_dir` | `discovery/queries` | same | build-workload | |
| `workload.per_template` | 5 | same | build-workload | instances kept per template |
| `workload.max_candidates` | 40 | same | build-workload | candidates tried per template |
| `workload.max_rows` | 100,000 | same | build-workload | candidates with more derivations than this are skipped |
| `workload.seed` | 42 | same | build-workload | value selection per template |

The WatDiv runs (steps 1–2) also read FedShop's `generation.schema.{product,vendor,ratingsite}` sections of the same config, for the templates and their word counts; the counts above override theirs, and FedShop's numbers of product types and features follow from `brands.products` by its formulas.

| | Full config | Small config |
|---|---|---|
| Time | ≈30 min (catalog and members 5, publish 2, load 2, fragment 15, workload 3) | ≈1 min |
| Disk | ≈10.6 GB (catalog 2.5, members 2.1, data 1.5, placements 0.45, documents 4.0, plus Virtuoso) | ≈0.7 GB |
| Triples / documents / services | 8,758,874 / 759,900 (280,923 of them category pages) / 141 | not rebuilt yet |

The Virtuoso containers hold one config at a time: `load` switches, and `build-workload` and `check` refuse to run when they hold another config's data. Outputs go to `benchmark/discovery` (full) and `benchmark/discovery-small`.

## Running with jbr

The npm package `@rubeneschauzier/fedshop-discovery` (its own project, `jbr-experiment-fedshop-discovery`) is a [jbr](https://github.com/rubensworks/jbr.js) experiment type for this benchmark: `jbr prepare` generates it and `jbr run` runs the workload against an engine hook, with correctness, request counts and CPU and memory per component for every query. It runs the generator image, built from this repository with `docker/Dockerfile-generator` and published, by digest:

```bash
docker build -f experiments/bsbm/discovery/docker/Dockerfile-generator -t <registry>/fedshop-discovery-generator:<version> .
```

Every step runs in containers on one Docker network:

- **Data and documents:** `catalog`, `members`, `publish`, `fragment`, and `load-scripts`, which writes the loading of both Virtuoso containers as `initdb.d` scripts (`virtuoso/<main|known>/load.sql`) instead of loading them with `docker exec`.
- **Query services:** both Virtuoso containers load their graphs on first start, from those scripts.
- **Workload:** `build-workload` with `virtuoso.external`, against the containers by name, and `serving-plan`, which writes `serving.json`: the Solid server's command and the proxy's map, so the experiment serves the benchmark without reading the config itself.

`base_url` names the proxy's container (`http://fedshop-proxy:3000/`), so the IRIs, the storage roots' service links and the queries' `SERVICE` clauses all resolve to the proxy on that network. See the package's README for its parameters and outputs.

## Running an engine

The benchmark has no runner of its own; runners live in their own project. What an engine gets per instance (`workload/<query>/instance_<i>/`):

- **The query.** `injected.sparql`: its `SERVICE` clauses name the endpoints the user knows. Seeds for traversal are the query's own IRIs. No endpoint list is given.
- **Or its plain form.** `plain.sparql` is the same query without `SERVICE` clauses, for engines that select sources themselves: give them the known endpoints (`sources/known-endpoints.tsv`) and the seeds. Without `SERVICE`, a pattern matches any publisher, so the plain form has its own answer, `plain-results.csv`; where `SERVICE` named "my shop" (q06, q07, q15, q16) it is larger.
- **The reference answer.** `results.csv` (or `plain-results.csv`). Compare answers as sets: publishers with a service serve every triple twice, from their service and from their documents, so an engine that merges sources as a bag repeats rows. All templates are `SELECT DISTINCT`.
- **Request counts.** Before an instance, `POST /reset` on the proxy's control port with the instance as label and, for the `SERVICE` form, the publishers its `SERVICE` clauses name as `known`; after it, `GET /stats` (see Serving).

## Outputs (`experiments/bsbm/benchmark/discovery/`)

| File | Content |
|---|---|
| `catalog/` | the WatDiv run for the product catalog (products, producers, types, features); generation only |
| `members/` | the WatDiv runs for the shops and review sites; generation only |
| `data/known/` | the known publishers' triples: `shops/`, `review-sites/` |
| `data/discoverable/` | the other publishers' triples: `taxonomy.nt`, `shops/`, `review-sites/`, `producers/`, `reviewers/` |
| `publishers.json` | every publisher: kind, known or not, layout (shops, review sites and brands), storage, graph file, service and endpoint, triples |
| `layout/` | the fragmenter run that rewrote the product pages' IRIs: its config, input and output; generation only |
| `links.tsv` | every link: product, publisher, from, peer, to, via (`seeAlso`, or the brand's `listingOf`) |
| `markets.json` | every publisher's market and every product type's markets |
| `placements.nq` | triples placed in another document than their subject's, with that document as graph |
| `categories.json` | every product type and the brands with a category page for it |
| `web/` | the documents CSS serves, by URL path (not split: IRIs don't tell known from discoverable) |
| `sources/` | the known endpoints (`known-endpoints.tsv`, `known-fedx.ttl`); `discoverable-storages.tsv` is for analysis only |
| `workload/<query>/instance_<i>/` | `injected.sparql`, `results.csv`, `reachable.csv`, `analysis.json`; `plain.sparql`, `plain-results.csv` |
| `proxy.json` | the proxy's ports and publishers, written by `serve` |
| `workload-summary.csv` | every candidate, kept or not, and why |

## Deviations from FedShop

**Data**
- **One description instead of copies.** FedShop gives every shop and review site a full copy of each product, producer, feature and type, linked to a global IRI with `owl:sameAs`. Here each is described once, products by their brand and types and features by the taxonomy; members keep only a listing with `fs:listingOf`. In the small config, for FedShop's 200 products and what they use, 70,069 copied triples became 8,752.
- **New members.** Brands (400) and a taxonomy, which FedShop doesn't have as members. Reviewers become members of their own.
- **Own generation.** The benchmark runs FedShop's templates itself, with seeded offer and review counts. Shops and review sites have FedShop's full per-member rates, but there are 20 of each (FedShop's batch 1) instead of FedShop's 100.
- **A smaller pool, a larger catalog.** Shops and review sites deal in 20,000 products instead of FedShop's 200,000, which keeps about 1 offer and 5 reviews per product with 20 members of each kind. Brands publish 40,000 products, half of them sold nowhere.
- **New brands.** Products are given to 400 brands by a Zipf distribution, instead of FedShop's producer assignment. WatDiv only writes the producer records its own draws use, so a brand without one borrows another's properties.
- **Markets** (when on). Members deal in their market's products and records get their market's countries, instead of FedShop's single pool and independently drawn countries. With `brands.type_spread`, product types are no longer WatDiv's independent draw: they are redrawn from the types available in the brand's market.
- **Links and category pages are new.** FedShop has no links between members and no documents.
- **IRIs.** All IRIs move under `http://localhost:3000/<publisher>/`, and entities get hash IRIs (`<document>#it`), apart from their documents; countries move into the taxonomy. Offers and reviews of product pages become `<listing>#Offer7`.
- **Identifiers.** Offers and reviews gain `dcterms:identifier` with their FedShop local name.
- **Literals.** Dates gain their time of day (FedShop's `"2008-04-22"^^xsd:dateTime` is not a valid dateTime) and prices become `xsd:decimal` instead of `xsd:double`, without trailing zeros (`"8325.70"` is written `"8325.7"`, as Virtuoso writes it). That way documents and Virtuoso write every triple the same way, and an engine that reads a triple from both gets one term.

**Federation**
- **Known sources in `SERVICE` clauses instead of a fixed federation.** Only part of the federation is known up front: half of the shops and review sites. The taxonomy has no service and is reached through its documents. A query names the ones it uses in `SERVICE` clauses, as FedShop's RSA queries do; everything else is discovered.
- **Documents next to services.** Every member publishes documents (CSS). Brands without a service and reviewers have documents only.
- **One federation size per build.** The benchmark builds one federation in its own Virtuoso container, not FedShop's 10 growing batches and batch containers; a larger federation is another build with more members.
- **Requests counted by source.** Like FedShop's proxy, the benchmark's proxy counts every engine's requests, and it also tells known from discovered sources and documents from services.

**Queries**
- **Rewritten templates.** q01–q12 are rewritten: `?local owl:sameAs <global>` becomes `?listing fs:listingOf <product>`, specification patterns move to the brand's product, and the known part goes in `SERVICE` clauses.
- **Tied to what shops sell.** q01, q03 and q04 also require the product to be offered by some shop, and q06 to be offered by my shop. q06 names my shop's vendor record as a constant (`?offer bsbm:vendor <vendor13/Vendor13#it>`), so its plain form has a document to start from.
- **Features.** In this data a product's features are independent of its types, so a type plus two or three features leaves at most one product. q01, q03 and q04 select by type and numeric bounds instead, and q05 asks for the same type instead of a shared feature. Its windows are ±120 and ±170 instead of ±20 and ±70.
- **q07** is FedShop's q07 with `fs:listingOf` for `owl:sameAs`, its offers part in `SERVICE` on my shop, which is a US shop so that FedShop's fixed US applies to it; `currentDate` is chosen as FedShop chooses it, below the end of validity of one of my shop's offers. As in FedShop, its products have offers, so both `OPTIONAL`s match; **q10** is FedShop's q10 with `fs:listingOf` for `owl:sameAs` and the US as `{{Country}}`; it names no shop, so it has no `SERVICE`, and `currentDate` is chosen the same way, below the end of validity of one of its offers.
- **q09** also asks for the reviewer's name and country, so it crosses into the reviewer's storage.
- **Sets, not bags.** Every template is `SELECT DISTINCT` (sources overlap), and `LIMIT`/`OFFSET` are dropped: answers are compared as complete sets, which also gives throughput curves. Time to the first *k* results can be read off a run instead.
- **No `ORDER BY`.** Without `LIMIT` it only orders the output, and it would block streaming: an engine could emit nothing before it has everything.
- **No negation, no `OPTIONAL` that rarely matches** (since 2026-11-20). Under link traversal, an answer row that an `OPTIONAL` does not match, or that a negation keeps, can only be emitted once traversal has ended, since a later document could still hold a match. Such parts hold back results for every engine alike, and so hide differences in when results arrive, as `ORDER BY` would. Removed:
  - **q03:** FedShop's "that lack a given feature" (`OPTIONAL { ?product bsbm:productFeature <{{ProductFeature}}> . ?product rdfs:label ?testVar }` with `FILTER (!bound(?testVar))`). Its numeric filters stay. The sampler still draws the feature, which the template no longer uses, so the seeded thresholds are unchanged.
  - **q02:** the `OPTIONAL`s on `bsbm:productPropertyTextual4` and `bsbm:productPropertyTextual5`, and their variables. In the reference answers of the five instances, `productPropertyTextual4` matched in one and `productPropertyTextual5` in three; as q02 asks about one product, a single unmatched `OPTIONAL` held back its whole answer. The `OPTIONAL` on `bsbm:productPropertyNumeric4` matched in all five and stays.

  Filters stay: they are decided per row, so they do not block streaming.
- **New templates.** q13–q16 are new.

**Workload**
- **Own value selection.** Values come from this benchmark's own selection on the new data, not from FedShop's query generator.
- **New selection rules.** Instances are kept by answer size, need for discovery and the number of publishers involved, the same rules for every template. Delegation gains are reported only.

## TODO

- **Rebuild the numbers.** Cached specs (copies of a brand's spec, some stale, held by shops and review sites) have been removed, and q02 and q05 no longer pick products by them. The workload results and the data sizes in this README are from the build that still had them. q02 and q03 have also lost their non-streaming parts since (see Deviations from FedShop, Queries).

- **Oracle federation baseline.** Give a federation engine (FedX, and the existing federation approaches, most of which are in Comunica) every discovered publisher's endpoint up front: the federation cost if discovery were free. The publishers each answer needs are in `analysis.json` (`storages_in_answer`). Publishers without a service (small brands, reviewers) have no endpoint, so queries that need them can't be answered this way; give their documents as sources, or report those queries separately.

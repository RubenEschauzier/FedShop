# Configuration

[Back to the overview](../README.md)

The `discovery` section of the FedShop configuration holds all parameters:

| File | Scale |
|---|---|
| [`config.yaml`](../../snakefile/config.yaml) | the default scale: 1,961,914 triples over 1,484 stores |
| [`config_small.yaml`](../../snakefile/config_small.yaml) | a small version with the same structure, for development: 203,041 triples over 177 stores, and 74 query instances (q06 has 4 and q15 has none) |

To change parameters without editing these files, put the changed keys in a YAML file and give it to every command:

```bash
uv run fedshop-discovery --overrides my-changes.yaml all experiments/bsbm/snakefile/config.yaml
```

## Generation steps

`fedshop-discovery all <config>` runs these steps in order. Each can also be run by itself.

| Step | Does | Writes |
|---|---|---|
| `catalog` | generates the products, types and features with WatDiv | `catalog/` |
| `members` | generates the shops and review sites with WatDiv | `members/` |
| `publish` | divides the data over the stores and adds the links | `data/`, `publishers.json`, `links.tsv`, `placements.nq` |
| `load` | loads the endpoints into two new Virtuoso containers | |
| `fragment` | writes the documents and storage roots | `web/` |
| `build-workload` | selects the query instances and computes the reference answers | `workload/`, `sources/` |

`catalog` and `members` keep existing output. After changing their parameters, run them with `--force`. The Virtuoso containers hold the data of one configuration at a time, and `load` replaces it.

On a virtual machine with 8 cores, the default scale takes about 15 minutes and 3.4 GB of disk space, and the small configuration about 3 minutes and 0.4 GB. The Virtuoso databases are not included in these sizes.

## Parameters

| Key | Default scale | Small | Meaning |
|---|--:|--:|---|
| `base_url` | `http://localhost:3000/` | same | the start of every IRI |
| **Stores** | | | |
| `members.shops`, `members.review_sites` | 20, 20 | same | shops and review sites |
| `members.pool` | 10,000 | 1,000 | products that shops and review sites deal in |
| `members.offers` | 1,000 | 100 | average number of offers that WatDiv draws per shop. About half of them are complete and published. |
| `members.reviews` | 5,000 | 500 | the same, for the reviews of a review site |
| `members.reviews_per_reviewer` | 100 | same | drawn reviews per reviewer |
| `brands.count` | 400 | 40 | brands |
| `brands.products` | 30,000 | 3,000 | products over all brands |
| `brands.zipf`, `brands.min_products` | 0.6, 20 | same | the size of a brand is proportional to rank<sup>-zipf</sup>, with a minimum |
| **Known stores and endpoints** | | | |
| `known.ratio` | 0.5 | same | share of the shops and review sites that engines know |
| `services.brands`, `.shops`, `.review_sites` | 1.0 | same | share of the discovered stores that have an endpoint. Known stores always have one. |
| `services.select` | `data` | same | `data`: the share counts products, offers or reviews. `largest`: the share counts stores, starting from the largest. |
| **Markets** | | | |
| `markets.count`, `markets.countries` | 5 | same | markets and their countries |
| `markets.global_brands`, `markets.global_share` | 0, 0 | same | brands that are sold in every market, and their share of a market's products |
| `brands.type_spread` | 60/30/10% | same | share of the product types that occur in one, two and all markets |
| **Documents and links** | | | |
| `layout.shops.product_pages` | 1.0 | same | share of the shops with a page per product. The others have a document per offer. |
| `layout.review_sites.product_pages`, `.by_day` | 0.5, 0.5 | same | share of the review sites with a page per product, and with a document per day. The others have a document per review. |
| `layout.brands` | `by-month` | same | a document per month, or `per-product` |
| `layout.dataset_links` | true | same | documents link to their storage root |
| `layout.max_container_entries` | 1,000 | same | most documents in one container |
| `links.brand_listings` | true | same | brands link products to their listings |
| `links.reviews`, `.where_to_buy`, `.also_reviewed`, `.brand_where_to_buy`, `.brand_reviews` | 0 | same | number of extra `rdfs:seeAlso` links between listings. These are off, because many traversal engines follow them for every query. |
| **Workload** | | | |
| `workload.per_template` | 5 | same | instances per template |
| `workload.max_candidates` | 40 | same | candidates to try per template |

Each group also has a `seed`. The remaining keys set ports and containers, and are described in the configuration files and in [`common.py`](../../../../fedshop/discovery/common.py).

## Scaling

The benchmark can be scaled along three axes. The values below give 0.5, 1, 2 and 4 times the default scale. All other parameters stay the same.

| Axis | Keys | 0.5× | 1× | 2× | 4× |
|---|---|--:|--:|--:|--:|
| **Size of the stores** | `members.offers` | 500 | 1,000 | 2,000 | 4,000 |
| | `members.reviews` | 2,500 | 5,000 | 10,000 | 20,000 |
| | `members.reviews_per_reviewer` | 50 | 100 | 200 | 400 |
| | `brands.products` | 15,000 | 30,000 | 60,000 | 120,000 |
| | `brands.min_products` | 10 | 20 | 40 | 80 |
| **Number of stores** | `brands.count` | 200 | 400 | 800 | 1,600 |
| | `brands.products` | 15,000 | 30,000 | 60,000 | 120,000 |
| | `members.shops`, `members.review_sites` | 15 | 20 | 30 | 50 |
| | `members.pool` | 7,500 | 10,000 | 15,000 | 25,000 |
| | `known.ratio` | 2/3 | 1/2 | 1/3 | 1/5 |

The number of known stores stays the same when the number of stores grows: 10 shops and 10 review sites.

The third axis is the **share of stores with an endpoint**. Set `services.brands`, `services.shops` and `services.review_sites` to the same value, such as 0, 0.25, 0.5, 0.75 or 1. The data, documents and queries do not change, and a larger share keeps every endpoint of a smaller one.

## Output

The output is in `experiments/bsbm/benchmark/discovery/`, or `discovery-small/` for the small configuration.

| Path | Contents |
|---|---|
| `workload/<query>/instance_<i>/` | the [query instances](workload.md#files-of-an-instance) and their reference answers |
| `sources/known-endpoints.tsv` | the known stores, with their storage and endpoint |
| `web/` | the documents |
| `data/` | the triples of every store, in `known/` and `discoverable/` |
| `publishers.json` | every store: its kind, whether it is known, its storage, endpoint and number of triples |
| `links.tsv` | the links between products and listings |
| `markets.json` | the market of every store and the markets of every product type |
| `workload-summary.csv` | all candidate instances, and why each was kept or not |
| `placements.nq`, `categories.json`, `catalog/`, `members/`, `layout/`, `fragmenter/` | intermediate files |

## Checksums

[`checksums.sha256`](../checksums.sha256) has the checksums of the default scale, for the data, documents, queries and reference answers. To check that a build is the same benchmark:

```bash
python3 experiments/bsbm/discovery/tools/checksums.py check \
  experiments/bsbm/benchmark/discovery experiments/bsbm/discovery/checksums.sha256
```

[`checksums-small.sha256`](../checksums-small.sha256) has those of the small configuration. The checksums do not depend on the order of lines or on `base_url`.

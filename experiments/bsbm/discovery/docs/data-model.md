# Data model

[Back to the overview](../README.md)

The benchmark simulates an e-commerce scenario in which every party publishes its own data. A **store** (called *publisher* in the code and the output files) is one such party: a shop, a review site, a brand, a reviewer or the product taxonomy. The numbers on this page are for the default scale.

## Stores and their documents

Every store has a storage at `<base_url><store>/`, for example `http://localhost:3000/vendor0/`. In IRIs, a shop is a `vendor`, a review site a `ratingsite` and a brand a `producer`, as in BSBM. An entity's IRI is the URL of its document plus a fragment, so every IRI resolves to the document that describes it.

| Store | Its documents | Example of an entity |
|---|---|---|
| Shop | its record, and a page per product with its offers | `vendor0/products/0/Product4126#Offer445` |
| Review site, product pages (10 of 20) | its record, and a page per product with its reviews | `ratingsite0/products/0/Product4126#Review2809` |
| Review site, by day (10 of 20) | its record, a page per product, and a document per review date | `ratingsite1/reviews/2007-01-01#Review1234` |
| Brand | its record, and a document per month in which products were published | `producer345/products/2006-05#Product4126` |
| Reviewer | one profile | `reviewer8/profile#it` |
| Taxonomy | a document per product type and per product feature, and one with all countries | `taxonomy/types/ProductType148#it` |

- **Offers and reviews.** The shops have 9,986 offers and the review sites 53,637 reviews.
- **Products.** The brands have 30,000 products. Shops and review sites deal in 10,000 of them.
- **One description per entity.** Only the brand describes a product. Shops and review sites have a *listing* that refers to it.

## Links

An engine moves from one store to another through these links. `fs:` is `http://fedshop.example.org/vocab#`. The other terms come from BSBM and the vocabularies it uses.

| From | Link | To |
|---|---|---|
| Listing at a shop or review site | `fs:listingOf` | the product, at its brand |
| Product, in the brand's document | `<listing> fs:listingOf <product>` | every listing of the product |
| Offer | `bsbm:product`, `bsbm:vendor` | its listing, the shop's record |
| Review | `bsbm:reviewFor`, `dc:publisher` | its listing, the review site's record |
| Review | `rev:reviewer` | the reviewer's profile |
| Reviewer | `foaf:made` | the reviews they wrote, at any review site |
| Product | `rdf:type`, `bsbm:productFeature` | its types and features, in the taxonomy |
| Product | `bsbm:producer` | the brand's record |
| Product type | `rdfs:seeAlso` | the records of the brands that make products of this type |
| Shop, review site, brand, reviewer | `bsbm:country` | the country, in the taxonomy |

Some documents repeat triples that their store also states in another document. A brand's record repeats `<product> bsbm:producer <brand>` for its products, and a listing or product page has the triples that connect it to its offers or reviews. An engine that follows the links matching a query can therefore reach a store's data from its record. The endpoint of a store has the same data as its documents.

## How an engine discovers a store and its endpoint

1. **From an entity to a store.** The links above lead to a document of another store.
2. **From a document to the storage.** Every document links to its storage root with `void:inDataset`. The record of a store also links to it with `pim:storage`.
3. **From the storage to its contents.** The storage root is a `pim:Storage` and lists the store's containers with `ldp:contains`, which in turn list its documents.
4. **From the storage to the endpoint.** The storage root names the store's SPARQL endpoint with `void:sparqlEndpoint`, if it has one.

```turtle
<http://localhost:3000/producer0/> a pim:Storage, void:Dataset ;
    void:sparqlEndpoint <http://localhost:34340/producer0/sparql> .
```

There is no index of all stores: the root of the server cannot be read.

**Containers.** A container lists at most 1,000 documents. When a store has more documents of one kind, they are spread over numbered containers, such as `products/0/` and `products/1/`. Large container listings are slow to serve, which would add a cost to every engine that reads a storage root.

## Markets

Stores are divided over 5 markets: US, UK/FR/ES, DE/AT/RU, JP/KR and CN.

- Every shop, review site, reviewer and brand belongs to one market and has a country of that market.
- Shops and review sites only deal in products of the brands in their market.
- The known shops and review sites are divided over the markets, so an engine knows stores in every market.
- 60% of the product types occur in one market, 30% in two markets and 10% in all markets. Queries for a product type therefore touch one, some or all markets.

*Why:* without markets, nearly every shop sells products of nearly every brand. Following links from any store then leads to almost all documents, this
would primarily benchmark how long it takes to request all documents, instead of how efficient an engine is at processing data combined with the discovery aspect.

## Generation

The data comes from FedShop's own [WatDiv](https://dsg.uwaterloo.ca/watdiv/) templates, in these steps:

1. **Catalog.** FedShop's product template generates the products, product types and features.
2. **Shops and review sites.** FedShop's vendor and review site templates run once per shop and review site.
3. **Publishing.** The output is divided over the stores: products over brands with a Zipf distribution, products and stores over markets, and reviewers into stores of their own.
4. **Documents.** [rdf-dataset-fragmenter](https://github.com/SolidBench/rdf-dataset-fragmenter.js) writes the documents.

Every random choice is seeded. The [configuration](configuration.md) page lists the parameters.

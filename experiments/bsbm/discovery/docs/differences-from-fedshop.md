# Differences from FedShop

[Back to the overview](../README.md)

FedShop-discovery uses the data templates of FedShop and adapts its queries. It does not change FedShop itself, so both can be used from this repository.

## Data

| Change | Reason |
|---|---|
| **A product is described once, by its brand.** In FedShop, every shop and review site has a copy of each product, linked to a shared IRI with `owl:sameAs`. Here they have a listing that refers to the product with `fs:listingOf`. | Copies would let an engine answer most queries without discovering another store. |
| **Brands, reviewers and the taxonomy are stores.** FedShop's federation members are shops and review sites. | Parties publish their own data, as on the Web. |
| **Products are divided over 400 brands** with a Zipf distribution. | Brands differ in size, as in practice. |
| **Stores are divided over markets**, and product types occur in one, two or all markets. | Limits what a query can reach, see [Markets](data-model.md#markets). |
| **Fewer shops, review sites and products.** There are 20 shops, 20 review sites and 30,000 products, while FedShop goes up to 100 of each and 200,000 products. | Traversal has to be able to complete queries. The benchmark can be [scaled](configuration.md#scaling). |
| **IRIs resolve to documents** at the store that describes the entity. | Engines need documents and links to discover stores. |
| **Links between stores are added**, such as from a product to its listings. | See [Links](data-model.md#links). |
| **Literals are normalized.** Dates have a time, and prices are `xsd:decimal`. | FedShop's dates are not valid `xsd:dateTime` values, and Virtuoso writes some prices differently. An engine now gets the same term from a document and from an endpoint. |
| **Generation is seeded**, including WatDiv. | Two builds give the same data. |

## Federation

| Change | Reason |
|---|---|
| **Only part of the federation is known.** Engines know 10 shops and 10 review sites. | The benchmark measures discovery next to federation. |
| **Every store publishes documents.** | Links in documents lead to other stores. |
| **One federation per build**, where FedShop has 10 batches of growing size. | A larger federation is a separate build. |
| **The proxy separates known from discovered stores**, and documents from endpoints. | Shows where the work of an engine goes. |

## Queries

Templates q01 to q12 follow the FedShop templates with the same numbers. Templates q13 to q16 are new.

| Queries | Change | Reason |
|---|---|---|
| All | `owl:sameAs` patterns become `fs:listingOf` patterns | Follows the data. |
| All | A pattern asks for the store of each entity | Gives traversal engines a path to the store's record. |
| All | `SELECT DISTINCT`, without `ORDER BY`, `LIMIT` and `OFFSET` | Documents and endpoints overlap, and engines should be able to return answers as they find them. |
| q01, q03, q04, q06 | The product has to be offered by a shop | Joins the data of brands and shops. |
| q01, q03, q04, q05 | Products are selected by type and numeric values, not by features | Features do not depend on the type in this data, so a type with several features leaves at most one product. |
| q02 | The `OPTIONAL` patterns for `productPropertyTextual4` and `5` are left out | See below. |
| q03 | The condition that a product lacks a feature is left out | See below. |
| q05 | Wider ranges: ±120 and ±170 instead of ±20 and ±70 | Gives enough answers. |
| q09 | Also asks for the reviewer's name and country | Needs the data of the reviewer. |

**Patterns that block answers.** An answer with an unmatched `OPTIONAL` or a negation is only certain once an engine has all data, because a later document could still match. Under traversal, such an answer can only be returned at the very end, for every engine. This hides differences in when answers arrive, so q02 and q03 leave these parts out.

**The new templates** need combinations of stores or links that q01 to q12 do not cover:

| Query | Combines |
|---|---|
| q13 | a brand's complete range with offers at any shop |
| q14 | products of many brands with their reviews at any review site |
| q15 | the offers of a shop with the profiles of reviewers, joined on country |
| q16 | the offers of a shop with reviews of the same products at any review site |

**Values.** The values in the queries are selected on this data, with the rules in [Workload](workload.md#selection-of-instances), and not by FedShop's query generator.

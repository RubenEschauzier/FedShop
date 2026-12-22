# Workload

[Back to the overview](../README.md)

The [templates](../queries) have placeholders such as `{{Product}}`, for which the generator selects values from the data. The numbers on this page are for the default scale.

## Two forms of every query

| Form | File | Known sources |
|---|---|---|
| **Plain** | `plain.sparql` | The query names no sources. An engine gets the endpoints of the 10 known shops and 10 known review sites next to the query, and selects sources itself. |
| **With `SERVICE` clauses** | `injected.sparql` | `SERVICE` clauses name the known endpoint of the part of the query that the user has a source for, such as "my shop". The engine has to discover sources for the rest. |

In both forms, traversal starts from the IRIs in the query. The two forms can have different answers. In the plain form, a pattern matches the data of any store, while a pattern in a `SERVICE` clause only matches the data of that endpoint. Each form therefore has its own reference answer.

The `SERVICE` form has a `SERVICE` clause in q06, q07, q09, q11, q12, q15 and q16. For the other templates, both forms are the same.

## What the queries need

- **Discovery.** Every instance except those of q11 needs data of stores that its `SERVICE` clauses do not name. q11 is a control that one shop answers.
- **Joins across stores.** Every template except q05 and q11 joins data of different kinds of stores.
- **The store of every entity.** The templates also ask for the store of the entities they use, for example `?offer bsbm:vendor ?vendor`. Every entity has one store, so this does not change the answers. It gives an engine that follows links a path to the store's record, and from there to its other documents.

All templates use `SELECT DISTINCT`, because the documents and the endpoint of a store contain the same triples. Answers should be compared as sets. The templates have no `ORDER BY`, `LIMIT` or `OFFSET`, so that an engine can return answers as soon as it finds them.

## Selection of instances

For every template, the generator draws up to 40 candidate instances and keeps the first 5 that satisfy these rules:

1. The number of answers of the `SERVICE` form is in the range that the template states (`# rows:`).
2. The answer needs data that has to be discovered, and that data can be reached by following links. This does not apply to q11.
3. The answer involves at least as many discovered stores as the template states (`# discovered:`).

Only 3 candidates exist for q15, which gives 78 instances in total. Templates that ask for a product type (q01, q03, q04, q14 and q16) take turns between types that occur in one market, in two markets and in all markets.

How much an engine could gain from sending joins to an endpoint is recorded per instance (`analysis.json`), but is not used to select instances.

## Reference answers

Reference answers are computed over the data of all stores, on a separate endpoint that is not part of the federation. `check` shows the analysis of any query on the generated data, such as the stores its answers need:

```bash
uv run fedshop-discovery check experiments/bsbm/snakefile/config.yaml query.sparql
```

## Files of an instance

`workload/<query>/instance_<i>/` contains:

| File | Contents |
|---|---|
| `plain.sparql`, `plain-results.csv` | the plain form and its reference answer |
| `injected.sparql`, `results.csv` | the form with `SERVICE` clauses and its reference answer |
| `reachable.csv` | the part of `results.csv` that can be reached by following links |
| `analysis.json` | the values of the placeholders, the stores and markets in the answer, and the possible gain per endpoint |

`workload-summary.csv` lists all candidates, and why each was kept or not.

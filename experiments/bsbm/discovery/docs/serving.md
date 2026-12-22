# Serving and measuring

[Back to the overview](../README.md)

`fedshop-discovery serve` starts all servers of the benchmark. Engines only reach them through a proxy, which counts every request in the same way for every engine.

| What | Software | Address |
|---|---|---|
| Documents | [Community Solid Server](https://github.com/CommunitySolidServer/CommunitySolidServer) 7.2.0 | `http://localhost:3000/` |
| Endpoints of the known stores | Virtuoso, container `fedshop-discovery-virtuoso-known` | `http://localhost:<port>/<store>/sparql` |
| Endpoints of the discovered stores | Virtuoso, container `fedshop-discovery-virtuoso` | `http://localhost:<port>/<store>/sparql` |
| Measurements | the proxy ([`tools/proxy`](../tools/proxy/proxy.js)) | `http://localhost:3999/` |

- **Ports.** Every shop, review site and brand has its own port from 34300 on, listed in `publishers.json`. A store keeps its port when the share of stores with an endpoint changes.
- **Endpoints.** Each endpoint is a virtual endpoint over the graph of one store, as in FedShop. The endpoints of known and discovered stores run in separate containers, so that their load can be measured separately.
- **Analysis endpoint.** `http://localhost:8891/sparql` has the data of all stores. The generator uses it for the reference answers. It is not part of the federation, so do not give it to an engine.

## The proxy

The proxy forwards requests as they arrive, without limiting how many are open. It has a control API:

```bash
# Before a query: reset the measurements. "known" lists the stores to count as known (default: the 10 shops and 10 review sites)
curl -X POST localhost:3999/reset -d '{"label": "q07-2"}'
# After the query
curl localhost:3999/stats
```

`GET /stats` reports the measurements since the last reset.

**Requests** are counted in `total`, `known_sources`, `discovered_sources` and `other`, and per store in `publishers`. Each has these counts:

| Count | Meaning |
|---|---|
| `requests`, `bytes` | all requests, and the size of their responses |
| `errors` | responses with status 500 or higher |
| `aborted` | requests that the engine closed before the response ended |
| `document`, `container`, `storage-root`, `server-root`, `sparql` | requests per kind of resource |

**CPU time and memory** are in `resources`, for each of these components:

| Component | Measured |
|---|---|
| `css` | the document server |
| `known_endpoints` | the Virtuoso container of the known stores |
| `discovered_endpoints` | the Virtuoso container of the discovered stores |
| `proxy` | the proxy |

CPU seconds and average CPU use are exact, as they come from counters that are read at the reset and at `/stats`. Minimum and maximum CPU use and all memory values come from samples every 50 ms. 100% CPU is one core.

**Request log.** `serve --request-log requests.jsonl` also writes every request to a file, with its timing and, for SPARQL requests, the query. The start of [`proxy.js`](../tools/proxy/proxy.js) describes the fields.

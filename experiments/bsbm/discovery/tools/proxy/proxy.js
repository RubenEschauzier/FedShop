// Reverse proxy that counts the requests to the Solid server and the query services, and measures their resource use.
// Usage: node proxy.js <map.json> [request-log.jsonl]
//
// map.json:
//   documents: {port, target, host?}      public port, and the port and host of the Solid server
//   services: [{port, target, host?, host_header?, publisher}]
//                                         the same for every query service, and the Host header that selects it
//   publishers: {name: {kind, known}}
//   control_port
//   monitor: {sample_ms, components: [{name, cgroup} or {name, pid}]}
//   log_query_chars                       length at which the log cuts off queries (default 4096)
//
// The request log has a JSON object per request:
//   label, method, url, publisher, kind, source
//   t                                     epoch ms at which the request arrived
//   status, bytes, ms                     502 if the server failed, 499 if the client left before the end
//   headers_ms, first_byte_ms             ms until the headers and the first byte of the answer
//   in_flight                             open requests to the same server when this one arrived
//   query_form, query, query_chars        only for SPARQL requests
//
// Control API:
//   GET  /stats     counts and resource use since the last reset (?samples=1 adds every sample)
//   GET  /health    200 if all servers answer, otherwise 503
//   POST /reset     optional body: {"label": "q07-2", "known": ["vendor13", "taxonomy"]}
//                   sets the label for the log and the publishers that count as known
"use strict";
const fs = require("fs");
const http = require("http");
const os = require("os");
const { performance } = require("perf_hooks");

const KINDS = ["document", "storage-root", "container", "server-root", "sparql"];
const HOP = new Set(["connection", "keep-alive", "proxy-connection", "transfer-encoding", "upgrade"]);
const DEFAULT_LOG_QUERY_CHARS = 4096;
// The log ignores the rest of a longer query body
const MAX_LOGGED_BODY_BYTES = 1 << 20;
// The first keyword after the comments, BASE and PREFIX declarations
const QUERY_FORM = /^(?:\s|#[^\n]*\n|BASE\s*<[^>]*>|PREFIX\s+[^\s:]*:\s*<[^>]*>)*(SELECT|CONSTRUCT|ASK|DESCRIBE)\b/i;
// Server -> number of open requests
const openPerServer = new Map();

function counter() {
  const c = { requests: 0, bytes: 0, errors: 0, aborted: 0 };
  for (const kind of KINDS) {
    c[kind] = 0;
  }
  return c;
}

// CPU seconds and memory bytes of a Docker container
function readCgroup(dir) {
  const cpu = Number(/usage_usec (\d+)/.exec(fs.readFileSync(`${dir}/cpu.stat`, "utf8"))[1]) / 1e6;
  // Without the file cache that the system can free
  const current = Number(fs.readFileSync(`${dir}/memory.current`, "utf8"));
  const inactive = /^inactive_file (\d+)$/m.exec(fs.readFileSync(`${dir}/memory.stat`, "utf8"));
  return { cpu, memory: current - (inactive ? Number(inactive[1]) : 0) };
}

function readProcess(pid) {
  let cpu = 0;
  for (const tid of fs.readdirSync(`/proc/${pid}/task`)) {
    try {
      cpu += Number(fs.readFileSync(`/proc/${pid}/task/${tid}/schedstat`, "utf8").split(" ")[0]) / 1e9;
    } catch (e) {
      /* thread ended */
    }
  }
  const rss = /VmRSS:\s+(\d+) kB/.exec(fs.readFileSync(`/proc/${pid}/status`, "utf8"));
  return { cpu, memory: rss ? Number(rss[1]) * 1024 : 0 };
}

function readSelf() {
  const usage = process.cpuUsage();
  return { cpu: (usage.user + usage.system) / 1e6, memory: process.memoryUsage().rss };
}

// CPU and memory use of one component since the last start()
class ComponentMonitor {
  constructor(name, read) {
    this.name = name;
    this.read = read;
    this.start();
  }

  measure() {
    const t = performance.now() / 1000;
    try {
      return { t, ...this.read() };
    } catch (e) {
      this.error = e.message;
      return null;
    }
  }

  start() {
    this.error = null;
    const r = this.measure();
    this.base = r;
    this.last = r;
    this.cpuMin = null;
    this.cpuMax = null;
    this.memory = r ? [r.memory] : [];
    this.samples = r ? [{ t_ms: 0, cpu_percent: null, memory_bytes: r.memory }] : [];
  }

  sample() {
    const r = this.measure();
    if (!r || !this.last) {
      this.last = this.last || r;
      this.base = this.base || r;
      return;
    }
    const dt = r.t - this.last.t;
    if (dt < 0.001) {
      return;
    }
    const pct = 100 * (r.cpu - this.last.cpu) / dt;
    this.cpuMin = this.cpuMin === null ? pct : Math.min(this.cpuMin, pct);
    this.cpuMax = this.cpuMax === null ? pct : Math.max(this.cpuMax, pct);
    this.memory.push(r.memory);
    this.samples.push({ t_ms: Math.round((r.t - this.base.t) * 1000), cpu_percent: +pct.toFixed(1), memory_bytes: r.memory });
    this.last = r;
  }

  summary(withSamples) {
    if (!this.base || !this.last) {
      return { error: this.error };
    }
    const wall = this.last.t - this.base.t;
    const cpu = this.last.cpu - this.base.cpu;
    const sum = this.memory.reduce((a, b) => a + b, 0);
    const out = {
      wall_seconds: +wall.toFixed(4),
      cpu_seconds: +cpu.toFixed(6),
      cpu_percent: {
        avg: wall > 0 ? +(100 * cpu / wall).toFixed(1) : null,
        min: this.cpuMin === null ? null : +this.cpuMin.toFixed(1),
        max: this.cpuMax === null ? null : +this.cpuMax.toFixed(1)
      },
      memory_bytes: {
        avg: Math.round(sum / this.memory.length),
        min: Math.min(...this.memory),
        max: Math.max(...this.memory)
      },
      samples: this.samples.length,
      error: this.error,
    };
    if (withSamples) {
      out.series = this.samples;
    }
    return out;
  }
}

// Request counts since the last reset, by source, kind and publisher
class RequestStats {
  constructor(publishers, log, logQueryChars = DEFAULT_LOG_QUERY_CHARS) {
    this.publishers = publishers;
    this.defaultKnown = Object.keys(publishers).filter((name) => publishers[name].known);
    this.log = log;
    this.logQueryChars = logQueryChars;
    this.reset();
  }

  reset(options = {}) {
    this.label = options.label ?? null;
    this.known = new Set(options.known ?? this.defaultKnown);
    this.counts = {
      label: this.label,
      since: new Date().toISOString(),
      known: [...this.known].sort(),
      total: counter(),
      known_sources: counter(),
      discovered_sources: counter(),
      other: counter(),
      publishers: {},
    };
  }

  source(publisher) {
    if (!publisher || !this.publishers[publisher]) {
      return "other";
    }
    return this.known.has(publisher) ? "known" : "discovered";
  }

  record(entry) {
    const counts = this.counts;
    const group = { known: counts.known_sources, discovered: counts.discovered_sources, other: counts.other }[entry.source];
    const groups = [counts.total, group];
    if (entry.publisher) {
      counts.publishers[entry.publisher] = counts.publishers[entry.publisher] || counter();
      groups.push(counts.publishers[entry.publisher]);
    }
    for (const c of groups) {
      c.requests += 1;
      c[entry.kind] += 1;
      c.bytes += entry.bytes;
      c.errors += entry.status >= 500 ? 1 : 0;
      c.aborted += entry.status === 499 ? 1 : 0;
    }
    if (this.log) {
      this.log.write(JSON.stringify({ label: this.label, ...entry }) + "\n");
    }
  }
}

function documentKind(pathname) {
  if (pathname === "/") {
    return "server-root";
  }
  if (!pathname.endsWith("/")) {
    return "document";
  }
  return pathname.split("/").filter(Boolean).length === 1 ? "storage-root" : "container";
}

// The log fields for the query of a SPARQL request
function describeQuery(req, body, maxChars) {
  let query = new URL(req.url, "http://x").searchParams.get("query");
  if (query === null && body) {
    const type = String(req.headers["content-type"] || "").split(";")[0].trim().toLowerCase();
    if (type === "application/sparql-query") {
      query = body;
    } else if (type === "application/x-www-form-urlencoded") {
      query = new URLSearchParams(body).get("query");
    }
  }
  if (query === null) {
    return { query_form: null, query: null, query_chars: 0 };
  }
  const form = QUERY_FORM.exec(query);
  return {
    query_form: form ? form[1].toUpperCase() : null,
    query: query.length > maxChars ? query.slice(0, maxChars) : query,
    query_chars: query.length,
  };
}

function withoutHop(headers) {
  const out = {};
  for (const [k, v] of Object.entries(headers)) {
    if (!HOP.has(k)) {
      out[k] = v;
    }
  }
  return out;
}

// Forwards a request to an upstream {server, host, port, agent, hostHeader?} and records it when it ends
function forward(req, res, upstream, entry, stats) {
  const began = Date.now();
  const headers = withoutHop(req.headers);
  if (upstream.hostHeader) {
    headers.host = upstream.hostHeader;
  }
  const inFlight = openPerServer.get(upstream.server) || 0;
  openPerServer.set(upstream.server, inFlight + 1);
  let headersMs = null;
  let firstByteMs = null;
  const keepQuery = entry.kind === "sparql" && Boolean(stats.log);
  const body = [];
  let bodyBytes = 0;
  let bytes = 0;

  let finished = false;
  const done = (status, bytes) => {
    if (finished) {
      return;
    }
    finished = true;
    openPerServer.set(upstream.server, openPerServer.get(upstream.server) - 1);
    const record = { ...entry, t: began, status, bytes, ms: Date.now() - began,
                     headers_ms: headersMs, first_byte_ms: firstByteMs, in_flight: inFlight };
    if (!keepQuery) {
      stats.record(record);
      return;
    }
    // If the upstream failed early, wait for the rest of the query
    let written = false;
    const write = () => {
      if (!written) {
        written = true;
        stats.record({ ...record, ...describeQuery(req, Buffer.concat(body).toString("utf8"), stats.logQueryChars) });
      }
    };
    if (req.readableEnded || req.destroyed) {
      write();
    } else {
      req.once("end", write);
      req.once("close", write);
    }
  };

  const outgoing = http.request({
    host: upstream.host, port: upstream.port, method: req.method, path: req.url, headers, agent: upstream.agent,
  }, (up) => {
    headersMs = Date.now() - began;
    res.writeHead(up.statusCode, withoutHop(up.headers));
    up.on("data", (chunk) => {
      if (firstByteMs === null) {
        firstByteMs = Date.now() - began;
      }
      bytes += chunk.length;
    });
    up.on("end", () => done(up.statusCode, bytes));
    up.on("error", () => done(502, bytes));
    // If the upstream breaks off its answer, do the same to the client instead of letting it wait
    up.on("close", () => {
      if (!up.complete) {
        done(502, bytes);
        res.destroy();
      }
    });
    up.pipe(res);
  });
  outgoing.on("error", () => {
    done(502, 0);
    // Too late for an error status, so break off the answer
    if (res.headersSent) {
      res.destroy();
      return;
    }
    res.writeHead(502, { "content-type": "text/plain" });
    res.end("Bad gateway");
  });
  res.on("close", () => {
    if (!finished) {
      outgoing.destroy();
      // The client left, which is not an error of the server
      done(499, bytes);
    }
  });
  req.pipe(outgoing);
  if (keepQuery) {
    req.on("data", (chunk) => {
      if (bodyBytes < MAX_LOGGED_BODY_BYTES) {
        body.push(chunk);
        bodyBytes += chunk.length;
      }
    });
  }
}

function createServer(handler) {
  const server = http.createServer(handler);
  // By default, Node closes idle connections after 5 s, even if a slow client is still reading a large answer
  server.keepAliveTimeout = 0;
  return server;
}

// The addresses for the services to listen on. Not simply all addresses, because Docker's DNS server listens on
// 127.0.0.11 at a random port, which can be the port of a service.
function serviceAddresses() {
  const addresses = Object.values(os.networkInterfaces()).flat()
    .filter((a) => a.family === "IPv4" || (a.family === "IPv6" && !a.address.toLowerCase().startsWith("fe80")))
    .map((a) => a.address);
  return addresses.length > 0 ? addresses : [undefined];
}

// The Host header that selects a service in its Virtuoso container
function serviceHost(service) {
  return service.host_header || `localhost:${service.target}`;
}

// Whether the Solid server and one service of every Virtuoso container answer
function health(map) {
  const targets = { documents: { ...map.documents, path: "/" } };
  for (const s of map.services) {
    const key = s.host || "localhost";
    if (!targets[key]) {
      targets[key] = { ...s, path: `/${s.publisher}/sparql` };
    }
  }
  return Promise.all(Object.entries(targets).map(([name, t]) => new Promise((resolve) => {
    const r = http.get({ host: t.host || "localhost", port: t.target, path: t.path, timeout: 2000,
                         headers: { host: t.publisher ? serviceHost(t) : `localhost:${map.documents.port}` } },
                       (up) => { up.resume(); resolve([name, true]); });
    r.on("timeout", () => r.destroy());
    r.on("error", () => resolve([name, false]));
  }))).then(Object.fromEntries);
}

function main(mapPath, logPath) {
  const map = JSON.parse(fs.readFileSync(mapPath, "utf8"));
  const log = logPath ? fs.createWriteStream(logPath, { flags: "a" }) : null;
  const stats = new RequestStats(map.publishers, log, map.log_query_chars ?? DEFAULT_LOG_QUERY_CHARS);
  const monitors = (map.monitor && map.monitor.components || []).map((c) =>
    new ComponentMonitor(c.name, c.cgroup ? () => readCgroup(c.cgroup) : () => readProcess(c.pid)));
  monitors.push(new ComponentMonitor("proxy", readSelf));

  setInterval(() => {
    for (const m of monitors) {
      m.sample();
    }
  }, (map.monitor && map.monitor.sample_ms) || 50);

  const documents = {
    server: "documents",
    host: map.documents.host || "localhost",
    port: map.documents.target,
    // A new connection per request, as a busy Solid server can close a reused one before it reads the request
    agent: false,
  };
  createServer((req, res) => {
    const pathname = new URL(req.url, "http://x").pathname;
    const publisher = decodeURIComponent(pathname.split("/").filter(Boolean)[0] || "") || null;
    const entry = { method: req.method, url: `http://${req.headers.host}${req.url}`, publisher,
                    kind: documentKind(pathname), source: stats.source(publisher) };
    forward(req, res, documents, entry, stats);
  }).listen(map.documents.port);

  const addresses = serviceAddresses();
  for (const service of map.services) {
    const upstream = {
      server: `virtuoso:${service.host || "localhost"}`,
      host: service.host || "localhost",
      port: service.target,
      // A new connection per request, as Virtuoso can drop a reused one
      agent: false,
      // The services of a container share its port
      hostHeader: serviceHost(service),
    };
    const handler = (req, res) => {
      const entry = { method: req.method, url: `http://${req.headers.host}${req.url}`, publisher: service.publisher,
                      kind: "sparql", source: stats.source(service.publisher) };
      forward(req, res, upstream, entry, stats);
    };
    for (const address of addresses) {
      createServer(handler).listen(service.port, address);
    }
  }

  createServer((req, res) => {
    const reply = (status, body) => {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(body, null, 2));
    };
    const url = new URL(req.url, "http://x");
    if (req.method === "GET" && url.pathname === "/health") {
      health(map).then((upstreams) => reply(Object.values(upstreams).every(Boolean) ? 200 : 503, upstreams));
      return;
    }
    if (req.method === "GET" && url.pathname === "/stats") {
      const withSamples = url.searchParams.get("samples") === "1";
      for (const m of monitors) {
        m.sample();
      }
      reply(200, {
        ...stats.counts,
        resources: Object.fromEntries(monitors.map((m) => [m.name, m.summary(withSamples)])),
      });
      return;
    }
    if (req.method === "POST" && url.pathname === "/reset") {
      let body = "";
      req.on("data", (chunk) => { body += chunk; });
      req.on("end", () => {
        let options = {};
        try {
          options = body.trim() ? JSON.parse(body) : {};
        } catch (e) {
          reply(400, { error: `Body is not JSON: ${e.message}` });
          return;
        }
        for (const m of monitors) {
          m.start();
        }
        stats.reset(options);
        reply(200, { label: stats.label, known: stats.counts.known });
      });
      return;
    }
    reply(404, { error: "Use GET /stats, GET /health or POST /reset" });
  }).listen(map.control_port);

  console.log(`Proxy: documents on :${map.documents.port}, ${map.services.length} services, control on :${map.control_port}`);
}

if (require.main === module) {
  main(process.argv[2], process.argv[3]);
}

module.exports = { ComponentMonitor, RequestStats, describeQuery, documentKind };

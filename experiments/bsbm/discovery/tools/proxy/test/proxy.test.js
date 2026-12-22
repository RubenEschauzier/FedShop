// Black-box tests of the counting proxy: it runs as a process in front of fake upstreams (a Solid
// server, query services, a cgroup) and is driven through its public ports and control API only, so
// the same tests check any version of proxy.js.
//
// Usage, from tools/proxy: node --test    (PROXY_SCRIPT=<path> tests another proxy.js)
"use strict";
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { after, before, test } = require("node:test");

const SCRIPT = process.env.PROXY_SCRIPT || path.join(__dirname, "..", "proxy.js");
const KINDS = ["document", "storage-root", "container", "server-root", "sparql"];
const SERVICE_DELAY_MS = 100;

let tmp;
let cgroupDir;
let logPath;
let documents;
let services = {};
let ports = {};
let sleeper;
let proxy;

function listen(handler) {
  return new Promise((resolve) => {
    const server = http.createServer(handler);
    server.listen(0, () => resolve(server));
  });
}

async function freePort() {
  const server = await listen(() => {});
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// One request on a fresh connection; resolves with its status, headers and body
function request(port, pathname, { method = "GET", headers = {}, body = "" } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "localhost", port, path: pathname, method, headers, agent: false }, (res) => {
      let data = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => {
        data += chunk;
      });
      res.on("end", () => {
        resolve({ status: res.statusCode, headers: res.headers, body: data });
      });
    });
    req.on("error", reject);
    req.end(body);
  });
}

async function control(method, pathname, body = "") {
  const res = await request(ports.control, pathname, { method, body });
  return { status: res.status, body: JSON.parse(res.body) };
}

function sparql(name) {
  return request(ports[name], `/${name}/sparql`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: "query=ASK%7B%7D",
  });
}

// Renamed into place, so the proxy's sampler never reads a half-written file
function writeAtomic(file, content) {
  fs.writeFileSync(`${file}.tmp`, content);
  fs.renameSync(`${file}.tmp`, file);
}

function writeCgroup(usageUsec, memoryCurrent) {
  writeAtomic(path.join(cgroupDir, "cpu.stat"), `usage_usec ${usageUsec}\nuser_usec 0\n`);
  writeAtomic(path.join(cgroupDir, "memory.current"), `${memoryCurrent}\n`);
  writeAtomic(path.join(cgroupDir, "memory.stat"), "active_file 5\ninactive_file 200000\n");
}

// A query service that answers after SERVICE_DELAY_MS and remembers how many requests overlapped
async function fakeService() {
  const service = { inflight: 0, peak: 0 };
  service.server = await listen((req, res) => {
    service.inflight += 1;
    service.peak = Math.max(service.peak, service.inflight);
    req.resume();
    setTimeout(() => {
      service.inflight -= 1;
      res.end(`sparql:${req.headers.host}`);
    }, SERVICE_DELAY_MS);
  });
  service.port = service.server.address().port;
  return service;
}

function closeServer(server) {
  server.closeAllConnections();
  return new Promise((resolve) => server.close(resolve));
}

function counter() {
  const c = { requests: 0, bytes: 0, errors: 0, aborted: 0 };
  for (const kind of KINDS) {
    c[kind] = 0;
  }
  return c;
}

// The counts the proxy should report for these log entries
function expectedCounts(label, known, entries) {
  const counts = {
    label, known, total: counter(), known_sources: counter(), discovered_sources: counter(), other: counter(),
    publishers: {},
  };
  const groups = { known: counts.known_sources, discovered: counts.discovered_sources, other: counts.other };
  for (const entry of entries) {
    const targets = [counts.total, groups[entry.source]];
    if (entry.publisher) {
      counts.publishers[entry.publisher] = counts.publishers[entry.publisher] || counter();
      targets.push(counts.publishers[entry.publisher]);
    }
    for (const c of targets) {
      c.requests += 1;
      c[entry.kind] += 1;
      c.bytes += entry.bytes;
      c.errors += entry.status >= 500 ? 1 : 0;
      c.aborted += entry.status === 499 ? 1 : 0;
    }
  }
  return counts;
}

function documentEntry(pathname, publisher, kind, source, status = 200, bytes = `doc:${pathname}`.length) {
  return { method: "GET", url: `http://localhost:${ports.documents}${pathname}`, publisher, kind, source, status, bytes };
}

function serviceEntry(name, source, status = 200, bytes = `sparql:localhost:${services[name].port}`.length) {
  return { method: "POST", url: `http://localhost:${ports[name]}/${name}/sparql`, publisher: name, kind: "sparql",
           source, status, bytes, query_form: "ASK", query: "ASK{}", query_chars: 5 };
}

// The keys of a log entry, in order
const LOG_KEYS = ["label", "method", "url", "publisher", "kind", "source", "t", "status", "bytes", "ms",
                  "headers_ms", "first_byte_ms", "in_flight"];
const QUERY_KEYS = ["query_form", "query", "query_chars"];

function logEntries(label) {
  const lines = fs.readFileSync(logPath, "utf8").trim().split("\n").map((line) => JSON.parse(line));
  return lines.filter((entry) => entry.label === label);
}

function byUrl(a, b) {
  return `${a.url} ${a.status}`.localeCompare(`${b.url} ${b.status}`);
}

before(async () => {
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), "proxy-test-"));
  cgroupDir = path.join(tmp, "cgroup");
  fs.mkdirSync(cgroupDir);
  writeCgroup(2000000, 1000000);
  logPath = path.join(tmp, "requests.jsonl");

  documents = await listen((req, res) => {
    documents.seen.push({ url: req.url, headers: req.headers });
    if (req.url.includes("/held/")) {
      documents.held += 1;
      documents.heldPeak = Math.max(documents.heldPeak, documents.held);
      setTimeout(() => {
        documents.held -= 1;
        res.end("held");
      }, 300);
      return;
    }
    if (req.url.endsWith("/slow")) {
      setTimeout(() => res.end("slow"), 2000);
      return;
    }
    if (req.url.endsWith("/drop")) {
      // Drops its answer midway, as a server that fails under load does
      res.writeHead(200, { "content-length": 1000 });
      res.write("partial");
      setTimeout(() => req.socket.destroy(), 50);
      return;
    }
    if (req.url.endsWith("/fail")) {
      res.writeHead(500);
      res.end("fail");
      return;
    }
    res.end(`doc:${req.url}`);
  });
  documents.seen = [];
  documents.held = 0;
  documents.heldPeak = 0;
  services = { vendor1: await fakeService(), vendor2: await fakeService() };
  ports = {
    documents: await freePort(), vendor1: await freePort(), vendor2: await freePort(), vendor3: await freePort(),
    vendor4: await freePort(), control: await freePort(), closed: await freePort(),
  };
  sleeper = spawn("sleep", ["60"], { stdio: "ignore" });

  const map = {
    documents: { port: ports.documents, target: documents.address().port },
    services: [
      { port: ports.vendor1, target: services.vendor1.port, publisher: "vendor1" },
      { port: ports.vendor2, target: services.vendor2.port, host: "localhost", publisher: "vendor2" },
      { port: ports.vendor3, target: ports.closed, publisher: "vendor3" },
      // On the same port as vendor1, told apart by the Host header
      { port: ports.vendor4, target: services.vendor1.port, host_header: "localhost:44303", publisher: "vendor4" },
    ],
    publishers: {
      vendor1: { kind: "vendor", known: true },
      vendor2: { kind: "vendor", known: false },
      vendor3: { kind: "vendor", known: false },
      vendor4: { kind: "vendor", known: false },
    },
    control_port: ports.control,
    log_query_chars: 64,
    monitor: {
      sample_ms: 20,
      components: [
        { name: "css", pid: sleeper.pid },
        { name: "endpoints", cgroup: cgroupDir },
        { name: "missing", cgroup: path.join(tmp, "missing") },
      ],
    },
  };
  const mapPath = path.join(tmp, "proxy.json");
  fs.writeFileSync(mapPath, JSON.stringify(map));

  proxy = spawn(process.execPath, [SCRIPT, mapPath, logPath], { stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((resolve, reject) => {
    proxy.stdout.once("data", resolve);
    proxy.once("exit", (code) => reject(new Error(`The proxy exited with code ${code}`)));
  });
});

after(async () => {
  proxy.kill();
  sleeper.kill();
  await Promise.all([documents, services.vendor1.server, services.vendor2.server].map(closeServer));
  fs.rmSync(tmp, { recursive: true, force: true });
});

test("POST /reset without a body restores the defaults and restarts the resource measurements", async () => {
  assert.deepEqual(await control("POST", "/reset"), { status: 200, body: { label: null, known: ["vendor1"] } });
  writeCgroup(2500000, 1200000);
  await wait(150);

  const { status, body } = await control("GET", "/stats?samples=1");
  assert.equal(status, 200);
  assert.deepEqual(Object.keys(body.resources), ["css", "endpoints", "missing", "proxy"]);

  const endpoints = body.resources.endpoints;
  assert.deepEqual(Object.keys(endpoints),
                   ["wall_seconds", "cpu_seconds", "cpu_percent", "memory_bytes", "samples", "error", "series"]);
  assert.equal(endpoints.cpu_seconds, 0.5);
  assert.ok(endpoints.cpu_percent.max > 0);
  assert.equal(endpoints.memory_bytes.min, 800000);
  assert.equal(endpoints.memory_bytes.max, 1000000);
  assert.equal(endpoints.error, null);
  assert.equal(endpoints.series.length, endpoints.samples);
  assert.deepEqual(endpoints.series[0], { t_ms: 0, cpu_percent: null, memory_bytes: 800000 });

  assert.deepEqual(Object.keys(body.resources.missing), ["error"]);
  assert.match(body.resources.missing.error, /ENOENT/);
  for (const name of ["css", "proxy"]) {
    assert.equal(body.resources[name].error, null);
    assert.ok(body.resources[name].memory_bytes.min > 0);
    assert.ok(body.resources[name].cpu_seconds >= 0);
  }
});

test("counts and logs every request by source, kind and publisher", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "phase1" }));

  for (const pathname of ["/", "/vendor1/", "/vendor2/a/", "/unknown/x", "/vendor%31/x"]) {
    assert.deepEqual(await request(ports.documents, pathname).then((r) => [r.status, r.body]), [200, `doc:${pathname}`]);
  }
  const forwarded = await request(ports.documents, "/vendor2/doc", {
    headers: { "x-test": "1", "proxy-connection": "keep-alive" },
  });
  assert.equal(forwarded.body, "doc:/vendor2/doc");
  const seen = documents.seen.at(-1).headers;
  assert.equal(seen["x-test"], "1");
  assert.equal(seen["proxy-connection"], undefined);
  assert.equal(seen.host, `localhost:${ports.documents}`);

  assert.equal((await request(ports.documents, "/vendor2/fail")).status, 500);

  // The client gives up before the upstream answers
  await new Promise((resolve) => {
    const req = http.request({ host: "localhost", port: ports.documents, path: "/vendor2/slow", agent: false });
    req.on("error", () => {});
    req.end();
    setTimeout(() => {
      req.destroy();
      resolve();
    }, 100);
  });

  // Requests are forwarded as they arrive: nothing waits in the proxy
  const answers = await Promise.all([sparql("vendor2"), sparql("vendor2"), sparql("vendor2"), sparql("vendor1")]);
  for (const [i, name] of ["vendor2", "vendor2", "vendor2", "vendor1"].entries()) {
    assert.deepEqual([answers[i].status, answers[i].body], [200, `sparql:localhost:${services[name].port}`]);
  }
  assert.equal(services.vendor2.peak, 3);

  const refused = await sparql("vendor3");
  assert.deepEqual([refused.status, refused.body], [502, "Bad gateway"]);
  await wait(50);

  const expected = [
    documentEntry("/", null, "server-root", "other"),
    documentEntry("/vendor1/", "vendor1", "storage-root", "known"),
    documentEntry("/vendor2/a/", "vendor2", "container", "discovered"),
    documentEntry("/unknown/x", "unknown", "document", "other"),
    documentEntry("/vendor%31/x", "vendor1", "document", "known"),
    documentEntry("/vendor2/doc", "vendor2", "document", "discovered"),
    documentEntry("/vendor2/fail", "vendor2", "document", "discovered", 500, 4),
    documentEntry("/vendor2/slow", "vendor2", "document", "discovered", 499, 0),
    serviceEntry("vendor2", "discovered"),
    serviceEntry("vendor2", "discovered"),
    serviceEntry("vendor2", "discovered"),
    serviceEntry("vendor1", "known"),
    serviceEntry("vendor3", "discovered", 502, 0),
  ];

  const log = logEntries("phase1");
  for (const entry of log) {
    assert.deepEqual(Object.keys(entry), [...LOG_KEYS, ...entry.kind === "sparql" ? QUERY_KEYS : []]);
    assert.equal(typeof entry.t, "number");
    assert.ok(entry.ms >= 0);
    assert.equal(typeof entry.in_flight, "number");
    if (entry.status === 499 || (entry.status === 502 && entry.bytes === 0)) {
      // No answer began
      assert.deepEqual([entry.headers_ms, entry.first_byte_ms], [null, null]);
    } else {
      assert.ok(entry.headers_ms >= 0 && entry.headers_ms <= entry.first_byte_ms && entry.first_byte_ms <= entry.ms,
                JSON.stringify(entry));
    }
  }
  // The query services answer after SERVICE_DELAY_MS, and that is when their first byte comes
  for (const entry of log.filter((e) => e.kind === "sparql" && e.status === 200)) {
    assert.ok(entry.first_byte_ms >= SERVICE_DELAY_MS - 5, JSON.stringify(entry));
  }
  // The three requests to vendor2 were sent at once, so they overlapped on its Virtuoso host (shared with vendor1)
  assert.deepEqual(log.filter((e) => e.kind === "sparql" && e.status === 200).map((e) => e.in_flight).sort(),
                   [0, 1, 2, 3]);
  const withoutTimes = log.map(({ t, ms, headers_ms, first_byte_ms, in_flight, ...rest }) => rest);
  assert.deepEqual(withoutTimes.sort(byUrl), expected.map((e) => ({ label: "phase1", ...e })).sort(byUrl));

  const { body: stats } = await control("GET", "/stats");
  assert.deepEqual(Object.keys(stats), ["label", "since", "known", "total", "known_sources", "discovered_sources",
                                        "other", "publishers", "resources"]);
  assert.deepEqual(Object.keys(stats.total), ["requests", "bytes", "errors", "aborted", ...KINDS]);
  assert.equal("series" in stats.resources.endpoints, false);
  const { since, resources, ...counts } = stats;
  assert.deepEqual(counts, expectedCounts("phase1", ["vendor1"], expected));
});

test("logs the form and text of every SPARQL query, however it is sent", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "queries" }));
  const construct = "PREFIX ex: <http://example.org/>\n# a comment\nCONSTRUCT { ?s ex:p ?o } WHERE { ?s ex:p ?o }";
  const select = `SELECT * WHERE { ?s ?p ?o . ?o ?q ?r }${" ".repeat(100)}`;
  await request(ports.vendor1, `/vendor1/sparql?query=${encodeURIComponent(construct)}`);
  await request(ports.vendor1, "/vendor1/sparql", {
    method: "POST", headers: { "content-type": "application/sparql-query" }, body: select,
  });
  await request(ports.vendor1, "/vendor1/sparql", {
    method: "POST", headers: { "content-type": "application/x-www-form-urlencoded; charset=utf-8" },
    body: `query=${encodeURIComponent("describe <http://example.org/x>")}&default-graph-uri=g`,
  });
  await request(ports.vendor1, "/vendor1/sparql", { method: "POST", headers: { "content-type": "text/plain" }, body: "x" });
  await wait(50);

  const logged = logEntries("queries").sort((a, b) => a.t - b.t || a.query_chars - b.query_chars)
    .map(({ query_form, query, query_chars }) => ({ query_form, query, query_chars }));
  assert.deepEqual(new Set(logged.map(JSON.stringify)), new Set([
    { query_form: "CONSTRUCT", query: construct.slice(0, 64), query_chars: construct.length },
    { query_form: "SELECT", query: select.slice(0, 64), query_chars: select.length },
    { query_form: "DESCRIBE", query: "describe <http://example.org/x>", query_chars: 31 },
    { query_form: null, query: null, query_chars: 0 },
  ].map(JSON.stringify)));
});

test("POST /reset sets the label and the publishers counted as known", async () => {
  const reset = await control("POST", "/reset", JSON.stringify({ label: "q1", known: ["vendor2", "taxonomy"] }));
  assert.deepEqual(reset, { status: 200, body: { label: "q1", known: ["taxonomy", "vendor2"] } });

  for (const pathname of ["/vendor2/doc", "/vendor1/doc", "/taxonomy/x"]) {
    await request(ports.documents, pathname);
  }
  const expected = [
    documentEntry("/vendor2/doc", "vendor2", "document", "known"),
    documentEntry("/vendor1/doc", "vendor1", "document", "discovered"),
    documentEntry("/taxonomy/x", "taxonomy", "document", "other"),
  ];
  const { body: stats } = await control("GET", "/stats");
  const { since, resources, ...counts } = stats;
  assert.deepEqual(counts, expectedCounts("q1", ["taxonomy", "vendor2"], expected));
  assert.equal(logEntries("q1").length, 3);

  // An explicit null is the same as leaving it out
  const restored = await control("POST", "/reset", JSON.stringify({ label: "q2", known: null }));
  assert.deepEqual(restored, { status: 200, body: { label: "q2", known: ["vendor1"] } });
});

test("the control API rejects a body that is not JSON and unknown routes", async () => {
  const previous = (await control("GET", "/stats")).body;

  const bad = await control("POST", "/reset", "{");
  assert.equal(bad.status, 400);
  assert.match(bad.body.error, /^Body is not JSON: /);

  const notFound = { status: 404, body: { error: "Use GET /stats, GET /health or POST /reset" } };
  assert.deepEqual(await control("GET", "/nope"), notFound);
  assert.deepEqual(await control("POST", "/stats"), notFound);

  const current = (await control("GET", "/stats")).body;
  assert.deepEqual([current.label, current.since], [previous.label, previous.since]);
});

test("document requests reach the Solid server all at once, however many there are", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "burst" }));
  const n = 150;
  await Promise.all(Array.from({ length: n }, (_, i) => request(ports.documents, `/vendor2/held/${i}`)));
  assert.equal(documents.heldPeak, n);
  await wait(50);
  // Nothing waited in the proxy, so every one was open when the last arrived... or arrived while the others were
  assert.equal(Math.max(...logEntries("burst").map((e) => e.in_flight)), n - 1);
});

test("a client that gives up on a query service holds up no later request", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "abandoned" }));
  const clients = Array.from({ length: 3 }, () => http.request({
    host: "localhost", port: ports.vendor2, path: "/vendor2/sparql", method: "POST", agent: false,
  }));
  for (const req of clients) {
    req.on("error", () => {});
    req.end("query=ASK%7B%7D");
  }
  await wait(SERVICE_DELAY_MS / 2);
  for (const req of clients) {
    req.destroy();
  }

  const answer = await sparql("vendor2");
  assert.deepEqual([answer.status, answer.body], [200, `sparql:localhost:${services.vendor2.port}`]);
  await wait(50);
  assert.deepEqual(logEntries("abandoned").map((e) => e.status).sort(), [200, 499, 499, 499]);
});

test("an upstream that drops its answer midway cuts off the client's answer too, at once", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "dropped" }));
  const began = Date.now();
  const outcome = await new Promise((resolve) => {
    const req = http.request({ host: "localhost", port: ports.documents, path: "/vendor2/drop", agent: false }, (res) => {
      res.on("data", () => {});
      res.on("end", () => resolve("ended"));
      res.on("error", () => resolve("cut off"));
      res.on("aborted", () => resolve("cut off"));
    });
    req.on("error", () => resolve("cut off"));
    req.end();
  });
  assert.equal(outcome, "cut off");
  assert.ok(Date.now() - began < 1000, `the client waited ${Date.now() - began} ms`);
  await wait(50);
  assert.deepEqual(logEntries("dropped").map((e) => e.status), [502]);
});

// Node's servers close an idle connection 5 s (plus a 1 s margin) after the last byte of an answer left them,
// which cuts off a client that is still reading a large answer by then
test("the proxy leaves closing a kept-alive connection to the client", { timeout: 15000 }, async () => {
  const agent = new http.Agent({ keepAlive: true, maxSockets: 1 });
  try {
    const { headers, socket } = await new Promise((resolve, reject) => {
      const req = http.request({ host: "localhost", port: ports.documents, path: "/vendor2/doc", agent }, (res) => {
        res.resume();
        res.on("end", () => resolve({ headers: res.headers, socket: req.socket }));
      });
      req.on("error", reject);
      req.end();
    });
    assert.equal(headers["keep-alive"], undefined, "the proxy announces a time after which it closes connections");
    let closed = false;
    socket.on("close", () => {
      closed = true;
    });
    await wait(6500);
    assert.equal(closed, false, "the proxy closed the connection");
  } finally {
    agent.destroy();
  }
});

test("services that share a Virtuoso port reach it with their own Host header", async () => {
  await control("POST", "/reset", JSON.stringify({ label: "shared" }));
  const [own, shared] = await Promise.all([sparql("vendor1"), sparql("vendor4")]);
  assert.deepEqual([own.status, own.body], [200, `sparql:localhost:${services.vendor1.port}`]);
  assert.deepEqual([shared.status, shared.body], [200, "sparql:localhost:44303"]);
  await wait(50);
  assert.deepEqual(logEntries("shared").map((e) => e.publisher).sort(), ["vendor1", "vendor4"]);
});

test("GET /health checks the Solid server and one service per Virtuoso host", async () => {
  assert.deepEqual(await control("GET", "/health"), { status: 200, body: { documents: true, localhost: true } });
  await closeServer(documents);
  assert.deepEqual(await control("GET", "/health"), { status: 503, body: { documents: false, localhost: true } });
});

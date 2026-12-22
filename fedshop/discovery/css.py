"""Serve the documents with the Community Solid Server, behind the counting proxy."""
import json
import subprocess
from pathlib import Path


def command(dconf, log_level="warn"):
    """The command that starts the Solid server."""
    server = dconf.tool("css", "node_modules", "@solid", "community-server", "bin", "server.js")
    return ["node", server, "-c", str(Path(dconf.css["config"]).resolve()), "-f", str(dconf.dir("web")),
            "-p", str(dconf.internal_port(dconf.css["port"])), "-b", dconf.base, "-l", log_level]


def cgroup(container):
    """The cgroup directory of a running container, with its CPU and memory counters."""
    pid = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", container],
                         check=True, capture_output=True, text=True).stdout.strip()
    lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    path = next(line[len("0::"):] for line in lines if line.startswith("0::"))
    return f"/sys/fs/cgroup{path}"


def proxy_map(dconf, publishers, documents_host="localhost"):
    """The proxy's configuration, without the components it measures. tools/proxy/proxy.js describes the format."""
    v = dconf.virtuoso
    return {
        "documents": {"port": int(dconf.css["port"]), "target": dconf.internal_port(dconf.css["port"]),
                      "host": documents_host},
        "services": [{"port": i["port"], "target": dconf.service_port(i["known"]), "publisher": n,
                      "host": v["known_host"] if i["known"] else v["host"],
                      "host_header": dconf.service_host(i)}
                     for n, i in publishers.items() if i["service"]],
        "publishers": {n: {"kind": i["kind"], "known": i["known"]} for n, i in publishers.items()},
        "control_port": int(dconf.proxy["control_port"]),
        "monitor": {"sample_ms": int(dconf.proxy["sample_ms"]), "components": []},
    }


def serving_plan(dconf, publishers, documents_host):
    """The commands and configuration to serve the benchmark from other containers, as jbr does."""
    return {
        "base_url": dconf.base,
        "proxy_host": dconf.public_host,
        "css_command": command(dconf),
        "web_dir": str(dconf.dir("web")),
        "proxy_script": dconf.tool("proxy", "proxy.js"),
        "proxy_map": proxy_map(dconf, publishers, documents_host),
    }


def write_proxy_map(dconf, publishers, css_pid):
    """Write the proxy's configuration to proxy.json."""
    plan = proxy_map(dconf, publishers)
    plan["monitor"]["components"] = [
        {"name": "css", "pid": css_pid},
        {"name": "known_endpoints", "cgroup": cgroup(dconf.virtuoso["known_container"])},
        {"name": "discovered_endpoints", "cgroup": cgroup(dconf.virtuoso["container"])},
    ]
    path = dconf.path("proxy.json")
    Path(path).write_text(json.dumps(plan, indent=1))
    return path


def serve(dconf, publishers, log_level="warn", request_log=None):
    """Run the Solid server and the proxy until interrupted."""
    css = subprocess.Popen(command(dconf, log_level))
    proxy = None
    try:
        args = ["node", dconf.tool("proxy", "proxy.js"), write_proxy_map(dconf, publishers, css.pid)]
        proxy = subprocess.Popen(args + ([str(Path(request_log).resolve())] if request_log else []))
        if css.wait() != 0:
            raise RuntimeError(f"The Solid server stopped with exit code {css.returncode}")
    finally:
        for proc in (proxy, css):
            if proc and proc.poll() is None:
                proc.terminate()
                proc.wait()

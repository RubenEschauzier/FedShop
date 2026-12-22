"""The fedshop-discovery command."""
import json
from pathlib import Path

import click

from . import catalog, css, fragment, publishing, store, workload
from .common import DiscoveryConfig, load_publishers


@click.group
@click.option("--overrides", multiple=True, type=click.Path(exists=True, dir_okay=False),
              help="YAML file with keys of the config's discovery section, merged over it (repeatable, in order)")
@click.pass_context
def cli(ctx, overrides):
    """Generate and serve FedShop-discovery."""
    ctx.obj = overrides


CONFIG = click.argument("configfile", type=click.Path(exists=True, dir_okay=False))


def config(configfile):
    """The discovery config, with the --overrides given to the command group."""
    return DiscoveryConfig(configfile, click.get_current_context().find_root().obj or ())


def loaded(configfile):
    """The config, once the Virtuoso containers run and hold its data."""
    dconf = config(configfile)
    store.start(dconf)
    store.check(dconf, load_publishers(dconf))
    return dconf


@cli.command("catalog")
@CONFIG
@click.option("--force", is_flag=True, default=False, help="Regenerate even if the product catalog exists")
def catalog_cmd(configfile, force):
    """Generate the product catalog with FedShop's product template (catalog/)."""
    catalog.generate(config(configfile), force=force)


@cli.command()
@CONFIG
@click.option("--force", is_flag=True, default=False, help="Regenerate members that already exist")
def members(configfile, force):
    """Generate the shops and review sites with FedShop's vendor and rating-site templates (members/)."""
    catalog.generate_members(config(configfile), force=force)


@cli.command()
@CONFIG
def publish(configfile):
    """Divide the data over the publishers and lay out their documents (data/, publishers.json)."""
    click.echo(json.dumps(publishing.run(config(configfile)), indent=2))


@cli.command()
@CONFIG
def load(configfile):
    """Create the Virtuoso containers, load the data and define the query services."""
    dconf = config(configfile)
    click.echo(json.dumps(store.load(dconf, load_publishers(dconf)), indent=2))


@cli.command("load-scripts")
@CONFIG
def load_scripts(configfile):
    """Write the SQL scripts that load the Virtuoso containers when jbr runs them (virtuoso/*/load.sql)."""
    dconf = config(configfile)
    click.echo("\n".join(store.write_load_scripts(dconf, load_publishers(dconf))))


@cli.command("fragment")
@CONFIG
def fragment_cmd(configfile):
    """Write the documents and the metadata of the storages (web/)."""
    dconf = config(configfile)
    click.echo(json.dumps(fragment.run(dconf, load_publishers(dconf)), indent=2))


@cli.command()
@CONFIG
@click.option("--log-level", default="warn")
@click.option("--request-log", type=click.Path(dir_okay=False), default=None,
              help="Append every request the proxy forwards to this JSON-lines file")
def serve(configfile, log_level, request_log):
    """Serve the documents and query services behind the counting proxy (keeps running)."""
    dconf = config(configfile)
    store.start(dconf)
    css.serve(dconf, load_publishers(dconf), log_level, request_log)


@cli.command("serving-plan")
@CONFIG
@click.option("--documents-host", default="localhost", help="Host the Solid server runs on, as the proxy reaches it")
def serving_plan(configfile, documents_host):
    """Write how to serve the benchmark from other containers, as jbr does (serving.json)."""
    dconf = config(configfile)
    path = dconf.path("serving.json")
    Path(path).write_text(json.dumps(css.serving_plan(dconf, load_publishers(dconf), documents_host), indent=1))
    click.echo(path)


@cli.command("build-workload")
@CONFIG
def build_workload(configfile):
    """Generate the query instances and their reference answers (workload/)."""
    dconf = loaded(configfile)
    records = workload.build(dconf)
    click.echo(f"{sum(bool(r.get('selected')) for r in records)} instances selected, "
               f"see {dconf.path('workload-summary.csv')}")


@cli.command()
@CONFIG
@click.argument("queryfile", type=click.Path(exists=True, dir_okay=False))
def check(configfile, queryfile):
    """Analyse one query (sources, reachability, delegation gain) and print the result."""
    dconf = loaded(configfile)
    click.echo(json.dumps(workload.check(dconf, Path(queryfile).read_text()), indent=2))


@cli.command("all")
@CONFIG
@click.pass_context
def all_steps(ctx, configfile):
    """Run catalog, members, publish, load, fragment and build-workload."""
    ctx.invoke(catalog_cmd, configfile=configfile, force=False)
    ctx.invoke(members, configfile=configfile, force=False)
    ctx.invoke(publish, configfile=configfile)
    ctx.invoke(load, configfile=configfile)
    ctx.invoke(fragment_cmd, configfile=configfile)
    ctx.invoke(build_workload, configfile=configfile)


if __name__ == "__main__":
    cli()

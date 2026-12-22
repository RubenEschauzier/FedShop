"""Generate the raw data with FedShop's WatDiv templates: the product catalog, the shops and the review sites."""
import hashlib
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from omegaconf import OmegaConf

from ..utils import load_config
from .common import LOGGER, number, read_nquads
from .markets import pool_size


def watdiv_dir(dconf):
    """The directory of the product catalog."""
    return dconf.path("catalog", "watdiv")


def run_seed(dconf, run):
    """The seed of one WatDiv run."""
    # With one seed for all runs, every shop would get the same offers
    return int.from_bytes(hashlib.sha256(f"{dconf.watdiv_conf['seed']}|{run}".encode()).digest()[:4], "big")


def run_config(dconf, run):
    """The FedShop config of one WatDiv run."""
    # The config's resolvers (omega_conf.py) draw template parameters from numpy's global generator
    np.random.seed(run_seed(dconf, run))
    return load_config(dconf.configfile)


def watdiv_env(dconf, run):
    """The environment that makes a WatDiv run reproducible (scripts/watdiv-seed.patch)."""
    return {**os.environ, "WATDIV_SEED": str(run_seed(dconf, run)), "WATDIV_TODAY": str(dconf.watdiv_conf["today"])}


def generate(dconf, force=False):
    """Generate the product catalog. An existing one is kept unless force is set."""
    out = Path(watdiv_dir(dconf))
    if force and out.exists():
        shutil.rmtree(out)   # or a smaller catalog would keep old products
    if out.exists() and any(out.glob("Product/*.nq")) and not force:
        have, want = sum(1 for _ in out.glob("Product/*.nq")), int(dconf.brands_conf["products"])
        if have != want:
            raise ValueError(f"The product catalog in {out} has {have} products, but brands.products is {want}: "
                             "regenerate it with --force (types and features follow from the catalog size)")
        LOGGER.info(f"Product catalog already generated in {out}")
        return
    conf = run_config(dconf, "product")
    params = conf.generation.schema.product.params
    params.product_n = int(dconf.brands_conf["products"])
    params.producer_n = int(dconf.brands_conf["count"])
    conf.generation.schema.product.export_output_dir = str(out)
    configfile = dconf.path("catalog", "config.yaml")
    OmegaConf.save(conf, configfile, resolve=True)   # sets the number of types and features from product_n
    LOGGER.info(f"Generating {params.product_n} products for {params.producer_n} brands with WatDiv...")
    subprocess.run([sys.executable, "-m", "fedshop.generate", "generate", configfile, "product", str(out)], check=True,
                   env=watdiv_env(dconf, "product"))


def fedshop_count(rng, avg, mu=3, sigma=1):
    """A number of offers or reviews, drawn as FedShop's normal_dist(mu, sigma, avg) does."""
    value = rng.gauss(mu, sigma)
    while value < 0:
        value = rng.gauss(mu, sigma)
    return int((value / mu) * avg + 1)


def generate_members(dconf, force=False):
    """Generate every shop and review site from the catalog. Existing ones are kept unless force is set."""
    out = dconf.dir("members")
    conf = dconf.members_conf
    for name in dconf.member_names:
        target = out / f"{name}.nq"
        if target.exists() and not force:
            continue
        section = "vendor" if name.startswith("vendor") else "ratingsite"
        rng = random.Random(f"{conf['seed']}|{name}")
        cfg = run_config(dconf, name)
        schema = cfg.generation.schema[section]
        schema.params.product_n = pool_size(dconf)   # publishing maps these to the products of its market
        if section == "vendor":
            schema.params.offer_n = size = fedshop_count(rng, float(conf["offers"]))
        else:
            schema.params.review_n = size = fedshop_count(rng, float(conf["reviews"]))
            schema.params.person_n = max(1, size // int(conf.get("reviews_per_reviewer", 20)))
        schema.export_output_dir = str(out)
        schema.export_dep_output_dir = watdiv_dir(dconf)
        configfile = str(out / f"{name}.config.yaml")
        OmegaConf.save(cfg, configfile, resolve=True)
        LOGGER.info(f"Generating {name} ({size} {'offers' if section == 'vendor' else 'reviews'})...")
        subprocess.run([sys.executable, "-m", "fedshop.generate", "generate", configfile, section, str(target),
                        "--id", str(number(name))], check=True, stdout=subprocess.DEVNULL, env=watdiv_env(dconf, name))


def brand_sizes(n_products, count, zipf, min_products):
    """The number of products of each brand, largest first: proportional to rank^-zipf."""
    weights = [(k + 1) ** -zipf for k in range(count)]
    total = sum(weights)
    sizes = [max(min_products, math.floor(n_products * w / total)) for w in weights]
    sizes[0] += n_products - sum(sizes)   # the largest brand takes what rounding leaves
    if sizes[0] < min_products:
        raise ValueError("brands.products is too small for brands.count and brands.min_products")
    return sizes


class Catalog:
    """The generated products and which brand sells each of them."""

    def __init__(self, dconf):
        conf = dconf.brands_conf
        self.n = int(conf["products"])
        if self.n < dconf.pool:
            raise ValueError(f"brands.products ({self.n}) must be at least members.pool ({dconf.pool})")
        self.count = int(conf["count"])
        self.sizes = brand_sizes(self.n, self.count, float(conf["zipf"]), int(conf["min_products"]))
        order = list(range(self.n))
        random.Random(conf["seed"]).shuffle(order)
        self.brand_of = {}
        start = 0
        for brand, size in enumerate(self.sizes):
            for n in order[start:start + size]:
                self.brand_of[n] = brand
            start += size
        self.dir = Path(watdiv_dir(dconf))

    def product(self, n):
        """The triples of product n."""
        return list(read_nquads(self.dir / "Product" / f"Product{n}.nq"))

    def producer(self, brand):
        """The triples of a brand's record."""
        # WatDiv only writes the producers it happened to draw. A brand without a record borrows the next one.
        for k in range(self.count):
            source = (brand + k) % self.count
            path = self.dir / "Producer" / f"Producer{source}.nq"
            if path.exists():
                if k:
                    LOGGER.warning(f"WatDiv wrote no Producer{brand}: it borrows Producer{source}'s record")
                return list(read_nquads(path))
        raise FileNotFoundError(f"No producer records in {self.dir / 'Producer'}")

    def type_numbers(self):
        """The numbers of all product types."""
        return sorted(int(p.stem[len("ProductType"):]) for p in (self.dir / "ProductType").glob("*.nq"))

    def taxonomy_files(self):
        """The files of all product types and features."""
        for kind in ("ProductType", "ProductFeature"):
            yield from sorted((self.dir / kind).glob("*.nq"))

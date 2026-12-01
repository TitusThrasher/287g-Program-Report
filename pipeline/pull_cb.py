"""Pull Census cartographic boundary shapefiles (1:500k, national). Network only;
writes raw/cb/<vintage>/<date>/. Replaces the earlier pull_tiger.py.

    python -m pipeline.pull_cb
    python -m pipeline.pull_cb --only county state
"""
import argparse
import sys

from .pull.common import SOURCES
from .pull.listed import pull_listed

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--vintage", nargs="+", default=sorted(SOURCES["cb"]), choices=sorted(SOURCES["cb"]))
    p.add_argument("--only", nargs="+")
    p.add_argument("--date")
    a = p.parse_args()
    sys.exit(pull_listed("cb", a.vintage, a.date, a.only))

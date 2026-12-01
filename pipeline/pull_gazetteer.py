"""Pull Census Gazetteer national files. Network only; writes raw/gazetteer/<vintage>/<date>/.

    python -m pipeline.pull_gazetteer                 # 2024 (joins) and 2026 (drift check)
    python -m pipeline.pull_gazetteer --vintage 2024 --only counties place
"""
import argparse
import sys

from .pull.common import SOURCES
from .pull.listed import pull_listed

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--vintage", nargs="+", default=sorted(SOURCES["gazetteer"]), choices=sorted(SOURCES["gazetteer"]))
    p.add_argument("--only", nargs="+", help="substrings of filenames to fetch, e.g. counties place")
    p.add_argument("--date", help="fetch-date folder (default today); reuse to resume")
    a = p.parse_args()
    sys.exit(pull_listed("gazetteer", a.vintage, a.date, a.only))

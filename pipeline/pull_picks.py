"""Pull worklist decisions published from the Sheet's `_geo_worklist` tab.
Network only; writes raw/sheet/picks/<date>/geo_worklist.csv (committed as an audit trail).

    SHEET_PICKS_CSV_URL=https://docs.google.com/.../pub?gid=...&single=true&output=csv \
        python -m pipeline.pull_picks
"""
import os
import sys

from .pull.common import fetch, finish, run_folder

if __name__ == "__main__":
    url = os.environ.get("SHEET_PICKS_CSV_URL", "").strip()
    if not url:
        print("SHEET_PICKS_CSV_URL not set; skipping picks")
        sys.exit(0)
    if not url.startswith("https://docs.google.com/"):
        print("SHEET_PICKS_CSV_URL must be a docs.google.com published-CSV link", file=sys.stderr)
        sys.exit(2)
    run = run_folder("sheet/picks", "current")
    fetch(run, "geo_worklist.csv", url)
    sys.exit(finish(run))

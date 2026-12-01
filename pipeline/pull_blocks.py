"""Pull block-level files for coverage atoms. Shared with analysis/election-2026/.
Network only; writes raw/blocks/<grf|pl2020>/<date>/.

    CENSUS_API_KEY=... python -m pipeline.pull_blocks
    python -m pipeline.pull_blocks --part grf --states 40

Two parts:
  grf     Geographic Reference Files - Codes, one pipe-delimited file per state.
          2020 tabulation blocks, split blocks marked by TABBLKSUFX1, with current
          county, cousub, place, school district (LEA) and 120th CD codes, plus
          AREALAND per (split) block. Layout:
          https://www.census.gov/programs-surveys/geography/technical-documentation/records-layout/grf-record-layouts.html
  pl2020  2020 Census block population (P1_001N) from the PL 94-171 API, one
          call per county (~3,200 calls). The county list comes from the same API.
          Without CENSUS_API_KEY the API allows about 500 calls a day, so a key
          is required for this part.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .geo.schema import ISLAND_AREAS, STATE_FIPS
from .pull.common import SOURCES, fetch, finish, run_folder
from .pull_acs import api_url

BLOCK_STATES = sorted(f for s, f in STATE_FIPS.items() if s not in ISLAND_AREAS)


def pull_grf(states: list[str], vintage: str, date: str | None) -> int:
    cfg = SOURCES["grf"][vintage]
    run = run_folder("blocks/grf", vintage, date)
    for fips in states:
        name = cfg["pattern"].format(fips=fips)
        fetch(run, name, cfg["base"] + name, timeout=600)
    return finish(run)


def pull_pl2020(states: list[str], date: str | None) -> int:
    if not os.environ.get("CENSUS_API_KEY"):
        print("pl2020 needs CENSUS_API_KEY (about 3,200 calls).", file=sys.stderr)
        return 2
    cfg = SOURCES["dec2020_block_pop"]["2020"]
    run = run_folder("blocks/pl2020", "2020", date)
    counties = fetch(run, "pl2020_counties.json",
                     api_url(cfg["endpoint"], ["NAME"], "county:*", "state:*"))
    if counties.status == "failed":
        return finish(run)
    rows = json.loads((run.folder / "pl2020_counties.json").read_text())
    head = rows[0]
    si, ci = head.index("state"), head.index("county")
    wanted = set(states)
    for r in rows[1:]:
        st, co = r[si], r[ci]
        if st in wanted:
            fetch(run, f"pl2020_block_{st}{co}.json",
                  api_url(cfg["endpoint"], cfg["variables"], "block:*", f"state:{st} county:{co}"))
    return finish(run)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--part", nargs="+", default=["grf", "pl2020"], choices=["grf", "pl2020"])
    p.add_argument("--grf-vintage", default="2025", choices=sorted(SOURCES["grf"]))
    p.add_argument("--states", nargs="+", default=BLOCK_STATES)
    p.add_argument("--date")
    a = p.parse_args(argv)
    status = 0
    if "grf" in a.part:
        status |= pull_grf(a.states, a.grf_vintage, a.date)
    if "pl2020" in a.part:
        status |= pull_pl2020(a.states, a.date)
    return status


if __name__ == "__main__":
    sys.exit(main())

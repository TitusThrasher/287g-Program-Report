"""Pull ACS 2020-2024 5-year total population (B01003) with margins of error.
Network only; writes the API's raw JSON to raw/acs/<vintage>/<date>/.

    CENSUS_API_KEY=... python -m pipeline.pull_acs
    python -m pipeline.pull_acs --geo county place --states 40 48

National calls: state, county, place. Per-state calls: county subdivision and
the three school district types (elementary and secondary exist only in some
states; an empty response is recorded, not treated as a failure).
Island Areas aren't in ACS; their 2020 counts come from a separate pull.
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.parse

from .geo.schema import ISLAND_AREAS, STATE_FIPS
from .pull.common import SOURCES, fetch, finish, run_folder

ACS_STATES = sorted(f for s, f in STATE_FIPS.items() if s not in ISLAND_AREAS)  # 50 + DC + PR

NATIONAL = {
    "state": ("state:*", None),
    "county": ("county:*", "state:*"),
    "place": ("place:*", "state:*"),
}
PER_STATE = {
    "cousub": ("county subdivision:*", "state:{fips} county:*"),
    "sd_unified": ("school district (unified):*", "state:{fips}"),
    "sd_elem": ("school district (elementary):*", "state:{fips}"),
    "sd_sec": ("school district (secondary):*", "state:{fips}"),
}


def api_url(endpoint: str, variables: list[str], for_: str, in_: str | None) -> str:
    q = [("get", ",".join(variables)), ("for", for_)]
    if in_:
        q += [("in", part) for part in in_.split(" ")]
    key = os.environ.get("CENSUS_API_KEY")
    if key:
        q.append(("key", key))
    return endpoint + "?" + urllib.parse.urlencode(q)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--vintage", default="2024", choices=sorted(SOURCES["acs"]))
    p.add_argument("--geo", nargs="+", default=list(NATIONAL) + list(PER_STATE),
                   choices=list(NATIONAL) + list(PER_STATE))
    p.add_argument("--states", nargs="+", default=ACS_STATES, help="state FIPS for per-state geographies")
    p.add_argument("--date")
    a = p.parse_args(argv)

    cfg = SOURCES["acs"][a.vintage]
    run = run_folder("acs", a.vintage, a.date)
    for geo in a.geo:
        if geo in NATIONAL:
            for_, in_ = NATIONAL[geo]
            fetch(run, f"b01003_{geo}.json", api_url(cfg["endpoint"], cfg["variables"], for_, in_))
        else:
            for_, in_tpl = PER_STATE[geo]
            for fips in a.states:
                fetch(run, f"b01003_{geo}_{fips}.json",
                      api_url(cfg["endpoint"], cfg["variables"], for_, in_tpl.format(fips=fips)))
    return finish(run)


if __name__ == "__main__":
    sys.exit(main())

"""Download a fixed list of files named in sources.json (Gazetteer, boundary files)."""
from __future__ import annotations

from .common import SOURCES, fetch, finish, run_folder


def pull_listed(source: str, vintages: list[str], fetch_date: str | None = None, only: list[str] | None = None) -> int:
    status = 0
    for v in vintages:
        cfg = SOURCES[source][v]
        run = run_folder(source, v, fetch_date)
        for name in cfg["files"]:
            if only and not any(o in name for o in only):
                continue
            fetch(run, name, cfg["base"] + name)
        status |= finish(run)
    return status

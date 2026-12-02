"""Build the files the Google Sheet syncs from (geo/sync/).

    agency_geo_current.json   one entry per agreement (UID): status, class, primary
                              geography and every current link. Apps Script reads this.
    agency_geo_current.csv    the same, one row per agreement, for IMPORTDATA or review.
    links_current.csv         one row per current link (the Sheet's `_geo` tab).
    worklist.csv / review.csv the open items (the Sheet's `_geo_worklist` tab).

Everything here is derived from geo/agency_geo.csv (latest row per link) and the
classified agreements, so it can be rebuilt at any time.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .schema import BADGE, LINK_KEY

LEVEL_RANK = {"campus": 0, "airport": 0, "sd_unified": 1, "sd_elem": 1, "sd_sec": 1,
              "place": 2, "cousub": 3, "county_uninc": 4, "county": 4, "state": 5}


def current_links(links: pd.DataFrame) -> pd.DataFrame:
    """Latest row per (uid, geoid, role); rows marked retired are dropped."""
    cur = links.sort_values("added", kind="stable").drop_duplicates(LINK_KEY, keep="last")
    return cur[cur["geo_precision"] != "retired"]


def geo_status(cls: str, links_for_uid: pd.DataFrame, worklisted: bool) -> str:
    if worklisted:
        return "worklist"
    if links_for_uid.empty:
        return "unlinked"
    if cls in BADGE:
        return "statewide_badge"
    if cls == "sub_county":
        return "placed_in_county"
    if cls in ("school_district", "campus", "airport"):
        return "overlay"
    return "linked"


def build(classified: pd.DataFrame, links: pd.DataFrame, worklist: pd.DataFrame,
          names: dict[str, str] | None = None) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    names = names or {}
    cur = current_links(links)
    cur = cur.assign(name=cur["geoid"].map(names).fillna(""))
    uninc = cur["geo_level"].eq("county_uninc")
    cur.loc[uninc, "name"] = cur.loc[uninc, "name"] + " (unincorporated)"
    by_uid = {u: g for u, g in cur.groupby("uid")}
    wl = set(worklist["uid"])
    reasons = worklist.groupby("uid")["reason"].first().to_dict()
    empty = cur.iloc[0:0]

    entries, rows = [], []
    for _, a in classified.drop_duplicates("uid").iterrows():
        g = by_uid.get(a["uid"], empty)
        prim = g[g["role"].isin(["primary", "serves"])].copy()
        prim["rank"] = prim["geo_level"].map(LEVEL_RANK).fillna(9)
        prim = prim.sort_values(["rank", "role"])
        first = prim.iloc[0] if len(prim) else None
        status = geo_status(a["jurisdiction_class"], g, a["uid"] in wl and first is None)
        entry = {
            "uid": a["uid"],
            "state": a["STATE"],
            "agency": a["LAW ENFORCEMENT AGENCY"],
            "agreement_status": a.get("Agreement Status", "Active"),
            "jurisdiction_class": a["jurisdiction_class"],
            "geo_status": status,
            "primary_geoid": first["geoid"] if first is not None else "",
            "primary_level": first["geo_level"] if first is not None else "",
            "primary_name": first["name"] if first is not None else "",
            "geo_precision": first["geo_precision"] if first is not None else
                             (g["geo_precision"].iloc[0] if len(g) else ""),
            "method": first["method"] if first is not None else (g["method"].iloc[0] if len(g) else ""),
            "serves": sorted(prim.loc[prim["role"] == "serves", "geoid"]),
            "counties": sorted(set(g.loc[(g["geo_level"] == "county"), "geoid"])),
            "worklist_reason": reasons.get(a["uid"], "") if status == "worklist" else "",
        }
        entries.append(entry)
        rows.append({**entry, "serves": ";".join(entry["serves"]), "counties": ";".join(entry["counties"])})

    doc = {
        # Data-derived, not the clock: an unchanged run rewrites identical files,
        # so the daily workflow commits nothing.
        "generated_at": str(links["added"].max()) if len(links) else "",
        "vintage": "2024",
        "agreements": len(entries),
        "status_counts": pd.Series([e["geo_status"] for e in entries]).value_counts().to_dict(),
        "entries": entries,
    }
    return doc, pd.DataFrame(rows), cur.drop(columns=[c for c in ("rank",) if c in cur.columns])


def write(out: Path, classified, links, worklist, review, names=None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    doc, flat, cur = build(classified, links, worklist, names)
    (out / "agency_geo_current.json").write_text(json.dumps(doc, indent=1) + "\n")
    flat.to_csv(out / "agency_geo_current.csv", index=False)
    cur.to_csv(out / "links_current.csv", index=False)
    worklist.to_csv(out / "worklist.csv", index=False)
    review.to_csv(out / "review.csv", index=False)
    return doc["status_counts"]

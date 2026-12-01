"""Link agreements to geography. No network: reads committed files only.

    python -m pipeline.link_geo \
        --agreements data/active-agreements/Nov-18-2026-Active.csv \
        --counties raw/gazetteer/2024/<fetch-date>/2024_Gaz_counties_national.txt \
        --out build/geo [--write]

Outputs in --out:
  classified.csv      every agreement with uid, jurisdiction_class and its source
  proposed_links.csv  new link rows this run would append
  worklist.csv        placeable agreements still without a link, with candidates
  gates.txt           gate report
With --write, proposed links are appended to geo/agency_geo.csv (never rewritten).

Linked so far: county class by name (needs --counties), seeded judicial-district
and single-county members, campus/airport custom IDs, and state-level links for
statewide, state-corrections and territory agencies. Place, cousub and school
district matching come next, after the Gazetteer pull lands.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

from .geo import gates as G
from .geo.classify import classify, load_seed, unmatched_seed_rows
from .geo.keys import with_keys
from .geo.match import match_county, read_gazetteer
from .geo.schema import AGENCY_GEO_COLUMNS, BADGE, LINK_KEY, STATE_FIPS

ROOT = Path(__file__).resolve().parents[1]
VINTAGE = "2024"


def latest_links(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=AGENCY_GEO_COLUMNS)
    links = pd.read_csv(path, dtype=str, keep_default_na=False)
    return links.sort_values("added", kind="stable").drop_duplicates(LINK_KEY, keep="last")


def _link(uid, geoid, level, role, precision, method, evidence, today):
    return dict(uid=uid, geoid=geoid, geo_level=level, role=role, geo_precision=precision,
                method=method, evidence=evidence, vintage=VINTAGE, added=today)


def propose(classified: pd.DataFrame, existing: pd.DataFrame,
            counties: pd.DataFrame | None, today: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (new link rows, worklist rows)."""
    overridden = set(existing.loc[existing["method"] == "override", "uid"])
    usps = (counties.assign(st=counties["GEOID"].str[:2]).drop_duplicates("st")
            .set_index("st")["USPS"].to_dict()) if counties is not None else {}
    rows, work = [], []

    for _, a in classified.iterrows():
        uid, cls = a["uid"], a["jurisdiction_class"]
        if uid in overridden:
            continue
        fips = STATE_FIPS.get(str(a["STATE"]).strip().upper())
        if cls in BADGE:
            if fips:
                rows.append(_link(uid, fips, "state", "primary", "state_only", "auto_name", "", today))
            else:
                work.append(dict(uid=uid, reason="unknown state", candidates=""))
            continue
        if cls in ("campus", "airport"):
            if a["custom_id"]:
                rows.append(_link(uid, a["custom_id"], cls, "primary", "exact", "seed", "geo/jurisdiction_class.csv", today))
            else:
                work.append(dict(uid=uid, reason=f"{cls}: needs custom ID", candidates=""))
            continue
        if counties is None:
            work.append(dict(uid=uid, reason="no county Gazetteer supplied", candidates=""))
            continue
        st = usps.get(fips, "")
        if a["member_counties"]:  # seeded judicial district or single-county office
            role = "serves" if cls == "judicial_district" else "primary"
            for name in a["member_counties"].split(";"):
                hit = match_county(st, name.strip(), counties)
                if len(hit) == 1:
                    rows.append(_link(uid, hit[0], "county", role, "exact", "seed", "geo/jurisdiction_class.csv", today))
                else:
                    work.append(dict(uid=uid, reason=f"member county '{name}' -> {len(hit)} matches", candidates=";".join(hit)))
            continue
        if cls == "sub_county":
            hit = match_county(st, a["LAW ENFORCEMENT AGENCY"], counties)
            if len(hit) == 1:
                rows.append(_link(uid, hit[0], "county", "contained_in", "sub_county_unplaced", "auto_name", "", today))
            else:
                work.append(dict(uid=uid, reason=f"sub-county: parent county -> {len(hit)} matches", candidates=";".join(hit)))
            continue
        if cls == "county":
            hit = match_county(st, a["LAW ENFORCEMENT AGENCY"], counties)
            if len(hit) == 1:
                rows.append(_link(uid, hit[0], "county", "primary", "exact", "auto_name", "", today))
            else:
                work.append(dict(uid=uid, reason=f"county name -> {len(hit)} matches", candidates=";".join(hit)))
            continue
        if cls == "judicial_district":
            work.append(dict(uid=uid, reason="judicial district: member counties not listed", candidates=""))
            continue
        work.append(dict(uid=uid, reason=f"{cls}: matcher not built yet", candidates=""))

    new = pd.DataFrame(rows, columns=AGENCY_GEO_COLUMNS)
    if not existing.empty and not new.empty:  # drop rows identical to what's already recorded
        cmp = ["uid", "geoid", "role", "geo_level", "geo_precision"]
        new = new.merge(existing[cmp].drop_duplicates(), on=cmp, how="left", indicator=True)
        new = new[new["_merge"] == "left_only"].drop(columns="_merge")
    worklist = pd.DataFrame(work, columns=["uid", "reason", "candidates"]).merge(
        classified[["uid", "STATE", "LAW ENFORCEMENT AGENCY", "SUPPORT TYPE", "jurisdiction_class"]],
        on="uid", how="left")
    return new, worklist


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agreements", required=True)
    p.add_argument("--counties", help="2024 county Gazetteer file")
    p.add_argument("--seed", default=str(ROOT / "geo/jurisdiction_class.csv"))
    p.add_argument("--links", default=str(ROOT / "geo/agency_geo.csv"))
    p.add_argument("--out", default=str(ROOT / "build/geo"))
    p.add_argument("--write", action="store_true", help="append proposed links to --links")
    p.add_argument("--strict", action="store_true", help="exit 1 if a hard gate fails")
    p.add_argument("--today", default=dt.date.today().isoformat())
    args = p.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    agreements = with_keys(pd.read_csv(args.agreements, dtype=str))
    seed = load_seed(args.seed)
    classified = classify(agreements, seed)
    counties = read_gazetteer(args.counties) if args.counties else None
    existing = latest_links(Path(args.links))
    new, worklist = propose(classified, existing, counties, args.today)

    keep = ["uid", "uid_kind", "agency_key", "STATE", "LAW ENFORCEMENT AGENCY", "TYPE",
            "SUPPORT TYPE", "SIGNED", "jurisdiction_class", "class_source", "member_counties", "custom_id"]
    classified[keep].to_csv(out / "classified.csv", index=False)
    new.to_csv(out / "proposed_links.csv", index=False)
    worklist.to_csv(out / "worklist.csv", index=False)

    links_now = pd.concat([existing, new], ignore_index=True)
    results = [
        G.link_vocabulary(links_now), G.geoid_shape(links_now),
        G.no_cross_state(links_now, classified), G.override_evidence(links_now),
        G.county_class_linked(links_now, classified),
        G.provisional_keys(classified), G.duplicate_keys(classified), G.repeated_agency_model(classified),
        G.unresolved_share(links_now, classified), G.judicial_members_cited(classified),
        G.custom_ids_present(classified), G.seed_matched(unmatched_seed_rows(classified, seed)),
    ]
    text, hard_ok = G.report(results)
    (out / "gates.txt").write_text(text + "\n")
    print(text)
    print(f"\n{len(classified)} agreements | {len(new)} new links | {len(worklist)} worklist rows")
    print(classified["jurisdiction_class"].value_counts().to_string())

    if args.write and not new.empty:
        header = not Path(args.links).exists() or Path(args.links).stat().st_size == 0
        new[AGENCY_GEO_COLUMNS].to_csv(args.links, mode="a", header=header, index=False)
        print(f"appended {len(new)} rows to {args.links}")
    return 0 if (hard_ok or not args.strict) else 1


if __name__ == "__main__":
    sys.exit(main())

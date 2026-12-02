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
from .geo.match import (MunicipalIndex, dash_suffix, location_zip, match_county, match_school_district,
                        read_gazetteer)
from .geo import sync
from .geo.schema import AGENCY_GEO_COLUMNS, BADGE, CUSTOM_ID, GEOID_LENGTH, LINK_KEY, STATE_FIPS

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


def parse_member(item: str) -> tuple[str, str]:
    """'Morris Township (Greene)' -> ('Morris Township', 'Greene'); 'Baden' -> ('Baden', '')."""
    item = item.strip()
    if item.endswith(")") and "(" in item:
        name, cty = item[:-1].rsplit("(", 1)
        return name.strip(), cty.strip()
    return item, ""


def _place_counties(place_county: pd.DataFrame | None) -> dict[str, list[str]]:
    """place GEOID -> counties it touches, largest 2020 population first."""
    if place_county is None:
        return {}
    pc = place_county.sort_values(["place", "pop2020"], ascending=[True, False])
    return pc.groupby("place")["county"].apply(list).to_dict()


def propose(classified: pd.DataFrame, existing: pd.DataFrame,
            counties: pd.DataFrame | None, today: str,
            muni: MunicipalIndex | None = None,
            place_county: pd.DataFrame | None = None,
            zcta_county: pd.DataFrame | None = None,
            districts: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (new link rows, worklist rows)."""
    pcs = _place_counties(place_county)
    zips = zcta_county.groupby("zcta")["county"].apply(set).to_dict() if zcta_county is not None else {}

    def parent_counties(level: str, geoid: str) -> list[str]:
        return [geoid[:5]] if level == "cousub" else pcs.get(geoid, [])

    def tie_break(a, st, level, ents):
        """Several same-named places/townships: keep the one in the county the
        agreement's ZIP falls in, else the county named in the record (the
        hand-entered COUNTY column or a ' - County' suffix). Never makes a match
        on its own: it only chooses among exact name matches."""
        hints = [("auto_zip", zips.get(location_zip(a.get("Location", "")), set()))]
        for text in (a.get("COUNTY", ""), dash_suffix(a["LAW ENFORCEMENT AGENCY"])):
            if isinstance(text, str) and text.strip() and counties is not None:
                hints.append(("auto_county_hint", set(match_county(st, text.split(",")[0], counties))))
        picks = {}
        for method, cset in hints:
            keep = [g for g in ents if set(parent_counties(level, g)) & cset]
            if len(keep) == 1:
                picks.setdefault(method, keep[0])
        if not picks:
            return None, None
        method = "auto_zip" if "auto_zip" in picks else "auto_county_hint"
        if len(set(picks.values())) > 1:
            review.append(dict(uid=a["uid"], STATE=a["STATE"], agency=a["LAW ENFORCEMENT AGENCY"],
                               zip_pick=picks.get("auto_zip", ""), county_pick=picks.get("auto_county_hint", ""),
                               COUNTY=a.get("COUNTY", ""), Location=a.get("Location", ""),
                               note="ZIP used; check the record's COUNTY or Location"))
        return picks[method], method
    overridden = set(existing.loc[existing["method"] == "override", "uid"])
    usps = (counties.assign(st=counties["GEOID"].str[:2]).drop_duplicates("st")
            .set_index("st")["USPS"].to_dict()) if counties is not None else {}
    rows, work = [], []
    review = []  # tie-breaks where the ZIP and the record's county disagree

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
        if a["member_counties"] or a.get("member_places", ""):  # seeded members
            # A single-county office is the county; a district, jail authority or
            # regional department serves each member.
            role = "primary" if cls == "county" else "serves"
            src = "geo/jurisdiction_class.csv"
            for name in filter(None, (n.strip() for n in a["member_counties"].split(";"))):
                hit = match_county(st, name, counties)
                if len(hit) == 1:
                    rows.append(_link(uid, hit[0], "county", role, "exact", "seed", src, today))
                else:
                    work.append(dict(uid=uid, reason=f"member county '{name}' -> {len(hit)} matches", candidates=";".join(hit)))
            for item in filter(None, (n.strip() for n in str(a.get("member_places", "")).split(";"))):
                name, cty = parse_member(item)
                chit = match_county(st, cty, counties) if cty else []
                if cty and len(chit) != 1:
                    work.append(dict(uid=uid, reason=f"member '{item}': county -> {len(chit)} matches", candidates=";".join(chit)))
                    continue
                if name.lower() == "unincorporated":
                    if not chit:
                        work.append(dict(uid=uid, reason=f"member '{item}': unincorporated needs a county", candidates=""))
                        continue
                    rows.append(_link(uid, chit[0], "county_uninc", role, "exact", "seed", src, today))
                    rows.append(_link(uid, chit[0], "county", "contained_in", "exact", "seed", src, today))
                    continue
                level, ents = muni.match(st, name) if muni is not None else ("", [])
                if chit:
                    ents = [g for g in ents if chit[0] in parent_counties(level, g)]
                if len(ents) != 1:
                    work.append(dict(uid=uid, reason=f"member '{item}' -> {len(ents)} matches", candidates=";".join(ents)))
                    continue
                rows.append(_link(uid, ents[0], level, role, "exact", "seed", src, today))
                for c in parent_counties(level, ents[0]):
                    rows.append(_link(uid, c, "county", "contained_in", "exact", "seed", src, today))
            continue
        if cls == "sub_county":
            hit = match_county(st, a["LAW ENFORCEMENT AGENCY"], counties)
            if len(hit) != 1 and muni is not None:  # "Shohola Township Constable" -> township -> county
                level, ents = muni.match(st, a["LAW ENFORCEMENT AGENCY"])
                if len(ents) == 1:
                    parents = parent_counties(level, ents[0])
                    hit = parents[:1]  # placement only: the county holding most of it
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
        if cls == "school_district" and districts:
            level, ents = match_school_district(st, a["LAW ENFORCEMENT AGENCY"], districts)
            if len(ents) == 1:
                rows.append(_link(uid, ents[0], level, "primary", "exact", "auto_name", "", today))
            else:
                work.append(dict(uid=uid, reason=f"school district -> {len(ents)} matches", candidates=";".join(ents)))
            continue
        if cls == "regional":
            work.append(dict(uid=uid, reason="regional: member municipalities or counties needed", candidates=""))
            continue
        if cls in ("municipal", "township") and muni is not None:
            level, ents = muni.match(st, a["LAW ENFORCEMENT AGENCY"])
            method = "auto_name"
            if len(ents) > 1:
                pick, how = tie_break(a, st, level, ents)
                if pick:
                    ents, method = [pick], how
            if len(ents) == 1:
                rows.append(_link(uid, ents[0], level, "primary", "exact", method, "", today))
                for c in parent_counties(level, ents[0]):
                    rows.append(_link(uid, c, "county", "contained_in", "exact", method, "", today))
            else:
                work.append(dict(uid=uid, reason=f"{cls}: place/cousub -> {len(ents)} matches",
                                 candidates=";".join(ents)))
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
    propose.review = pd.DataFrame(review, columns=["uid", "STATE", "agency", "zip_pick", "county_pick",
                                                   "COUNTY", "Location", "note"])
    return new, worklist


def picks_to_overrides(picks: pd.DataFrame, levels: dict[str, set], today: str) -> tuple[pd.DataFrame, list[str]]:
    """Worklist decisions from the Sheet -> override rows. A pick needs uid,
    chosen_geoid and evidence; role defaults to primary. Bad picks are returned
    as messages and skipped, never guessed."""
    rows, problems = [], []
    for _, r in picks.fillna("").iterrows():
        uid, g, ev = str(r.get("uid", "")).strip(), str(r.get("chosen_geoid", "")).strip(), str(r.get("evidence", "")).strip()
        role = str(r.get("role", "")).strip() or "primary"
        if not (uid and g):
            continue
        if not ev:
            problems.append(f"{uid}: pick {g} has no evidence; left on the worklist")
            continue
        level = str(r.get("geo_level", "")).strip()
        if not level:
            m = CUSTOM_ID.match(g)
            cands = [m.group(1)] if m else [lv for lv, ids in levels.items() if g in ids]
            if len(cands) != 1:
                problems.append(f"{uid}: can't tell what {g} is ({cands or 'unknown GEOID'}); add geo_level")
                continue
            level = cands[0]
        if level in GEOID_LENGTH and len(g) != GEOID_LENGTH[level]:
            problems.append(f"{uid}: {g} is not a {level} GEOID")
            continue
        rows.append(_link(uid, g, level, role, "exact", "override", ev, today))
    return pd.DataFrame(rows, columns=AGENCY_GEO_COLUMNS), problems


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agreements", required=True)
    p.add_argument("--gazetteer-dir", help="folder of 2024 Gazetteer zips; fills --counties/--places/--cousubs and school districts")
    p.add_argument("--counties", help="2024 county Gazetteer file")
    p.add_argument("--places", help="2024 place Gazetteer file")
    p.add_argument("--cousubs", help="2024 county subdivision Gazetteer file")
    p.add_argument("--place-county", default=str(ROOT / "geo/derived/place_county.csv"),
                   help="place x county crosswalk from build_blocks")
    p.add_argument("--zcta-county", default=str(ROOT / "geo/derived/zcta_county.csv"),
                   help="ZCTA x county crosswalk from build_blocks")
    p.add_argument("--seed", default=str(ROOT / "geo/jurisdiction_class.csv"))
    p.add_argument("--links", default=str(ROOT / "geo/agency_geo.csv"))
    p.add_argument("--out", default=str(ROOT / "build/geo"))
    p.add_argument("--write", action="store_true", help="append proposed links to --links")
    p.add_argument("--picks", help="worklist decisions exported from the Sheet (uid, chosen_geoid, evidence[, geo_level, role])")
    p.add_argument("--sync-out", help="write the Sheet sync files here (e.g. geo/sync)")
    p.add_argument("--strict", action="store_true", help="exit 1 if a hard gate fails")
    p.add_argument("--today", default=dt.date.today().isoformat())
    args = p.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    agreements = with_keys(pd.read_csv(args.agreements, dtype=str))
    seed = load_seed(args.seed)
    classified = classify(agreements, seed)
    districts = {}
    if args.gazetteer_dir:
        gd = Path(args.gazetteer_dir)
        pick = lambda key: next(iter(sorted(gd.glob(f"*_Gaz_{key}_national.zip"))), None)
        args.counties = args.counties or pick("counties")
        args.places = args.places or pick("place")
        args.cousubs = args.cousubs or pick("cousubs")
        for level, key in (("sd_unified", "unsd"), ("sd_elem", "elsd"), ("sd_sec", "scsd")):
            f = pick(key)
            if f:
                districts[level] = read_gazetteer(f)
    counties = read_gazetteer(args.counties) if args.counties else None
    existing = latest_links(Path(args.links))
    # Name lookup for the sync files, and the GEOID sets used to read worklist picks.
    names: dict[str, str] = {}
    levels: dict[str, set] = {}
    gaz = {"county": counties}
    if args.places:
        gaz["place"] = read_gazetteer(args.places)
    if args.cousubs:
        gaz["cousub"] = read_gazetteer(args.cousubs)
    gaz.update(districts)
    for level, df in gaz.items():
        if df is not None:
            names.update(dict(zip(df["GEOID"], df["NAME"])))
            levels[level] = set(df["GEOID"])
    names.update({f: s.title() for s, f in STATE_FIPS.items()})
    levels["state"] = set(STATE_FIPS.values())
    pc_path = Path(args.place_county)
    place_county = pd.read_csv(pc_path, dtype={"place": str, "county": str}) if pc_path.exists() else None
    pick_rows, pick_problems = pd.DataFrame(columns=AGENCY_GEO_COLUMNS), []
    if args.picks and Path(args.picks).exists():
        pick_rows, pick_problems = picks_to_overrides(pd.read_csv(args.picks, dtype=str), levels, args.today)
        # a picked place or township gets its counties, the same as an automatic match
        pcs_map = _place_counties(place_county)
        extra = []
        for r in pick_rows.itertuples():
            if r.role == "primary" and r.geo_level in ("place", "cousub"):
                for c in ([r.geoid[:5]] if r.geo_level == "cousub" else pcs_map.get(r.geoid, [])):
                    extra.append(_link(r.uid, c, "county", "contained_in", "exact", "override", r.evidence, args.today))
        pick_rows = pd.concat([pick_rows, pd.DataFrame(extra, columns=AGENCY_GEO_COLUMNS)], ignore_index=True)
        cmp = ["uid", "geoid", "role", "geo_level", "method"]
        if not existing.empty and not pick_rows.empty:  # a pick already recorded is not appended again
            pick_rows = pick_rows.merge(existing[cmp].drop_duplicates(), on=cmp, how="left", indicator=True)
            pick_rows = pick_rows[pick_rows["_merge"] == "left_only"].drop(columns="_merge")
        existing = pd.concat([existing, pick_rows], ignore_index=True)
    muni = MunicipalIndex(gaz["place"], gaz["cousub"]) if "place" in gaz and "cousub" in gaz else None
    zc_path = Path(args.zcta_county)
    zcta_county = pd.read_csv(zc_path, dtype={"zcta": str, "county": str}) if zc_path.exists() else None
    new, worklist = propose(classified, existing, counties, args.today, muni, place_county, zcta_county,
                            districts)

    keep = ["uid", "uid_kind", "agency_key", "STATE", "LAW ENFORCEMENT AGENCY", "TYPE", "COUNTY", "Location",
            "SUPPORT TYPE", "SIGNED", "Agreement Status", "Removed",
            "jurisdiction_class", "class_source", "member_counties", "member_places", "custom_id"]
    for col in ("Agreement Status", "Removed", "COUNTY", "Location"):
        if col not in classified.columns:  # the separate Active/Canceled files lack some of these
            classified[col] = "Active" if col == "Agreement Status" else ""
    classified[keep].to_csv(out / "classified.csv", index=False)
    new.to_csv(out / "proposed_links.csv", index=False)
    worklist.to_csv(out / "worklist.csv", index=False)
    review = getattr(propose, "review", pd.DataFrame())
    review.to_csv(out / "review.csv", index=False)

    links_now = pd.concat([existing, new], ignore_index=True)
    worklist = worklist[~worklist["uid"].isin(set(pick_rows["uid"]))]
    # Hard checks run on active agreements. Canceled rows are linked too (timeline,
    # canceled map), but a data error in a removed agreement must not fail the build.
    active = classified[classified["Agreement Status"].eq("Active")]
    canceled = classified[~classified["Agreement Status"].eq("Active")]
    G_active = lambda g: g  # noqa: E731  (kept for readability below)
    results = [
        G.link_vocabulary(links_now), G.geoid_shape(links_now),
        G.no_cross_state(links_now, classified), G.override_evidence(links_now),
        G_active(G.county_class_linked(links_now, active)),
        G.provisional_keys(classified), G.duplicate_keys(classified), G.repeated_agency_model(active),
        G.unresolved_share(links_now, active),
        G.unresolved_share(links_now, canceled, limit=1.01, name="unresolved_canceled"),
        G.judicial_members_cited(active), G.custom_ids_present(active),
        G.seed_matched(unmatched_seed_rows(classified, seed)), G.single_primary(links_now),
    ]
    text, hard_ok = G.report(results)
    (out / "gates.txt").write_text(text + "\n")
    print(text)
    print(f"\n{len(classified)} agreements | {len(new)} new links | {len(worklist)} worklist rows | "
          f"{len(review)} ZIP/county disagreements in review.csv")
    print(classified["jurisdiction_class"].value_counts().to_string())

    for msg in pick_problems:
        print("PICK:", msg)
    to_append = pd.concat([pick_rows, new], ignore_index=True)
    if args.write and not to_append.empty:
        header = not Path(args.links).exists() or Path(args.links).stat().st_size == 0
        to_append[AGENCY_GEO_COLUMNS].to_csv(args.links, mode="a", header=header, index=False)
        print(f"appended {len(to_append)} rows to {args.links} ({len(pick_rows)} from Sheet picks)")
    if args.sync_out:
        all_links = pd.concat([existing, new], ignore_index=True)
        counts = sync.write(Path(args.sync_out), classified, all_links, worklist, review, names)
        print(f"sync files -> {args.sync_out}: {counts}")
    return 0 if (hard_ok or not args.strict) else 1


if __name__ == "__main__":
    sys.exit(main())

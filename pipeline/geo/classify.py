"""Assign each agreement a jurisdiction_class.

Routing runs on this class, never on ICE's TYPE column, which mislabels
agencies in both directions (Pensacola State College and the circuit
prosecutors are listed as State; Oklahoma's Eighth District DA as County).

Order of precedence:
  1. geo/jurisdiction_class.csv seed row (latest `added` per agency wins)
  2. Island Area                        -> territory
  3. ICE State + corrections name       -> state_corrections
  4. ICE State                          -> statewide
  5. school-district police name        -> school_district
  6. constable / precinct / ward marshal -> sub_county
  7. "<n>th District" DA, judicial circuit -> judicial_district
  8. regional PD, cooperative, metro PD, police authority, regional/district jail,
     jail authority, drug task force       -> regional (members listed by hand)
  9. "<X> County Police Department"     -> county
 10. ICE County                         -> county
 11. ICE Municipality                   -> municipal
Town and city marshals (Texas, Indiana) stay municipal: they cover the town.
Township detection needs the county-subdivision Gazetteer and happens in the
linker, not here.
"""
from __future__ import annotations

import re

import pandas as pd

from .keys import agency_key
from .schema import ISLAND_AREAS, JURISDICTION_CLASS_COLUMNS, JURISDICTION_CLASSES

CORRECTIONS = re.compile(
    r"department of corrections?|correctional services|adult correction|"
    r"division of corrections|corrections and rehabilitation|public safety (?:and|&) corrections",
    re.I,
)
SCHOOL_PD = re.compile(r"public schools|school district|\bisd\b|independent school", re.I)
REGIONAL = re.compile(
    r"\bregional police|police cooperative|metropolitan police|police authority|"
    r"regional jail|district jail|jail authority|drug task force", re.I)
JUDICIAL = re.compile(
    r"district attorney\W+\d+(st|nd|rd|th) district|\bjudicial (district|circuit)\b|"
    r"\b\d+(st|nd|rd|th) (judicial )?(district|circuit) (attorney|prosecut)", re.I)
COUNTY_POLICE = re.compile(r"\bcounty police department\b", re.I)
SUB_COUNTY = re.compile(r"\bconstables?\b|\bprecinct\b|\bward \d+ marshal|justice of the peace", re.I)


def load_seed(path) -> pd.DataFrame:
    seed = pd.read_csv(path, dtype=str, keep_default_na=False)
    if "member_places" not in seed.columns:  # added Dec 2, 2026; older files lack it
        seed["member_places"] = ""
    missing = set(JURISDICTION_CLASS_COLUMNS) - set(seed.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    bad = set(seed["jurisdiction_class"]) - JURISDICTION_CLASSES
    if bad:
        raise ValueError(f"{path}: unknown jurisdiction_class {sorted(bad)}")
    seed["agency_key"] = [agency_key(s, a) for s, a in zip(seed["state"], seed["agency"])]
    # append-only: last row per agency wins (stable sort keeps file order on ties)
    return seed.sort_values("added", kind="stable").drop_duplicates("agency_key", keep="last")


def _rule(row) -> tuple[str, str]:
    state = str(row["STATE"]).strip().upper()
    ice_type = str(row.get("TYPE", "")).strip()
    name = str(row["LAW ENFORCEMENT AGENCY"])
    if state in ISLAND_AREAS:
        return "territory", "rule:island_area"
    if ice_type == "State" and CORRECTIONS.search(name):
        return "state_corrections", "rule:state_corrections"
    if ice_type == "State":
        return "statewide", "rule:ice_state"
    if SCHOOL_PD.search(name):
        return "school_district", "rule:school_name"
    if SUB_COUNTY.search(name):
        return "sub_county", "rule:sub_county_name"
    if JUDICIAL.search(name):
        return "judicial_district", "rule:judicial_name"
    if REGIONAL.search(name):
        return "regional", "rule:regional_name"
    if COUNTY_POLICE.search(name):
        return "county", "rule:county_police_name"
    if ice_type == "County":
        return "county", "rule:ice_county"
    return "municipal", "rule:ice_municipality"


def classify(agreements: pd.DataFrame, seed: pd.DataFrame) -> pd.DataFrame:
    """agreements must already carry `agency_key` (see keys.with_keys)."""
    out = agreements.copy()
    by_key = seed.set_index("agency_key")
    classes, sources, members, places, custom = [], [], [], [], []
    for _, row in out.iterrows():
        k = row["agency_key"]
        if k in by_key.index:
            s = by_key.loc[k]
            classes.append(s["jurisdiction_class"])
            sources.append("seed")
            members.append(s["member_counties"])
            places.append(s["member_places"])
            custom.append(s["custom_id"])
        else:
            c, src = _rule(row)
            classes.append(c)
            sources.append(src)
            members.append("")
            places.append("")
            custom.append("")
    out["jurisdiction_class"] = classes
    out["class_source"] = sources
    out["member_counties"] = members
    out["member_places"] = places
    out["custom_id"] = custom
    return out


def unmatched_seed_rows(agreements: pd.DataFrame, seed: pd.DataFrame) -> pd.DataFrame:
    """Seed rows that match no agreement: renamed by ICE, or canceled."""
    return seed[~seed["agency_key"].isin(set(agreements["agency_key"]))]

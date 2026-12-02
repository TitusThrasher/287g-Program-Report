"""Shared vocabulary for the geography layer.

Every value used in geo/agency_geo.csv and geo/jurisdiction_class.csv is
defined here, so the linker, the coverage step and the gates agree on it.
"""
from __future__ import annotations

import re

# --- agency_geo.csv ----------------------------------------------------------

AGENCY_GEO_COLUMNS = [
    "uid", "geoid", "geo_level", "role", "geo_precision",
    "method", "evidence", "vintage", "added",
]

GEO_LEVELS = {
    "state", "county", "place", "cousub",
    "county_uninc",                 # a county's blocks outside every incorporated place (LVMPD)
    "sd_unified", "sd_elem", "sd_sec",
    "campus", "airport",            # non-Census, IDs carry a prefix
}
ROLES = {"primary", "serves", "contained_in"}
PRECISIONS = {"exact", "partial", "sub_county_unplaced", "state_only",
              "retired"}  # a later row that withdraws an earlier link (append-only correction)
METHODS = {"auto_name", "auto_zip", "auto_county_hint", "auto_point", "override", "seed"}

# One link is identified by these; the latest `added` row per key wins.
LINK_KEY = ["uid", "geoid", "role"]

# GEOID length by Census level. Custom levels use "<level>:<id>".
GEOID_LENGTH = {
    "state": 2, "county": 5, "county_uninc": 5, "place": 7, "cousub": 10,
    "sd_unified": 7, "sd_elem": 7, "sd_sec": 7,
}
CUSTOM_ID = re.compile(r"^(campus|airport):[A-Za-z0-9]+$")

# --- jurisdiction_class.csv --------------------------------------------------

JURISDICTION_CLASS_COLUMNS = [
    "state", "agency", "jurisdiction_class", "member_counties",
    "custom_id", "evidence", "added", "note", "member_places",
]
# member_places: ";"-separated municipalities, each "Name" or "Name (County)" when
# the name repeats in the state, e.g. "Morris Township (Greene)". The token
# "unincorporated (Clark)" means the county outside its incorporated places.

JURISDICTION_CLASSES = {
    "county", "municipal", "township", "school_district", "campus",
    "airport", "judicial_district", "regional", "statewide",
    "state_corrections", "territory", "sub_county",
}

# How each class enters covered population (decided Nov 25 and Dec 1, 2026).
COUNTED = {"county", "municipal", "township", "judicial_district", "regional"}
OVERLAY = {"school_district", "campus", "airport"}
BADGE = {"statewide", "state_corrections", "territory"}
# Constables, precincts, ward marshals: placed inside their county, no population
# (methodology s8.6); counted only in the cov_pop_upper variant.
UNPLACED = {"sub_county"}
assert COUNTED | OVERLAY | BADGE | UNPLACED == JURISDICTION_CLASSES

# --- states ------------------------------------------------------------------

STATE_FIPS = {
    "ALABAMA": "01", "ALASKA": "02", "ARIZONA": "04", "ARKANSAS": "05",
    "CALIFORNIA": "06", "COLORADO": "08", "CONNECTICUT": "09", "DELAWARE": "10",
    "DISTRICT OF COLUMBIA": "11", "FLORIDA": "12", "GEORGIA": "13", "HAWAII": "15",
    "IDAHO": "16", "ILLINOIS": "17", "INDIANA": "18", "IOWA": "19", "KANSAS": "20",
    "KENTUCKY": "21", "LOUISIANA": "22", "MAINE": "23", "MARYLAND": "24",
    "MASSACHUSETTS": "25", "MICHIGAN": "26", "MINNESOTA": "27", "MISSISSIPPI": "28",
    "MISSOURI": "29", "MONTANA": "30", "NEBRASKA": "31", "NEVADA": "32",
    "NEW HAMPSHIRE": "33", "NEW JERSEY": "34", "NEW MEXICO": "35", "NEW YORK": "36",
    "NORTH CAROLINA": "37", "NORTH DAKOTA": "38", "OHIO": "39", "OKLAHOMA": "40",
    "OREGON": "41", "PENNSYLVANIA": "42", "RHODE ISLAND": "44",
    "SOUTH CAROLINA": "45", "SOUTH DAKOTA": "46", "TENNESSEE": "47", "TEXAS": "48",
    "UTAH": "49", "VERMONT": "50", "VIRGINIA": "51", "WASHINGTON": "53",
    "WEST VIRGINIA": "54", "WISCONSIN": "55", "WYOMING": "56",
    "AMERICAN SAMOA": "60", "GUAM": "66", "NORTHERN MARIANA ISLANDS": "69",
    "PUERTO RICO": "72", "U.S. VIRGIN ISLANDS": "78",
}
# Not in the Gazetteer or ACS: need TIGER Island Area boundaries and 2020 Island Areas counts.
ISLAND_AREAS = {"AMERICAN SAMOA", "GUAM", "NORTHERN MARIANA ISLANDS", "U.S. VIRGIN ISLANDS"}

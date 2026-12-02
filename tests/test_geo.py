"""Tests for the geography layer. Run: python -m pytest tests/ -q"""
from pathlib import Path

import pandas as pd
import pytest

from pipeline.geo import gates as G
from pipeline.geo.classify import classify, load_seed, unmatched_seed_rows
from pipeline.geo.coverage import covered_population, eligible_links
from pipeline.geo.keys import normalize_name, with_keys
from pipeline.geo.match import match_county, read_gazetteer
from pipeline.link_geo import propose

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests/fixtures"
SEED = ROOT / "geo/jurisdiction_class.csv"
SNAPSHOT = ROOT / "data/active-agreements/Nov-18-2026-Active.csv"


def agreements(rows):
    cols = ["STATE", "LAW ENFORCEMENT AGENCY", "TYPE", "SUPPORT TYPE", "SIGNED"]
    return with_keys(pd.DataFrame(rows, columns=cols))


def link(uid, geoid, level, role="primary", precision="exact", method="auto_name", evidence=""):
    return dict(uid=uid, geoid=geoid, geo_level=level, role=role, geo_precision=precision,
                method=method, evidence=evidence, vintage="2024", added="2026-12-01")


# --- keys --------------------------------------------------------------------

def test_normalize_name_folds_punctuation_and_ampersand():
    assert normalize_name("Florida A&M University Board of Trustees") == "florida a and m university board of trustees"
    assert normalize_name("Sheriff’s Office") == normalize_name("Sheriff's Office") == "sheriffs office"


def test_same_named_agencies_get_different_provisional_keys():
    a = agreements([
        ["LOUISIANA", "Ward 5 Marshal's Office", "Municipality", "Task Force Model", "9/30/2026"],
        ["LOUISIANA", "Ward 5 Marshal's Office", "Municipality", "Task Force Model", "12/15/2025"],
    ])
    assert a["uid"].nunique() == 2
    assert a["agency_key"].nunique() == 1  # same name: the agency key can't tell them apart


def test_sheet_uid_wins_when_present():
    df = pd.DataFrame([["TEXAS", "Tarrant County Sheriff's Office", "County", "Jail Enforcement Model", "1/1/2025", "abc-123"]],
                      columns=["STATE", "LAW ENFORCEMENT AGENCY", "TYPE", "SUPPORT TYPE", "SIGNED", "UID"])
    out = with_keys(df)
    assert out.loc[0, "uid"] == "abc-123" and out.loc[0, "uid_kind"] == "sheet"


# --- classify ----------------------------------------------------------------

def test_rules_without_seed():
    seed = load_seed(SEED).iloc[0:0]
    a = classify(agreements([
        ["GUAM", "Office Of The Attorney General", "State", "Task Force Model", "9/22/2025"],
        ["IDAHO", "Idaho Department of Correction", "State", "Warrant Service Officer", "8/28/2026"],
        ["WYOMING", "Wyoming State Highway Patrol", "State", "Task Force Model", "7/24/2025"],
        ["OKLAHOMA", "Caney Valley Public Schools Police Department", "Municipality", "Task Force Model", "3/1/2026"],
        ["TEXAS", "Tarrant County Sheriff's Office", "County", "Jail Enforcement Model", "1/1/2025"],
        ["LOUISIANA", "Oil City Police Department", "Municipality", "Task Force Model", "11/13/2026"],
    ]), seed)
    assert a["jurisdiction_class"].tolist() == [
        "territory", "state_corrections", "statewide", "school_district", "county", "municipal"]


@pytest.mark.parametrize("name,ice_type,want", [
    ("Parker County Constable Precinct 1", "County", "sub_county"),
    ("Harris County Constable Precinct 4", "Municipality", "sub_county"),
    ("Ward 5 Marshal's Office", "Municipality", "sub_county"),
    ("Jones Creek Marshal's Office", "Municipality", "municipal"),       # town marshal
    ("Marshall County Sheriff's Office", "County", "county"),           # not a marshal
])
def test_sub_county_rule(name, ice_type, want):
    a = classify(agreements([["TEXAS", name, ice_type, "Task Force Model", "1/1/2026"]]), load_seed(SEED).iloc[0:0])
    assert a.loc[0, "jurisdiction_class"] == want


def test_seed_overrides_ice_type():
    a = classify(agreements([
        ["FLORIDA", "District Board of Trustees of Pensacola State College", "State", "Task Force Model", "9/9/2025"],
        ["OKLAHOMA", "Office of The District Attorney - Eighth District", "County", "Task Force Model", "1/1/2026"],
        ["TEXAS", "Johnson County District Attorney's Office", "State", "Task Force Model", "3/8/2026"],
    ]), load_seed(SEED))
    assert a["jurisdiction_class"].tolist() == ["campus", "judicial_district", "county"]
    assert (a["class_source"] == "seed").all()


def test_seed_is_append_only_last_row_wins(tmp_path):
    seed = pd.read_csv(SEED, dtype=str, keep_default_na=False)
    later = seed[seed["agency"] == "Sanford Airport Police Department"].assign(
        jurisdiction_class="municipal", added="2027-01-01")
    p = tmp_path / "seed.csv"
    pd.concat([seed, later]).to_csv(p, index=False)
    s = load_seed(p)
    assert s.loc[s["agency"] == "Sanford Airport Police Department", "jurisdiction_class"].item() == "municipal"


COMBINED = ROOT / "data/combined/Full-Reconstructed-Agreement-List-01012025toPresent.csv"


@pytest.mark.skipif(not COMBINED.exists(), reason="combined list not in checkout")
def test_seed_matches_combined_list_and_state_rows_reconcile():
    a = with_keys(pd.read_csv(COMBINED, dtype=str, keep_default_na=False))
    assert (a["uid_kind"] == "sheet").all()
    seed = load_seed(SEED)
    c = classify(a, seed)
    # Only superseded spellings may go unmatched (ICE fixed "Distric" -> "District").
    assert set(unmatched_seed_rows(c, seed)["agency"]) <= {"16th Judicial Distric Drug Task Force"}
    counts = c["jurisdiction_class"].value_counts()
    assert counts["campus"] == 18 and counts["territory"] == 3 and counts["airport"] == 4
    st = c[c["TYPE"] == "State"]
    assert set(st["jurisdiction_class"]) <= {"statewide", "state_corrections", "territory",
                                             "judicial_district", "campus", "county", "municipal", "regional"}


# --- match -------------------------------------------------------------------

@pytest.mark.parametrize("fname", ["gaz_counties_2024_sample.txt", "gaz_counties_2026_sample.txt"])
def test_read_gazetteer_sniffs_tab_and_pipe(fname):
    g = read_gazetteer(FIX / fname)
    assert list(g.columns)[:4] == ["USPS", "GEOID", "ANSICODE", "NAME"]
    assert g.loc[g["NAME"] == "Pasco County", "GEOID"].item() == "12101"  # string, zero-safe


@pytest.mark.parametrize("st,agency,want", [
    ("FL", "Leon County Sheriff's Office", ["12073"]),
    ("FL", "Lee County Sheriff's Office", ["12071"]),          # not Leon
    ("FL", "St. Lucie County Sheriff's Office", ["12111"]),
    ("LA", "Calcasieu Parish Sheriff's Office", ["22019"]),
    ("TX", "Johnson County District Attorney's Office", ["48251"]),
    ("TX", "Johnson", ["48251"]),                                # seeded member name
    ("TX", "Leon County Sheriff's Office", []),                  # never crosses states
])
def test_match_county(st, agency, want):
    assert match_county(st, agency, read_gazetteer(FIX / "gaz_counties_2024_sample.txt")) == want


# --- coverage ----------------------------------------------------------------
# Synthetic county 99001: blocks 1-4 in city 9900100 (pop 100 each), blocks 5-6
# outside it (pop 50 each). County 2020 pop 500, ACS 2024 pop 1,000 (so x2).
# County 99002: 2 blocks, pop 200 each; ACS 2024 pop 400.

BLOCKS = pd.DataFrame({
    "block_id": [f"99001000000{i}" for i in range(1, 7)] + ["990020000001", "990020000002"],
    "county": ["99001"] * 6 + ["99002"] * 2,
    "cousub": ["9900100001"] * 6 + ["9900200001"] * 2,
    "place": ["9900100"] * 4 + [None, None, None, None],
    "pop2020": [100, 100, 100, 100, 50, 50, 200, 200],
})
ACS = pd.DataFrame({"county": ["99001", "99002"], "pop_acs2024": [1000, 400]})


def cov(links, classes):
    out = covered_population(pd.DataFrame(links), pd.DataFrame(classes, columns=["uid", "jurisdiction_class", "model"]), BLOCKS, ACS)
    return out.set_index("county")


def test_sheriff_plus_city_counts_people_once():
    c = cov([link("so", "99001", "county"), link("pd", "9900100", "place")],
            [("so", "county", "JEM"), ("pd", "municipal", "TFM")])
    assert c.loc["99001", "cov_pop"] == 1000                      # whole county, once
    assert c.loc["99001", "cov_pop_JEM"] == 1000
    assert c.loc["99001", "cov_pop_TFM"] == 800                   # city blocks only
    assert c.loc["99001", "juris_pop_sum"] == 1800                # old method double counts
    assert c.loc["99001", "overlap_pop"] == 800


def test_city_alone_covers_only_its_blocks():
    c = cov([link("pd", "9900100", "place")], [("pd", "municipal", "TFM")])
    assert c.loc["99001", "cov_pop"] == 800 and c.loc["99002", "cov_pop"] == 0


def test_judicial_district_serves_every_member_county():
    c = cov([link("da", "99001", "county", role="serves"), link("da", "99002", "county", role="serves")],
            [("da", "judicial_district", "TFM")])
    assert c["cov_pop"].tolist() == [1000, 400]


@pytest.mark.parametrize("cls,level,geoid", [
    ("campus", "campus", "campus:123456"),
    ("airport", "airport", "airport:SRQ"),
    ("school_district", "sd_unified", "9900001"),
    ("statewide", "state", "99"),
    ("state_corrections", "state", "99"),
])
def test_overlay_and_badge_classes_never_count(cls, level, geoid):
    precision = "state_only" if level == "state" else "exact"
    c = cov([link("x", geoid, level, precision=precision)], [("x", cls, "TFM")])
    assert c["cov_pop"].sum() == 0


def test_sub_county_class_never_counts():
    c = cov([link("con", "99001", "county", role="contained_in", precision="sub_county_unplaced")],
            [("con", "sub_county", "TFM")])
    assert c["cov_pop"].sum() == 0


def test_contained_in_and_unplaced_links_never_count():
    c = cov([link("con", "99001", "county", role="contained_in"),
             link("unp", "99001", "county", precision="sub_county_unplaced")],
            [("con", "municipal", "TFM"), ("unp", "municipal", "TFM")])
    assert c["cov_pop"].sum() == 0


def test_links_must_belong_to_classified_agreements():
    with pytest.raises(ValueError):
        cov([link("ghost", "99001", "county")], [("so", "county", "JEM")])


# --- gates -------------------------------------------------------------------

def test_geoid_shape_gate():
    links = pd.DataFrame([link("a", "12101", "county"), link("b", "1210", "county"),
                          link("c", "campus:134130", "campus"), link("d", "airport:", "airport"),
                          link("e", "campus:1", "airport")])
    g = G.geoid_shape(links)
    assert not g.ok and {e["uid"] for e in g.examples} == {"b", "d", "e"}


def test_no_cross_state_gate():
    a = agreements([["TEXAS", "Leon County Sheriff's Office", "County", "Task Force Model", "1/1/2026"]])
    bad = pd.DataFrame([link(a.loc[0, "uid"], "12073", "county")])
    assert not G.no_cross_state(bad, a).ok


def test_override_needs_evidence():
    assert not G.override_evidence(pd.DataFrame([link("a", "12101", "county", method="override")])).ok
    assert G.override_evidence(pd.DataFrame([link("a", "12101", "county", method="override", evidence="https://x")])).ok


def test_overlay_rule_gate_on_eligible_links():
    links = pd.DataFrame([link("so", "99001", "county"), link("u", "campus:1", "campus")])
    classes = pd.DataFrame([("so", "county", "JEM"), ("u", "campus", "TFM")], columns=["uid", "jurisdiction_class", "model"])
    assert G.overlay_rule(eligible_links(links, classes)).ok


def test_block_closure_gate():
    assert G.block_closure(BLOCKS).ok
    bad = pd.concat([BLOCKS, BLOCKS.iloc[[0]].assign(county="99002")])
    assert not G.block_closure(bad).ok


def test_cov_le_county_gate():
    assert not G.cov_le_county(pd.DataFrame({"county": ["1"], "cov_pop": [11], "pop_acs2024": [10]})).ok


# --- linker ------------------------------------------------------------------

def test_propose_links_on_fixture():
    a = classify(agreements([
        ["TEXAS", "Johnson County District Attorney's Office", "State", "Task Force Model", "3/8/2026"],
        ["FLORIDA", "Office of the State Attorney Sixth Judicial Circuit", "State", "Task Force Model", "8/28/2025"],
        ["FLORIDA", "Sarasota Manatee Airport Authority Police Department", "Municipality", "Task Force Model", "6/11/2025"],
        ["FLORIDA", "University of Florida Police Department", "Municipality", "Task Force Model", "4/15/2025"],
        ["FLORIDA", "Florida Highway Patrol", "State", "Task Force Model", "2/7/2025"],
        ["FLORIDA", "Leon County Sheriff's Office", "County", "Jail Enforcement Model", "1/1/2020"],
        ["LOUISIANA", "Oil City Police Department", "Municipality", "Task Force Model", "11/13/2026"],
        ["TEXAS", "Parker County Constable Precinct 1", "County", "Task Force Model", "1/1/2026"],
    ]), load_seed(SEED))
    counties = read_gazetteer(FIX / "gaz_counties_2024_sample.txt")
    new, work = propose(a, pd.DataFrame(columns=["uid", "geoid", "role", "geo_level", "geo_precision", "method"]),
                        counties, "2026-12-01")
    got = {(r.geoid, r.geo_level, r.role, r.method) for r in new.itertuples()}
    assert ("48251", "county", "primary", "seed") in got                 # Johnson County DA
    assert {("12101", "county", "serves", "seed"), ("12103", "county", "serves", "seed")} <= got
    assert ("airport:SRQ", "airport", "primary", "seed") in got
    assert ("12", "state", "primary", "auto_name") in got                # highway patrol -> state badge
    assert ("12073", "county", "primary", "auto_name") in got            # sheriff by name
    assert ("48367", "county", "contained_in", "auto_name") in got       # constable: placed, not counted
    assert not any(g == "48367" and r == "primary" for g, _, r, _ in got)
    reasons = set(work["reason"])
    assert "campus: needs custom ID" in reasons                          # UF has no UNITID yet
    assert "municipal: matcher not built yet" in reasons


def test_propose_skips_existing_and_overridden():
    a = classify(agreements([["FLORIDA", "Leon County Sheriff's Office", "County", "Jail Enforcement Model", "1/1/2020"]]),
                 load_seed(SEED))
    counties = read_gazetteer(FIX / "gaz_counties_2024_sample.txt")
    uid = a.loc[0, "uid"]
    same = pd.DataFrame([link(uid, "12073", "county")])
    assert propose(a, same, counties, "2026-12-02")[0].empty
    over = pd.DataFrame([link(uid, "12073", "county", method="override", evidence="https://x")])
    new, work = propose(a, over, counties, "2026-12-02")
    assert new.empty and work.empty


# --- matcher fixes found on the real 2024 Gazetteer (Dec 1, 2026) -------------

def _gaz(rows):
    return pd.DataFrame(rows, columns=["USPS", "GEOID", "NAME"])


def test_match_ignores_spaces_in_county_names():
    g = _gaz([("OK", "40079", "Le Flore County")])
    assert match_county("OK", "LeFlore County Sheriff's Office", g) == ["40079"]


def test_match_independent_city_only_when_no_county_of_that_name():
    g = _gaz([("VA", "51670", "Hopewell city"), ("VA", "51059", "Fairfax County"), ("VA", "51600", "Fairfax city")])
    assert match_county("VA", "Hopewell County Sheriff's Office", g) == ["51670"]
    assert match_county("VA", "Fairfax County Sheriff's Office", g) == ["51059"]


def test_loose_match_needs_the_word_county():
    g = _gaz([("PA", "42059", "Greene County"), ("PA", "42041", "Cumberland County"), ("FL", "12101", "Pasco County")])
    assert match_county("PA", "Greene Township Constable's Office", g) == []
    assert match_county("FL", "Pasco County Board of County Commissioners/ Pasco County Corrections", g) == ["12101"]
    assert match_county("PA", "County of Cumberland Prison", g) == ["42041"]


def test_match_drops_office_words_like_rehabilitation():
    g = _gaz([("FL", "12086", "Miami-Dade County")])
    assert match_county("FL", "Miami-Dade Corrections and Rehabilitation", g) == ["12086"]


# --- municipal matcher ---------------------------------------------------------
from pipeline.geo.match import MunicipalIndex, dash_suffix, location_zip, municipal_core  # noqa: E402

PLACES = pd.DataFrame([
    ("TX", "4874408", "Universal City city", "25", "A"), ("TX", "4879948", "Wolfe City city", "25", "A"),
    ("TX", "4818260", "Cut and Shoot city", "25", "A"), ("TX", "4858928", "Port Mansfield CDP", "57", "S"),
    ("MO", "2963956", "St. Ann city", "25", "A"), ("LA", "2236255", "Houma city", "25", "N"),
    ("AL", "0168280", "Sardis City town", "43", "A"), ("KY", "2151924", "Middlesborough city", "25", "A"),
    ("PA", "4240584", "Kulpmont borough", "21", "A"), ("MI", "2655020", "Monroe city", "25", "A"),
], columns=["USPS", "GEOID", "NAME", "LSAD", "FUNCSTAT"])
COUSUBS = pd.DataFrame([
    ("PA", "4210370496", "Shohola township", "A"), ("PA", "4240584000", "Kulpmont borough", "A"),
    ("NH", "3300761780", "Pittsburg town", "A"), ("MI", "2611555040", "Monroe charter township", "A"),
    ("PA", "4207937344", "Jackson township", "A"), ("PA", "4213337488", "Jackson township", "A"),
], columns=["USPS", "GEOID", "NAME", "FUNCSTAT"])
MUNI = MunicipalIndex(PLACES, COUSUBS)


@pytest.mark.parametrize("st,agency,want", [
    ("TX", "Universal City Police Department", ("place", ["4874408"])),   # 'City' is part of the name
    ("TX", "Wolfe City Police Department", ("place", ["4879948"])),
    ("TX", 'Cut "N" Shoot Police Department', ("place", ["4818260"])),
    ("MO", "Saint Ann Police Department ", ("place", ["2963956"])),
    ("LA", "Houma Police Department", ("place", ["2236255"])),              # nonfunctioning, still the city
    ("AL", "Sardis Police Department", ("place", ["0168280"])),             # "Sardis City town"
    ("KY", "Middlesboro Police Department", ("place", ["2151924"])),
    ("NH", "Pittsburgh Police Department", ("cousub", ["3300761780"])),     # New England town; ICE spelling
    ("PA", "Kulpmont Borough Police Department", ("place", ["4240584"])),   # place preferred over cousub
    ("PA", "Shohola Township Constable's Office", ("cousub", ["4210370496"])),
    ("MI", "Monroe Police Department", ("place", ["2655020"])),             # no hint: the city
    ("MI", "Monroe Township Police Department", ("cousub", ["2611555040"])),
    ("TX", "Port Mansfield Police Department", ("", [])),                   # CDPs never match
    ("PA", "Jackson Township Police Department", ("cousub", ["4207937344", "4213337488"])),  # ambiguous
])
def test_municipal_match(st, agency, want):
    assert MUNI.match(st, agency) == want


def test_municipal_helpers():
    assert municipal_core("Mahoning TWP Police Department - Montour") == (["mahoningtwp", "mahoning"], "township")
    assert dash_suffix("Mahoning TWP Police Department - Montour") == "Montour"
    assert location_zip("849 Bloom Rd., Danville, PA 17821") == "17821"
    assert location_zip("Union Township, PENNSYLVANIA") == ""


@pytest.mark.parametrize("name,want", [
    ("Beaver Valley Regional Police Department", "regional"),
    ("North County Police Cooperative", "regional"),
    ("Las Vegas Metropolitan Police Department", "regional"),
    ("Water Valley Police Department", "municipal"),
    ("St. Charles County Police Department", "county"),
])
def test_regional_and_county_police_rules(name, want):
    a = classify(agreements([["MISSOURI", name, "Municipality", "Task Force Model", "1/1/2026"]]), load_seed(SEED).iloc[0:0])
    assert a.loc[0, "jurisdiction_class"] == want


def test_tie_break_by_zip_then_county_and_flag_disagreement():
    a = classify(agreements([
        ["PENNSYLVANIA", "Jackson Township Police Department", "Municipality", "Task Force Model", "1/1/2026"],
        ["PENNSYLVANIA", "Jackson Township Police Department", "Municipality", "Warrant Service Officer", "1/1/2026"],
        ["PENNSYLVANIA", "Jackson Township Police Department", "Municipality", "Jail Enforcement Model", "1/1/2026"],
    ]).assign(COUNTY=["Lycoming County", "", "Snyder County"],
              Location=["", "Shavertown, PA 99999", "Middleburg, PA 17842"]), load_seed(SEED))
    counties = pd.DataFrame([("PA", "42079", "Luzerne County"), ("PA", "42081", "Lycoming County"),
                             ("PA", "42109", "Snyder County"), ("PA", "42133", "York County")],
                            columns=["USPS", "GEOID", "NAME"])
    cous = COUSUBS.assign(GEOID=COUSUBS["GEOID"].replace({"4207937344": "4208137344", "4213337488": "4210937488"}))
    zc_b = pd.DataFrame({"zcta": ["17842"], "county": ["42081"], "pop2020": [1]})
    new, work = propose(a, pd.DataFrame(columns=["uid", "geoid", "role", "geo_level", "geo_precision", "method"]),
                        counties, "2026-12-01", MunicipalIndex(PLACES, cous), None, zc_b)
    prim = new[new.role == "primary"].set_index("uid")
    # row 0: no ZIP, county text Lycoming -> Lycoming's Jackson township
    assert prim.loc[a.loc[0, "uid"], ["geoid", "method"]].tolist() == ["4208137344", "auto_county_hint"]
    # row 1: ZIP unknown, no county text -> stays ambiguous
    assert a.loc[1, "uid"] in set(work["uid"])
    # row 2: ZIP says Lycoming, COUNTY says Snyder -> ZIP wins, flagged for review
    assert prim.loc[a.loc[2, "uid"], ["geoid", "method"]].tolist() == ["4208137344", "auto_zip"]
    assert propose.review["uid"].tolist() == [a.loc[2, "uid"]]


# --- rules added for the combined list (Dec 2, 2026) ---------------------------
from pipeline.geo.match import match_school_district, sd_core  # noqa: E402


@pytest.mark.parametrize("name,ice_type,want", [
    ("Office of The District Attorney - 22nd District", "Municipality", "judicial_district"),
    ("Southwest Virginia Regional Jail Authority", "County", "regional"),
    ("Albemarle District Jail", "County", "regional"),
    ("Metro Police Authority of Genesee County", "Municipality", "regional"),
    ("COMET Drug Task Force", "Municipality", "regional"),
    ("Tennessee State Constable 4th District", "State", "statewide"),    # ICE State rule comes first
    ("Cass County Constable Precinct 3", "Municipality", "sub_county"),   # not judicial
])
def test_combined_list_rules(name, ice_type, want):
    a = classify(agreements([["TEXAS", name, ice_type, "Task Force Model", "1/1/2026"]]), load_seed(SEED).iloc[0:0])
    assert a.loc[0, "jurisdiction_class"] == want


def test_school_district_matcher():
    unsd = pd.DataFrame([("OK", "4025470", "Caney Valley Public Schools"), ("OK", "4006420", "Caney Public Schools"),
                         ("KS", "2004410", "Caney Valley Unified School District 436")], columns=["USPS", "GEOID", "NAME"])
    d = {"sd_unified": unsd}
    assert sd_core("Caney Valley Unified School District 436") == "caneyvalley"
    assert match_school_district("OK", "Caney Valley Public Schools Police Department", d) == ("sd_unified", ["4025470"])
    assert match_school_district("KS", "Caney Valley USD 436 Police", d) == ("sd_unified", ["2004410"])
    assert match_school_district("OK", "Caney Police Department", d) == ("sd_unified", ["4006420"])  # only if classed SD


def test_sheet_uid_any_shape_is_accepted():
    df = pd.DataFrame([["OKLAHOMA", "Caney Police Department", "Municipality", "Task Force Model", "1/1/2026", "420b8bee"]],
                      columns=["STATE", "LAW ENFORCEMENT AGENCY", "TYPE", "SUPPORT TYPE", "SIGNED", "UID"])
    assert with_keys(df).loc[0, ["uid", "uid_kind"]].tolist() == ["420b8bee", "sheet"]


# --- worklist picks and sync export --------------------------------------------
from pipeline.geo import sync  # noqa: E402
from pipeline.link_geo import picks_to_overrides  # noqa: E402


def test_picks_become_override_rows_and_bad_picks_are_reported():
    levels = {"place": {"4055000"}, "county": {"40109"}, "sd_unified": {"4025470"}}
    picks = pd.DataFrame([
        {"uid": "a1", "chosen_geoid": "4055000", "evidence": "https://example.gov/okc"},
        {"uid": "a2", "chosen_geoid": "40109", "evidence": ""},                       # no evidence
        {"uid": "a3", "chosen_geoid": "9999999", "evidence": "x"},                    # unknown
        {"uid": "a4", "chosen_geoid": "campus:134130", "evidence": "IPEDS"},
        {"uid": "a5", "chosen_geoid": "40109", "evidence": "court site", "role": "serves"},
        {"uid": "a6", "chosen_geoid": "", "evidence": ""},                            # blank row ignored
    ])
    rows, problems = picks_to_overrides(picks, levels, "2026-12-02")
    assert rows[["uid", "geoid", "geo_level", "role", "method"]].values.tolist() == [
        ["a1", "4055000", "place", "primary", "override"],
        ["a4", "campus:134130", "campus", "primary", "override"],
        ["a5", "40109", "county", "serves", "override"]]
    assert len(problems) == 2 and "no evidence" in problems[0] and "can't tell" in problems[1]


def test_sync_entry_and_retired_links():
    classified = pd.DataFrame([
        {"uid": "u1", "STATE": "OKLAHOMA", "LAW ENFORCEMENT AGENCY": "OKC PD", "Agreement Status": "Active",
         "jurisdiction_class": "municipal"},
        {"uid": "u2", "STATE": "FLORIDA", "LAW ENFORCEMENT AGENCY": "FHP", "Agreement Status": "Active",
         "jurisdiction_class": "statewide"},
        {"uid": "u3", "STATE": "ARKANSAS", "LAW ENFORCEMENT AGENCY": "9th West", "Agreement Status": "Active",
         "jurisdiction_class": "judicial_district"},
    ])
    links = pd.DataFrame([
        link("u1", "4055000", "place"), link("u1", "40109", "county", role="contained_in"),
        link("u1", "40027", "county", role="contained_in"),
        {**link("u1", "40027", "county", role="contained_in", precision="retired"), "added": "2026-12-03"},
        link("u2", "12", "state", precision="state_only"),
    ])
    work = pd.DataFrame({"uid": ["u3"], "reason": ["judicial district: member counties not listed"]})
    doc, flat, cur = sync.build(classified, links, work, {"4055000": "Oklahoma City city"})
    e = {x["uid"]: x for x in doc["entries"]}
    assert e["u1"]["geo_status"] == "linked" and e["u1"]["primary_name"] == "Oklahoma City city"
    assert e["u1"]["counties"] == ["40109"]                       # the retired county is gone
    assert e["u2"]["geo_status"] == "statewide_badge"
    assert e["u3"]["geo_status"] == "worklist" and e["u3"]["worklist_reason"].startswith("judicial")
    assert doc["status_counts"] == {"linked": 1, "statewide_badge": 1, "worklist": 1}


# --- seeded members (Dec 2, 2026) ------------------------------------------------
from pipeline.link_geo import parse_member  # noqa: E402


def test_parse_member():
    assert parse_member("Morris Township (Greene)") == ("Morris Township", "Greene")
    assert parse_member("Beverly Hills (St. Louis County)") == ("Beverly Hills", "St. Louis County")
    assert parse_member(" Baden Borough ") == ("Baden Borough", "")


def _member_agreement(state, agency, cls, counties="", places=""):
    a = agreements([[state, agency, "Municipality", "Task Force Model", "1/1/2026"]])
    a = classify(a, load_seed(SEED).iloc[0:0])
    a["jurisdiction_class"], a["member_counties"], a["member_places"] = cls, counties, places
    return a


def test_member_places_serve_and_use_county_to_break_ties():
    counties = _gaz([("PA", "42079", "Luzerne County"), ("PA", "42133", "York County"),
                     ("PA", "42049", "Erie County")])
    a = _member_agreement("PENNSYLVANIA", "Test Regional Police Department", "regional",
                          places="Jackson Township (York);Kulpmont Borough;Jackson Township")
    new, work = propose(a, pd.DataFrame(columns=["uid", "geoid", "role", "geo_level", "geo_precision", "method"]),
                        counties, "2026-12-02", MUNI)
    got = {(r.geoid, r.geo_level, r.role) for r in new.itertuples()}
    assert ("4213337488", "cousub", "serves") in got           # the York County Jackson township
    assert ("42133", "county", "contained_in") in got
    assert ("4240584", "place", "serves") in got
    assert not any(g == "4207937344" for g, _, _ in got)        # Luzerne's Jackson not picked
    assert list(work["reason"]) == ["member 'Jackson Township' -> 2 matches"]


def test_unincorporated_member_and_coverage():
    counties = _gaz([("NV", "32003", "Clark County")])
    a = _member_agreement("NEVADA", "Las Vegas Metropolitan Police Department", "regional",
                          places="unincorporated (Clark)")
    new, work = propose(a, pd.DataFrame(columns=["uid", "geoid", "role", "geo_level", "geo_precision", "method"]),
                        counties, "2026-12-02", MUNI)
    assert ("32003", "county_uninc", "serves") in {(r.geoid, r.geo_level, r.role) for r in new.itertuples()}
    # Coverage: county 99001 has 4 blocks in incorporated place 9900100 and 2 outside it.
    links = [link("m", "99001", "county_uninc", role="serves")]
    classes = pd.DataFrame([("m", "regional", "TFM")], columns=["uid", "jurisdiction_class", "model"])
    with pytest.raises(ValueError):
        covered_population(pd.DataFrame(links), classes, BLOCKS, ACS)
    out = covered_population(pd.DataFrame(links), classes, BLOCKS, ACS, incorporated={"9900100"}).set_index("county")
    assert out.loc["99001", "cov_pop"] == 200                   # 100 of 500 in 2020 -> 20% of ACS 1000

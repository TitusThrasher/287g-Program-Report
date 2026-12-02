"""Accuracy gates. Hard gates fail the build; soft gates are reported.

Each gate returns a Gate with up to 25 example offenders, so a failure names
what to fix.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .schema import (BADGE, COUNTED, CUSTOM_ID, GEO_LEVELS, GEOID_LENGTH, METHODS,
                     OVERLAY, PRECISIONS, ROLES, STATE_FIPS)

HARD, SOFT = "hard", "soft"


@dataclass
class Gate:
    name: str
    level: str
    ok: bool
    detail: str = ""
    examples: list = field(default_factory=list)


def _gate(name, level, bad: pd.DataFrame | list, detail_ok: str, detail_bad: str, cols=None) -> Gate:
    n = len(bad)
    ex = bad[cols].head(25).to_dict("records") if isinstance(bad, pd.DataFrame) and cols else list(bad)[:25]
    return Gate(name, level, n == 0, detail_ok if n == 0 else detail_bad.format(n=n), ex)


# --- hard --------------------------------------------------------------------

def link_vocabulary(links: pd.DataFrame) -> Gate:
    bad = links[~links["geo_level"].isin(GEO_LEVELS) | ~links["role"].isin(ROLES)
                | ~links["geo_precision"].isin(PRECISIONS) | ~links["method"].isin(METHODS)]
    return _gate("link_vocabulary", HARD, bad, "all values known",
                 "{n} links use an unknown level, role, precision or method",
                 ["uid", "geoid", "geo_level", "role", "geo_precision", "method"])


def geoid_shape(links: pd.DataFrame) -> Gate:
    def ok(row) -> bool:
        g, lvl = str(row["geoid"]), row["geo_level"]
        if lvl in ("campus", "airport"):
            return bool(CUSTOM_ID.match(g)) and g.startswith(lvl + ":")
        return g.isdigit() and len(g) == GEOID_LENGTH.get(lvl, -1)
    bad = links[~links.apply(ok, axis=1)] if len(links) else links
    return _gate("geoid_shape", HARD, bad, "every GEOID has the right shape for its level",
                 "{n} links have a malformed GEOID", ["uid", "geoid", "geo_level"])


def no_cross_state(links: pd.DataFrame, agreements: pd.DataFrame) -> Gate:
    fips = agreements.drop_duplicates("uid").set_index("uid")["STATE"].str.upper().map(STATE_FIPS)
    census = links[~links["geo_level"].isin(["campus", "airport"])].copy()
    census["want"] = census["uid"].map(fips)
    bad = census[census["geoid"].str[:2] != census["want"]]
    return _gate("no_cross_state", HARD, bad, "every GEOID is in its agreement's state",
                 "{n} links point outside their agreement's state", ["uid", "geoid", "want"])


def override_evidence(links: pd.DataFrame) -> Gate:
    bad = links[(links["method"] == "override") & (links["evidence"].fillna("").str.strip() == "")]
    return _gate("override_evidence", HARD, bad, "every override cites evidence",
                 "{n} overrides have no evidence", ["uid", "geoid"])


def county_class_linked(links: pd.DataFrame, classified: pd.DataFrame) -> Gate:
    linked = set(links.loc[(links["geo_level"] == "county") & (links["role"] == "primary"), "uid"])
    want = classified[classified["jurisdiction_class"] == "county"]
    bad = want[~want["uid"].isin(linked)]
    return _gate("county_class_linked", HARD, bad, "every county-class agreement has a county link",
                 "{n} county-class agreements have no primary county link",
                 ["uid", "STATE", "LAW ENFORCEMENT AGENCY"])


def overlay_rule(eligible: pd.DataFrame) -> Gate:
    bad = eligible[~eligible["jurisdiction_class"].isin(COUNTED)]
    return _gate("overlay_rule", HARD, bad, "no overlay or statewide class reaches cov_pop",
                 "{n} overlay/badge links would be counted", ["uid", "jurisdiction_class"])


def cov_le_county(coverage: pd.DataFrame) -> Gate:
    bad = coverage[coverage["cov_pop"] > coverage["pop_acs2024"]]
    return _gate("cov_le_county", HARD, bad, "covered population never exceeds county population",
                 "{n} counties have cov_pop above their population", ["county", "cov_pop", "pop_acs2024"])


def block_closure(blocks: pd.DataFrame) -> Gate:
    dup = blocks[blocks["block_id"].duplicated(keep=False)]
    # Compare with the 2020 county in the block ID. Current county can differ
    # (Connecticut's planning regions replaced its counties as county equivalents).
    ref = blocks["tab_county"] if "tab_county" in blocks.columns else blocks["county"]
    bad_county = blocks[ref.str[:5] != blocks["block_id"].str[:5]]
    bad = pd.concat([dup, bad_county]).drop_duplicates("block_id")
    return _gate("block_closure", HARD, bad, "each block appears once, inside its own county",
                 "{n} blocks are duplicated or assigned outside their county", ["block_id", "county"])


# --- soft --------------------------------------------------------------------

def single_primary(links: pd.DataFrame) -> Gate:
    """More than one live primary link for an agreement usually means a stale
    automatic link survived a better match: retire the old one."""
    live = links[(links["role"] == "primary") & (links["geo_precision"] != "retired")]
    live = live.sort_values("added", kind="stable").drop_duplicates(["uid", "geoid", "role"], keep="last")
    live = live[live["geo_precision"] != "retired"]
    bad = live[live["uid"].duplicated(keep=False)]
    return _gate("single_primary", SOFT, bad, "each agreement has at most one primary link",
                 "{n} links belong to agreements with more than one primary", ["uid", "geoid", "geo_level", "method"])


def provisional_keys(classified: pd.DataFrame) -> Gate:
    bad = classified[classified["uid_kind"] == "provisional"]
    return _gate("provisional_keys", SOFT, bad, "all agreements carry the Sheet UID",
                 "{n} agreements use a provisional key (add UID to the weekly export)",
                 ["uid", "STATE", "LAW ENFORCEMENT AGENCY"])


def duplicate_keys(classified: pd.DataFrame) -> Gate:
    bad = classified[classified["uid"].duplicated(keep=False)]
    return _gate("duplicate_keys", SOFT, bad, "no duplicate agreement keys",
                 "{n} rows share a key with another row (duplicate listing or same-model re-sign)",
                 ["uid", "STATE", "LAW ENFORCEMENT AGENCY", "SUPPORT TYPE", "SIGNED"])


def repeated_agency_model(classified: pd.DataFrame) -> Gate:
    """Same state + name + model listed more than once: a duplicate listing,
    a re-sign ICE kept both rows for, or two different agencies sharing a name."""
    k = classified["agency_key"] + "|" + classified["SUPPORT TYPE"].fillna("")
    bad = classified[k.duplicated(keep=False)]
    return _gate("repeated_agency_model", SOFT, bad, "no agency+model listed twice",
                 "{n} rows repeat an agency name and model: check for duplicates or name collisions",
                 ["STATE", "LAW ENFORCEMENT AGENCY", "SUPPORT TYPE", "SIGNED"])


def unresolved_share(links: pd.DataFrame, classified: pd.DataFrame, limit: float = 0.02,
                     name: str = "unresolved_share") -> Gate:
    need = classified[~classified["jurisdiction_class"].isin(BADGE)]
    have = set(links.loc[links["role"].isin(["primary", "serves"]), "uid"])
    sub = set(classified.loc[classified["jurisdiction_class"] == "sub_county", "uid"])
    have |= set(links.loc[links["role"].eq("contained_in") & links["uid"].isin(sub), "uid"])
    bad = need[~need["uid"].isin(have)]
    share = len(bad) / max(len(need), 1)
    g = Gate(name, SOFT, share < limit,
             f"{len(bad)} of {len(need)} placeable agreements unlinked ({share:.1%}; limit {limit:.0%})",
             bad[["uid", "STATE", "LAW ENFORCEMENT AGENCY"]].head(25).to_dict("records"))
    return g


def judicial_members_cited(classified: pd.DataFrame) -> Gate:
    jd = classified[classified["jurisdiction_class"] == "judicial_district"]
    bad = jd[jd["member_counties"].fillna("").eq("")]
    return _gate("judicial_members_listed", SOFT, bad, "every judicial district lists its counties",
                 "{n} judicial-district agreements have no member counties yet",
                 ["STATE", "LAW ENFORCEMENT AGENCY"])


def custom_ids_present(classified: pd.DataFrame) -> Gate:
    cu = classified[classified["jurisdiction_class"].isin(OVERLAY - {"school_district"})]
    bad = cu[cu["custom_id"].fillna("").eq("")]
    return _gate("custom_ids_present", SOFT, bad, "every campus and airport has a custom ID",
                 "{n} campus/airport agreements still need an ID (IPEDS UNITID / FAA code)",
                 ["STATE", "LAW ENFORCEMENT AGENCY"])


def seed_matched(unmatched_seed: pd.DataFrame) -> Gate:
    return _gate("seed_matched", SOFT, unmatched_seed, "every seed row matches an agreement",
                 "{n} seed rows match no agreement (renamed or canceled?)", ["state", "agency"])


def report(gates: list[Gate]) -> tuple[str, bool]:
    lines, hard_ok = [], True
    for g in gates:
        mark = "PASS" if g.ok else ("FAIL" if g.level == HARD else "WARN")
        lines.append(f"[{mark}] {g.level:4} {g.name}: {g.detail}")
        hard_ok &= g.ok or g.level == SOFT
    return "\n".join(lines), hard_ok

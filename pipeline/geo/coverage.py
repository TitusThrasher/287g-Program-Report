"""Covered population on census-block atoms.

A block is covered when any counted link covers it. Each block counts once,
however many agreements cover it. Rules (decided Nov 25 and Dec 1, 2026):

- county link (sheriff, JEM jail catchment, single-county DA) -> every block in the county
- place / cousub link                                         -> its own blocks
- `serves` county link (regional jail, judicial district)     -> every block in each member county
- county_uninc link (LVMPD: Clark County outside its cities)  -> the county's blocks whose place
                                                                is not an incorporated place
- overlay classes (school_district, campus, airport)          -> never counted
- badge classes (statewide, state_corrections, territory)     -> never counted

Blocks carry 2020 counts, so each county's covered share is scaled to its ACS
2020-2024 total.
"""
from __future__ import annotations

import pandas as pd

from .schema import COUNTED

LEVEL_COLUMN = {"county": "county", "cousub": "cousub", "place": "place"}
ELIGIBLE_LEVELS = set(LEVEL_COLUMN) | {"county_uninc"}


def eligible_links(links: pd.DataFrame, classes: pd.DataFrame) -> pd.DataFrame:
    """links: uid, geoid, geo_level, role, geo_precision
    classes: uid, jurisdiction_class, model  (one row per agreement)"""
    df = links.merge(classes[["uid", "jurisdiction_class", "model"]], on="uid", how="left")
    if df["jurisdiction_class"].isna().any():
        missing = sorted(df.loc[df["jurisdiction_class"].isna(), "uid"].unique())
        raise ValueError(f"links without a classified agreement: {missing[:5]}")
    return df[
        df["role"].isin(["primary", "serves"])
        & df["geo_precision"].isin(["exact", "partial"])
        & df["geo_level"].isin(ELIGIBLE_LEVELS)
        & df["jurisdiction_class"].isin(COUNTED)
    ]


def covered_blocks(live: pd.DataFrame, blocks: pd.DataFrame,
                   incorporated: set[str] | None = None) -> pd.DataFrame:
    """One row per (block, uid) hit. blocks: block_id, county, cousub, place, pop2020.
    incorporated: GEOIDs of incorporated places (Gazetteer FUNCSTAT A); needed only
    when a county_uninc link is present."""
    hits = []
    uninc = live.loc[live["geo_level"] == "county_uninc", ["uid", "geoid", "model"]]
    if not uninc.empty:
        if incorporated is None:
            raise ValueError("county_uninc links need the set of incorporated place GEOIDs")
        outside = blocks[~blocks["place"].isin(incorporated)]
        hits.append(outside.merge(uninc, left_on="county", right_on="geoid")
                    [["block_id", "county", "pop2020", "uid", "model"]])
    for level, col in LEVEL_COLUMN.items():
        sel = live.loc[live["geo_level"] == level, ["uid", "geoid", "model"]]
        if not sel.empty:
            hits.append(blocks.merge(sel, left_on=col, right_on="geoid")
                        [["block_id", "county", "pop2020", "uid", "model"]])
    if not hits:
        return pd.DataFrame(columns=["block_id", "county", "pop2020", "uid", "model"])
    return pd.concat(hits, ignore_index=True)


def covered_population(links: pd.DataFrame, classes: pd.DataFrame,
                       blocks: pd.DataFrame, acs_county: pd.DataFrame,
                       incorporated: set[str] | None = None) -> pd.DataFrame:
    """Per-county coverage. acs_county: county, pop_acs2024.

    Columns: county, pop_acs2024, pop2020, cov_pop, cov_pop_<model>...,
    juris_pop_sum (old sum-per-agreement method), overlap_pop."""
    covered = covered_blocks(eligible_links(links, classes), blocks, incorporated)

    out = acs_county.set_index("county")[["pop_acs2024"]].copy()
    out["pop2020"] = blocks.groupby("county")["pop2020"].sum().reindex(out.index, fill_value=0)

    def scale(pop2020_by_county: pd.Series) -> pd.Series:
        share = (pop2020_by_county.reindex(out.index, fill_value=0) / out["pop2020"]).fillna(0)
        return (share * out["pop_acs2024"]).round().astype("int64")

    out["cov_pop"] = scale(covered.drop_duplicates("block_id").groupby("county")["pop2020"].sum())
    for model, df in covered.groupby("model"):
        out[f"cov_pop_{model}"] = scale(df.drop_duplicates("block_id").groupby("county")["pop2020"].sum())
    # Old method: each agreement's population added up, overlaps included.
    out["juris_pop_sum"] = scale(covered.drop_duplicates(["block_id", "uid"]).groupby("county")["pop2020"].sum())
    out["overlap_pop"] = out["juris_pop_sum"] - out["cov_pop"]
    return out.reset_index()

"""Build the block table that coverage runs on. No network: reads raw pulls only.

    python -m pipeline.build_blocks \
        --grf raw/blocks/grf/2025/<date> --pl raw/blocks/pl2020/2020/<date> \
        --out build/geo [--states 40 48]

Inputs (from the release attached by the pull workflow):
  GRF-C cur25  one row per current block: 2020 tabulation block + split suffix,
               current county / cousub / place / school district / CD codes, AREALAND.
  PL 2020      P1_001N per 2020 tabulation block.

Outputs:
  build/geo/blocks/<state>.parquet   block_id, tab_block, tab_county, county, cousub,
                                     place, sd_unified, sd_elem, sd_sec, cd, arealand, pop2020
  geo/derived/place_county.csv       place x county with 2020 population and land area
  geo/derived/zcta_county.csv        ZIP code tabulation area x county with 2020 population
                                     (both small and committed, so the linker can use them
                                     without the block files)
  build/geo/blocks_report.txt        totals and checks per state

Split blocks: a 2020 block split since 2020 carries one GRF row per part
(TABBLKSUFX1/2). Its 2020 population is divided among the parts by land area,
or equally if no part has land. Population is preserved exactly per 2020 block
(largest-remainder rounding).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GRF_COLS = ["TABBLKST", "TABBLKCOU", "TABTRACTCE", "TABBLK", "TABBLKSUFX1", "TABBLKSUFX2",
            "CURSTATE", "CURCOUNTY", "COUSUBFP", "PLACEFP", "SDELMLEA", "SDSECLEA", "SDUNILEA",
            "CDCURFP", "ZCTA5CE", "AREALAND"]
NONE5 = "99999"


def read_grf(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, sep="|", dtype=str, usecols=GRF_COLS, keep_default_na=False,
                     encoding="utf-8-sig")
    st = df["CURSTATE"]
    county = st + df["CURCOUNTY"]

    def code(prefix: pd.Series, col: str) -> pd.Series:
        v = df[col]
        return (prefix + v).where(~v.isin([NONE5, ""]), None)

    out = pd.DataFrame({
        "tab_block": df["TABBLKST"] + df["TABBLKCOU"] + df["TABTRACTCE"] + df["TABBLK"],
        "tab_county": df["TABBLKST"] + df["TABBLKCOU"],
        "county": county,
        "cousub": code(county, "COUSUBFP"),
        "place": code(st, "PLACEFP"),
        "sd_unified": code(st, "SDUNILEA"),
        "sd_elem": code(st, "SDELMLEA"),
        "sd_sec": code(st, "SDSECLEA"),
        "cd": (st + df["CDCURFP"]).where(~df["CDCURFP"].isin(["", "ZZ", "99"]), None),
        "zcta": df["ZCTA5CE"].where(~df["ZCTA5CE"].isin(["", NONE5]), None),
        "arealand": pd.to_numeric(df["AREALAND"], errors="coerce").fillna(0).astype("int64"),
    })
    out["block_id"] = out["tab_block"] + df["TABBLKSUFX1"] + df["TABBLKSUFX2"]
    return out


def read_pl(folder: Path, state: str) -> pd.Series:
    """2020 population by tabulation block for one state."""
    parts = []
    for f in sorted(folder.glob(f"pl2020_block_{state}???.json")):
        rows = json.loads(f.read_text())
        h = rows[0]
        d = pd.DataFrame(rows[1:], columns=h)
        parts.append(pd.Series(pd.to_numeric(d["P1_001N"]).astype("int64").values,
                               index=d["state"] + d["county"] + d["tract"] + d["block"]))
    return pd.concat(parts) if parts else pd.Series(dtype="int64")


def allocate(blocks: pd.DataFrame, pop: pd.Series) -> pd.Series:
    """Split each 2020 block's population across its current parts by land area,
    keeping the block total exact (largest remainder)."""
    total = blocks["tab_block"].map(pop).fillna(0).astype("int64")
    n = blocks.groupby("tab_block")["block_id"].transform("size")
    land = blocks.groupby("tab_block")["arealand"].transform("sum")
    share = np.where(land > 0, blocks["arealand"] / land.where(land > 0, 1), 1.0 / n)
    raw = total * share
    base = np.floor(raw).astype("int64")
    rem = (total - base.groupby(blocks["tab_block"]).transform("sum")).astype("int64")
    # hand leftover people to the parts with the largest fractional remainders
    frac_rank = (raw - base).groupby(blocks["tab_block"]).rank(method="first", ascending=False)
    return (base + (frac_rank <= rem).astype("int64")).astype("int64")


def build_state(grf_path: Path, pl_folder: Path) -> tuple[pd.DataFrame, dict]:
    state = grf_path.stem[-2:]
    blocks = read_grf(grf_path)
    pop = read_pl(pl_folder, state)
    blocks["pop2020"] = allocate(blocks, pop)
    missing = set(pop.index) - set(blocks["tab_block"])
    report = {
        "state": state,
        "blocks": len(blocks),
        "split_parts": int((blocks["block_id"].str.len() > 15).sum()),
        "pop2020_pl": int(pop.sum()),
        "pop2020_blocks": int(blocks["pop2020"].sum()),
        "pl_blocks_missing_from_grf": len(missing),
        "pop_missing_from_grf": int(pop[list(missing)].sum()) if missing else 0,
        "duplicate_block_ids": int(blocks["block_id"].duplicated().sum()),
    }
    return blocks, report


def place_county(blocks: pd.DataFrame) -> pd.DataFrame:
    p = blocks.dropna(subset=["place"])
    return (p.groupby(["place", "county"], as_index=False)
             .agg(pop2020=("pop2020", "sum"), arealand=("arealand", "sum"), blocks=("block_id", "size")))


def zcta_county(blocks: pd.DataFrame) -> pd.DataFrame:
    z = blocks.dropna(subset=["zcta"])
    return z.groupby(["zcta", "county"], as_index=False).agg(pop2020=("pop2020", "sum"))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--grf", required=True)
    p.add_argument("--pl", required=True)
    p.add_argument("--out", default=str(ROOT / "build/geo"))
    p.add_argument("--crosswalk", default=str(ROOT / "geo/derived/place_county.csv"))
    p.add_argument("--zcta-crosswalk", default=str(ROOT / "geo/derived/zcta_county.csv"))
    p.add_argument("--states", nargs="+")
    a = p.parse_args(argv)

    out = Path(a.out) / "blocks"
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(Path(a.grf).glob("public_grfc_cur*_??.txt"))
    if a.states:
        files = [f for f in files if f.stem[-2:] in a.states]
    reports, xwalk, zx = [], [], []
    for f in files:
        blocks, rep = build_state(f, Path(a.pl))
        blocks.to_parquet(out / f"{rep['state']}.parquet", index=False)
        xwalk.append(place_county(blocks))
        zx.append(zcta_county(blocks))
        reports.append(rep)
        flag = "" if rep["pop2020_pl"] == rep["pop2020_blocks"] and not rep["duplicate_block_ids"] else "  <-- CHECK"
        print(f"{rep['state']}: {rep['blocks']:>8,} blocks ({rep['split_parts']:,} split parts), "
              f"pop {rep['pop2020_blocks']:>11,} of {rep['pop2020_pl']:,}{flag}")
    rep = pd.DataFrame(reports)
    rep.to_csv(Path(a.out) / "blocks_report.csv", index=False)
    Path(a.crosswalk).parent.mkdir(parents=True, exist_ok=True)
    pd.concat(xwalk, ignore_index=True).sort_values(["place", "county"]).to_csv(a.crosswalk, index=False)
    pd.concat(zx, ignore_index=True).sort_values(["zcta", "county"]).to_csv(a.zcta_crosswalk, index=False)
    print(f"\n{rep['blocks'].sum():,} blocks; 2020 pop {rep['pop2020_blocks'].sum():,} "
          f"(PL {rep['pop2020_pl'].sum():,}); crosswalk -> {a.crosswalk}")
    bad = rep[(rep["pop2020_pl"] != rep["pop2020_blocks"]) | (rep["duplicate_block_ids"] > 0)]
    return 1 if len(bad) else 0


if __name__ == "__main__":
    sys.exit(main())

"""Read Gazetteer files and match agency names to Census entities.

Matching is by name within the state only. The COUNTY text column is never
used to decide a match (methodology: its formats are mixed and ~300 values are
#N/A). Anything that isn't a single unambiguous match goes to the worklist with
its candidate GEOIDs: the linker never guesses.
"""
from __future__ import annotations

import csv
import io
import re

import pandas as pd

from .keys import normalize_name

# Words that name the office, not the place.
_AGENCY_NOISE = re.compile(
    r"\b(sheriffs?|office|offices|department|dept|police|pd|so|jail|detention|center|"
    r"corrections?|correctional|facility|criminal|district|attorneys?|county|parish|borough|"
    r"public safety|dps|the|of)\b"
)
# Legal/statistical suffixes on Gazetteer county names.
_COUNTY_SUFFIX = re.compile(
    r"\b(county|parish|borough|city and borough|census area|municipality|"
    r"municipio|planning region)\b"
)
_SPACE = re.compile(r"\s+")


def read_gazetteer(path_or_text) -> pd.DataFrame:
    """Read a Gazetteer file. 2024 files are tab-delimited and 2026 files are
    pipe-delimited, so the delimiter is sniffed. GEOID stays a string."""
    if isinstance(path_or_text, str) and "\n" in path_or_text:
        text = path_or_text
    elif str(path_or_text).endswith(".zip"):  # raw pulls are kept zipped
        import zipfile
        with zipfile.ZipFile(path_or_text) as z:
            member = next(n for n in z.namelist() if n.endswith(".txt"))
            text = z.read(member).decode("utf-8-sig")
    else:
        with open(path_or_text, encoding="utf-8-sig") as f:
            text = f.read()
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters="\t|")
    df = pd.read_csv(io.StringIO(text), sep=dialect.delimiter, dtype=str)
    df.columns = [c.strip() for c in df.columns]  # older files pad the last header
    df = df.apply(lambda s: s.str.strip() if s.dtype == object else s)
    if "GEOID" not in df.columns:
        raise ValueError("not a Gazetteer file: no GEOID column")
    return df


def county_core(name: str) -> str:
    return _SPACE.sub(" ", _COUNTY_SUFFIX.sub(" ", normalize_name(name))).strip()


def agency_core(name: str) -> str:
    s = normalize_name(name).replace("saint ", "st ")
    return _SPACE.sub(" ", _AGENCY_NOISE.sub(" ", s)).strip()


def match_county(state_usps: str, agency: str, counties: pd.DataFrame) -> list[str]:
    """Return candidate county GEOIDs in the state whose core name matches."""
    pool = counties[counties["USPS"] == state_usps]
    core = agency_core(agency)
    if not core:
        return []
    cores = pool["NAME"].map(lambda n: county_core(n).replace("saint ", "st "))
    exact = pool.loc[cores == core, "GEOID"].tolist()
    if exact:
        return exact
    # "Tift County Sheriff's Office" -> "tift"; allow the county core to appear as
    # whole words inside the agency core ("hall county jail annex").
    hits = [g for g, c in zip(pool["GEOID"], cores) if c and re.search(rf"\b{re.escape(c)}\b", core)]
    return hits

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
    r"public safety|dps|rehabilitation|and|the|of)\b"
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


def _squash(s: str) -> str:
    return s.replace(" ", "")


def match_county(state_usps: str, agency: str, counties: pd.DataFrame) -> list[str]:
    """Return candidate county GEOIDs in the state for an agency name.

    1. Exact core match, ignoring spaces ("LeFlore" = Census "Le Flore").
    2. Independent-city county equivalents ("Hopewell County Sheriff" -> "Hopewell city",
       VA), only when no county of that name exists, so "Fairfax County" never
       matches "Fairfax city".
    3. Loose: the county's name appears in the agency name followed by "County",
       "Parish" or "Borough" (or as "County of X"). This catches "Pasco County Board
       of County Commissioners/ Pasco County Corrections", and refuses "Greene
       Township Constable" -> Greene County.
    """
    pool = counties[counties["USPS"] == state_usps]
    core = agency_core(agency)
    if not core:
        return []
    cores = pool["NAME"].map(lambda n: county_core(n).replace("saint ", "st "))
    squashed = cores.map(_squash)
    exact = pool.loc[squashed == _squash(core), "GEOID"].tolist()
    if exact:
        return exact
    city = pool.loc[squashed == _squash(core + " city"), "GEOID"].tolist()
    if city:
        return city
    full = normalize_name(agency).replace("saint ", "st ")
    hits = []
    for g, c in zip(pool["GEOID"], cores):
        if c and re.search(rf"\b{re.escape(c)} (county|parish|borough)\b|\bcounty of {re.escape(c)}\b", full):
            hits.append(g)
    return hits


# --- municipal: places and county subdivisions --------------------------------
# Incorporated places are FUNCSTAT A/B; CDPs (S) are statistical and never match.
# Functioning county subdivisions (A/B/C) cover New England towns, townships in
# MCD states and PA boroughs (which are also places).

_MUNI_NOISE = re.compile(
    r"\b(police (department|departement|services department|cooperative)|department of public safety|"
    r"public safety|police|marshals? office|marshals?|constables? office|constables?|"
    r"pennsylvania state|pa state|state|office|department|dept|pd|dps)\b"
)
_MUNI_PREFIX = re.compile(r"^(city|town|village|borough|township|twp) of ")
_TYPE_WORDS = {"city", "town", "village", "borough", "township", "twp"}
_PLACE_SUFFIX = re.compile(
    r" (city and borough|consolidated government \(balance\)|metropolitan government \(balance\)|"
    r"unified government \(balance\)|urban county|city|town|village|borough|municipality|corporation|"
    r"township|charter township|plantation|gore|grant|location|purchase|ccd|unorganized territory)$",
    re.I,
)
_ABBREV = [(r"\bsaint\b", "st"), (r"\bmount\b", "mt"), (r"\bfort\b", "ft"),
           (r"\bn\b", "and"),                       # Cut "N" Shoot = Cut and Shoot
           (r"borough\b", "boro"), (r"burgh\b", "burg")]  # Middlesboro, Pittsburg(h)
_ACTIVE_PLACE = {"A", "B"}
_NONFUNCTIONING_PLACE = {"N"}  # e.g. Houma, LA: legal city, government merged with the parish
_ACTIVE_COUSUB = {"A", "B", "C"}


def _canon(s: str) -> str:
    s = normalize_name(s)
    for pat, rep in _ABBREV:
        s = re.sub(pat, rep, s)
    return s.replace(" ", "")


def entity_core(gaz_name: str) -> tuple[str, str]:
    """('Universal City city') -> ('universalcity', 'city')."""
    m = _PLACE_SUFFIX.search(gaz_name)
    if not m:
        return _canon(gaz_name), ""
    kind = m.group(1).lower().split()[-1]
    return _canon(gaz_name[: m.start()]), "township" if kind == "township" else kind


def municipal_core(agency: str) -> tuple[list[str], str]:
    """Agency name -> (candidate cores, type hint). 'Kulpmont Borough Police Department'
    -> (['kulpmontborough', 'kulpmont'], 'borough'). The type word is kept in the
    first candidate because it is sometimes part of the name ('Wolfe City')."""
    s = normalize_name(str(agency).split(" - ")[0])
    s = _MUNI_PREFIX.sub("", _MUNI_NOISE.sub(" ", s))
    s = re.sub(r"\b(precinct|ward|district) ?\d+\b|\b\w+ ward\b", " ", s)
    words = s.split()
    if not words:
        return [], ""
    hint = words[-1] if words[-1] in _TYPE_WORDS else ""
    hint = "township" if hint == "twp" else hint
    cands = [_canon(" ".join(words))]
    if hint and len(words) > 1:
        cands.append(_canon(" ".join(words[:-1])))
    return cands, hint


class MunicipalIndex:
    """State-scoped lookup of places and county subdivisions by canonical name."""

    def __init__(self, places: pd.DataFrame, cousubs: pd.DataFrame):
        self.idx: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
        for level, df, active in (("place", places, _ACTIVE_PLACE), ("cousub", cousubs, _ACTIVE_COUSUB),
                                  ("place_n", places, _NONFUNCTIONING_PLACE)):
            live = df[df["FUNCSTAT"].isin(active)]
            for st, g, name in zip(live["USPS"], live["GEOID"], live["NAME"]):
                core, kind = entity_core(name)
                self.idx.setdefault((level, st, core), []).append((g, kind))

    def _find(self, level, st, cands, hint):
        for c in cands:
            hits = self.idx.get((level, st, c), [])
            if hint and len(hits) > 1:
                typed = [h for h in hits if h[1] == hint]
                hits = typed or hits
            if hits:
                return hits
        return []

    def match(self, st: str, agency: str) -> tuple[str, list[str]]:
        """Return (level, candidate GEOIDs). One GEOID = a match."""
        cands, hint = municipal_core(agency)
        if not cands:
            return "", []
        order = ("cousub", "place") if hint == "township" else ("place", "cousub")
        for level in order + ("place_n",):
            hits = self._find(level, st, cands, hint)
            if hits:
                return level.replace("_n", ""), sorted({g for g, _ in hits})
        # "Sardis Police Department" -> Census "Sardis City town"
        hits = self._find("place", st, [cands[0] + "city"], "")
        if hits:
            return "place", sorted({g for g, _ in hits})
        return "", []


def dash_suffix(agency: str) -> str:
    """'Mahoning TWP Police Department - Montour' -> 'Montour' (a county hint)."""
    parts = str(agency).split(" - ", 1)
    return parts[1].strip() if len(parts) == 2 else ""


def location_zip(location: str) -> str:
    m = re.search(r"\b(\d{5})(?:-\d{4})?\s*$", str(location or ""))
    return m.group(1) if m else ""



# --- school districts (overlay only) -------------------------------------------
_SD_NOISE = re.compile(
    r"\b(police department|police|department|pd|unified school district|independent school district|"
    r"consolidated|public schools|school district|schools|school|unified|isd|usd|district|\d+)\b")


def sd_core(name: str) -> str:
    return _canon(_SD_NOISE.sub(" ", normalize_name(name)))


def match_school_district(state_usps: str, agency: str, districts: dict[str, pd.DataFrame]) -> tuple[str, list[str]]:
    """districts: {'sd_unified': df, 'sd_elem': df, 'sd_sec': df} (Gazetteer). Unified first."""
    core = sd_core(agency)
    if not core:
        return "", []
    for level in ("sd_unified", "sd_elem", "sd_sec"):
        df = districts.get(level)
        if df is None:
            continue
        pool = df[df["USPS"] == state_usps]
        hits = pool.loc[pool["NAME"].map(sd_core) == core, "GEOID"].tolist()
        if hits:
            return level, hits
    return "", []

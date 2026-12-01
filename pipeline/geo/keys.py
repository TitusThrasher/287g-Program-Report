"""Identity for agreements and agencies.

The Sheet's UID (UUIDv4) is the agreement key. The weekly CSV exports in
data/ don't carry it yet, so until they do, a provisional key is derived from
state + normalized agency name + program model + signed date. The signed date
is in the provisional key only because names alone collide: two different
Louisiana agencies are both listed as "Ward 5 Marshal's Office" (Calcasieu and
Allen parishes). The cost is that a re-signed agreement gets a new provisional
key and must be re-linked; the Sheet UID has no such problem, which is why it
replaces this as soon as the export carries it. Provisional keys are prefixed
"prov:" so a gate can report how many remain.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

import pandas as pd

_PUNCT = re.compile(r"[^a-z0-9 ]+")
_SPACE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """Lowercase, fold accents and curly quotes, '&' -> 'and', drop punctuation."""
    if not isinstance(name, str):
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ").replace("'", "").replace("’", "")
    s = _PUNCT.sub(" ", s)
    return _SPACE.sub(" ", s).strip()


def agency_key(state: str, agency: str) -> str:
    """Agency-level key: all of an agency's agreements share it."""
    return f"{str(state).strip().upper()}|{normalize_name(agency)}"


def provisional_uid(state: str, agency: str, support_type: str, signed: str) -> str:
    raw = f"{agency_key(state, agency)}|{normalize_name(support_type)}|{str(signed).strip()}"
    return "prov:" + hashlib.sha1(raw.encode()).hexdigest()[:12]


def with_keys(agreements: pd.DataFrame) -> pd.DataFrame:
    """Add `uid` (Sheet UID or provisional), `uid_kind` and `agency_key`."""
    df = agreements.copy()
    prov = [
        provisional_uid(s, a, t, d)
        for s, a, t, d in zip(df["STATE"], df["LAW ENFORCEMENT AGENCY"], df["SUPPORT TYPE"], df["SIGNED"])
    ]
    if "UID" in df.columns:
        has = df["UID"].fillna("").str.strip().ne("")
        df["uid"] = df["UID"].where(has, pd.Series(prov, index=df.index))
        df["uid_kind"] = has.map({True: "sheet", False: "provisional"})
    else:
        df["uid"] = prov
        df["uid_kind"] = "provisional"
    df["agency_key"] = [agency_key(s, a) for s, a in zip(df["STATE"], df["LAW ENFORCEMENT AGENCY"])]
    return df

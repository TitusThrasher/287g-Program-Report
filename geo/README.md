# Geography layer

This folder holds the files that tie each 287(g) agreement to the places it covers. They replace the single `COUNTY` text column as the source for maps, rollups and covered population. The full plan is in the migration plan doc; this README covers what's in the folder and the rules for editing it.

## Files

| File | What it is | How it changes |
| --- | --- | --- |
| `agency_geo.csv` | One row per link between an agreement and a geography | Append-only. The latest `added` row per `uid` + `geoid` + `role` wins. |
| `jurisdiction_class.csv` | Agency-level class where ICE's `TYPE` is wrong or not enough (campuses, airports, judicial districts, single-county DAs listed as State) | Append-only. The latest row per agency wins. |
| `custom/` | Polygons for non-Census jurisdictions (campuses, airports), one GeoJSON per feature with a provenance note | Add or replace with a new dated file. |

## `agency_geo.csv`

| Column | Values |
| --- | --- |
| `uid` | The Sheet `UID`. Until the weekly export carries it, a provisional `prov:` key (see below). |
| `geoid` | Census GEOID as a string (state 2, county 5, place 7, cousub 10, school district 7 digits), or `campus:<IPEDS UNITID>` / `airport:<FAA ID>` |
| `geo_level` | state, county, place, cousub, sd_unified, sd_elem, sd_sec, campus, airport |
| `role` | `primary` = the jurisdiction the agency is named for; `serves` = more areas it covers (regional jail, judicial district); `contained_in` = parent county for placement and rollups only |
| `geo_precision` | exact, partial, sub_county_unplaced, state_only |
| `method` | auto_name, auto_zip, auto_point, seed, override |
| `evidence` | Required for `override`: a URL or MOA filename |
| `vintage` | Geography vintage of the GEOID (2024) |
| `added` | ISO date the row was written |

To correct a link, append a new row with `method` = override and evidence. Don't edit or delete old rows.

## Jurisdiction classes and covered population

`jurisdiction_class` drives everything downstream. ICE's `TYPE` is kept as reported but isn't used for routing.

| Class | Counted in `cov_pop` | Notes |
| --- | --- | --- |
| county, municipal, township, judicial_district, regional | Yes | Sheriffs cover the whole county. JEM covers the county jail catchment. Prosecutor offices count (decided Dec 1, 2026). |
| school_district, campus, airport | No (overlay) | Drawn as their own outline, with their own panel |
| statewide, state_corrections, territory | No (badge) | Shown as a count on the state or territory. State DOC JEM is about state custody, not the county-jail rule. |
| sub_county | No (upper bound only) | Constables, precincts, ward marshals: linked `contained_in` their county with `sub_county_unplaced` (methodology s8.6). Town marshals stay municipal. |

## Keys

The Sheet `UID` is the agreement key. The weekly CSVs don't include it yet, so `pipeline/geo/keys.py` builds a provisional key from state, agency name, model and signed date. The signed date is there because names collide: two different Louisiana agencies are both listed as "Ward 5 Marshal's Office". **Add the `UID` column to the weekly export** so links stop depending on provisional keys. The `provisional_keys` gate counts how many remain.

## Pulling Census inputs

Pull scripts only download. They write to `raw/<source>/<vintage>/<fetch-date>/` with a `manifest.json` (URL, sha256, size, Last-Modified), never overwrite a file, and exit non-zero if anything failed. Every URL is in `pipeline/pull/sources.json`, along with the Census page it was read from.

| Script | What | Size, where it's kept |
| --- | --- | --- |
| `python -m pipeline.pull_gazetteer` | 2024 (joins) and 2026 (drift check) Gazetteer national files | Small, committed |
| `python -m pipeline.pull_acs` | ACS 2020–2024 5-year B01003 with MOE: state, county, place, cousub, school districts | Small, committed |
| `python -m pipeline.pull_cb` | 2024 cartographic boundary shapefiles, 1:500k | Large: release asset, manifest committed |
| `python -m pipeline.pull_blocks --part grf` | GRF-C 2025: 2020 blocks with split suffixes and current place, cousub, school district and CD codes | Large: release asset, manifest committed |
| `python -m pipeline.pull_blocks --part pl2020` | 2020 block population, one API call per county (needs `CENSUS_API_KEY`) | Large: release asset, manifest committed |

In GitHub, run the **pull geography (manual)** workflow. It needs a `CENSUS_API_KEY` repository secret for the ACS and block-population parts (free from api.census.gov/data/key_signup.html).

## Running

```bash
pip install -r requirements.txt
python -m pytest tests/ -q
python -m pipeline.link_geo \
  --agreements data/active-agreements/Nov-18-2026-Active.csv \
  --counties raw/gazetteer/2024/<fetch-date>/2024_Gaz_counties_national.txt \
  --out build/geo            # add --write to append proposed links
```

Without `--counties` the linker still classifies every agreement and links state-level and seeded custom-ID agencies. It writes `classified.csv`, `proposed_links.csv`, `worklist.csv` and `gates.txt` to `build/geo/`.

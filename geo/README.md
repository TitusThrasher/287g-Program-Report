# Geography layer

This folder holds the files that _will_ tie each 287(g) agreement to the places it covers in v3.0, replacing the 'Location' and `COUNTY` text columns as the source for maps, rollups and covered population. This README covers what's in the folder and the rules for editing it.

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
| `geo_level` | state, county, place, cousub, county_uninc, sd_unified, sd_elem, sd_sec, campus, airport. `county_uninc` = a county's blocks outside every incorporated place (Las Vegas Metro's unincorporated Clark County); the GEOID is the county's. |
| `role` | `primary` = the jurisdiction the agency is named for; `serves` = each area a multi-member agency covers (judicial district, regional jail, regional police department); `contained_in` = parent county for placement and rollups only |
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
| regional | Yes, once member towns or counties are listed | Regional departments, police cooperatives, Las Vegas Metro, regional jails. `serves` links to each member, from `member_counties` or `member_places` in `jurisdiction_class.csv`. |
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

## Building the block table

```bash
python -m pipeline.build_blocks --grf raw/blocks/grf/2025/<date> --pl raw/blocks/pl2020/2020/<date> --out build/geo
```

This writes one Parquet file per state to `build/geo/blocks/` (8.28 million blocks, not committed). Two small lookup tables go to `geo/derived/` (committed): `place_county.csv` and `zcta_county.csv`. Each state's 2020 total must equal the PL 94-171 total exactly, or the build exits non-zero. A split block's 2020 population is divided among its parts by land area.

## How the linker decides

1. **Counties:** name within the state; spaces ignored; Virginia independent cities when no county of that name exists; loose matches need "County", "Parish" or "Borough" after the name.
2. **Cities, towns, townships:** incorporated places first (CDPs never match), then functioning county subdivisions. A trailing "Township" flips that order. Spelling variants are matched (-boro/-borough, -burg/-burgh, Saint/St.).
3. **Several same-named places or townships:** the agreement's ZIP picks the one in the right county (`auto_zip`), else its `COUNTY` text or a " - County" suffix (`auto_county_hint`). Neither ever makes a match on its own. When the ZIP and the county text disagree, the ZIP is used and the row goes to `review.csv`.
4. **Seeded members:** `member_counties` lists counties; `member_places` lists towns and townships, each written `Name` or `Name (County)` when the name repeats in the state (`Morris Township (Greene)`). `unincorporated (Clark)` links the county outside its incorporated places. Each member becomes a `serves` link (method `seed`) plus `contained_in` for its county. A member that doesn't match exactly once goes to the worklist; it is never guessed. The `note` column records how sure the source is (high / medium / low).
5. **Everything else goes to `worklist.csv`** with the candidate GEOIDs. Resolve it with override rows that carry evidence.

## Syncing with the Google Sheet

The repo is the source of truth. The Sheet gets a read-only copy and one place to make decisions.

1. **Repo → Sheet:** `link_geo --sync-out geo/sync` writes `agency_geo_current.json` (one entry per UID), `links_current.csv`, `worklist.csv` and `review.csv`. `apps-script/GeoSync.gs` fetches these from GitHub every morning. It fills `PRIMARY_GEOID`, `GEO_PRECISION` and `GEO_STATUS` on the main tab, and rewrites the `_geo` and `_geo_worklist` tabs.
2. **Sheet → repo:** in `_geo_worklist`, fill in `chosen_geoid` and `evidence` (plus `geo_level` if a 7-digit GEOID could be a place or a school district, and `role` = serves for member counties). Publish that tab as CSV and save the URL as the repo variable `SHEET_PICKS_CSV_URL`. The **link geography** workflow pulls it daily, turns each pick into an override row (picks without evidence are refused) and re-syncs. Your picks stay in the tab until the item is resolved.
3. **Automatic:** the **link geography** workflow also runs whenever `data/combined/`, the class seed or the pipeline code changes. It appends new links to `agency_geo.csv` and rebuilds `geo/sync/`. If a hard check fails, nothing is committed.

To withdraw a link, append a row for the same `uid`, `geoid` and `role` with `geo_precision` = retired.

`GEO_STATUS` values: linked, overlay (school district, campus, airport), placed_in_county (constables), statewide_badge, worklist, not_in_repo.

## Running

```bash
pip install -r requirements.txt
python -m pytest tests/ -q
python -m pipeline.link_geo \
  --agreements data/combined/Full-Reconstructed-Agreement-List-01012025toPresent.csv \
  --counties raw/gazetteer/2024/<fetch-date>/2024_Gaz_counties_national.zip \
  --places   raw/gazetteer/2024/<fetch-date>/2024_Gaz_place_national.zip \
  --cousubs  raw/gazetteer/2024/<fetch-date>/2024_Gaz_cousubs_national.zip \
  --out build/geo            # add --write to append proposed links
```

Without `--counties` the linker still classifies every agreement and links state-level and seeded custom-ID agencies. It writes `classified.csv`, `proposed_links.csv`, `worklist.csv`, `review.csv` and `gates.txt` to `build/geo/`. Add `--places` and `--cousubs` (2024 Gazetteer place and county subdivision files) to match city and township agencies.

# Custom geographies

Polygons for jurisdictions that have no Census geography. Each feature has its own GeoJSON file named after its ID, for example `campus-134130.geojson` or `airport-SRQ.geojson`. Each file carries these properties:

- `id`: the `geoid` used in `agency_geo.csv` (`campus:<IPEDS UNITID>`, `airport:<FAA ID>`)
- `method`: how the shape was built
- `sources`: URLs or files used
- `built`: ISO date

**Campuses (Florida).** The shape is the statutory jurisdiction under Fla. Stat. 1012.97 (universities) and 1012.88 (Florida College System): parcels controlled by the institution or its direct-support organizations, from the statewide FDOR parcel layer, merged and buffered by 1,000 ft. Mutual-aid areas are added only when the agreement text is in hand. Check each shape against the archived HIFLD campus polygons and the school's Clery map.

**Airports.** Parcels owned by the airport authority, with no buffer.

There are none here yet.

# CLAUDE.md

## Stack
- Python 3 + requests + pandas (`build.py`)
- Static `index.html`: Leaflet 1.9.4 + leaflet.markercluster 1.5.3 (unpkg CDN), OSM tiles
- Data: IRS EO BMF `eo_fl.csv` (latin-1), US Census batch geocoder (`Public_AR_Current`)

## Commands
- `pip install requests pandas`
- `python build.py` — download, filter, geocode (cached), write `nonprofits.json` + `nonprofits.js`
- `python build.py --csv path/to/eo_fl.csv` — use a local IRS file
- `open index.html`

## Conventions
- No API keys, no paid services, no scraping or contacting organizations.
- Never invent data; on failure, `fail()` and exit non-zero.
- Caches live in `data_raw/` (gitignored). Geocode cache keyed by EIN, stores non-matches too.
- City filter = `CITIES` dict, matched after `normalize_city()` (upper, no `.`/`'`).
- NTEE label = first letter of `NTEE_CD` via `NTEE` dict; blank/unknown → "Other".
- Revenue bands: Under $250k / $250k–$1M / $1M–$2M (strings shared by build.py and index.html).

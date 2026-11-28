# Tampa Bay Nonprofit Map

Map of small nonprofits (revenue $50k–$2M) in Hillsborough, Pinellas and Pasco counties, from the IRS Exempt Organizations list, geocoded with the free US Census batch geocoder.

```bash
pip install requests pandas
python build.py
open index.html        # Linux: xdg-open index.html · Windows: start index.html
```

- First run downloads ~20 MB from irs.gov and geocodes via census.gov (several minutes). Both are cached in `data_raw/`; delete `data_raw/eo_fl.csv` to refresh IRS data, `data_raw/geocode_cache.csv` to re-geocode.
- Outputs: `nonprofits.json` (clean records), `nonprofits.js` (same data, loaded by `index.html` so it works from `file://`).
- PO Box / blank addresses and Census non-matches are skipped and counted in the summary.

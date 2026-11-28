#!/usr/bin/env python3
"""Tampa Bay Nonprofit Map - data build.

Downloads the IRS EO BMF for Florida, filters to small nonprofits in
Hillsborough/Pinellas/Pasco, geocodes with the free US Census batch geocoder
(cached), and writes nonprofits.json + nonprofits.js for index.html.
"""
import argparse
import csv
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
IRS_URL = "https://www.irs.gov/pub/irs-soi/eo_fl.csv"
CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
RAW_CSV = HERE / "data_raw" / "eo_fl.csv"
CACHE = HERE / "data_raw" / "geocode_cache.csv"
OUT_JSON = HERE / "nonprofits.json"
OUT_JS = HERE / "nonprofits.js"
OUT_CSV = HERE / "tampa_bay_nonprofits_all.csv"
OUT_XLSX = HERE / "tampa_bay_nonprofits_all.xlsx"
EXPORT_COLS = ["ein", "name", "street", "city", "county", "zip", "type", "ntee_cd",
               "revenue", "address_note", "lat", "lon"]

PMB = re.compile(r"PMB\s*#?\s*\d|\bPMB\b", re.I)
PO_BOX_ZIPS = {"33730", "33731", "33732", "33733", "33734", "33736", "33738",
               "33740", "33741", "33743", "33747", "33784"}
NOTE_PMB = "Mail drop (private mailbox)"
NOTE_PO_ZIP = "Mail drop (post-office-box ZIP)"
NOTE_SHARED = "Shared office address"
CITY_DISPLAY = {"ST PETERSBURG": "St. Petersburg", "SAINT PETERSBURG": "St. Petersburg"}

REV_MIN, REV_MAX = 50_000, 2_000_000
BATCH_ROWS = 2_500          # Census limit is 10,000; smaller batches time out less
BATCH_MAX_BYTES = 5 * 1024 * 1024

# City names as they appear after normalize_city() (upper, no dots/apostrophes).
CITIES = {
    "Hillsborough": [
        "TAMPA", "BRANDON", "RIVERVIEW", "PLANT CITY", "VALRICO", "SEFFNER",
        "TEMPLE TERRACE", "LUTZ", "ODESSA", "APOLLO BEACH", "RUSKIN",
        "SUN CITY CENTER", "SUN CITY", "WIMAUMA", "GIBSONTON", "THONOTOSASSA",
        "DOVER", "LITHIA", "MANGO", "BALM",
    ],
    "Pinellas": [
        "ST PETERSBURG", "SAINT PETERSBURG", "ST PETE", "CLEARWATER",
        "CLEARWATER BEACH", "LARGO", "DUNEDIN", "PINELLAS PARK", "SEMINOLE",
        "TARPON SPRINGS", "PALM HARBOR", "OLDSMAR", "SAFETY HARBOR",
        "ST PETE BEACH", "SAINT PETE BEACH", "TREASURE ISLAND", "MADEIRA BEACH",
        "INDIAN ROCKS BEACH", "INDIAN SHORES", "REDINGTON BEACH",
        "NORTH REDINGTON BEACH", "REDINGTON SHORES", "BELLEAIR",
        "BELLEAIR BLUFFS", "BELLEAIR BEACH", "KENNETH CITY", "GULFPORT",
        "SOUTH PASADENA", "TIERRA VERDE", "OZONA", "CRYSTAL BEACH",
    ],
    "Pasco": [
        "NEW PORT RICHEY", "PORT RICHEY", "WESLEY CHAPEL", "ZEPHYRHILLS",
        "LAND O LAKES", "HUDSON", "HOLIDAY", "DADE CITY", "SAN ANTONIO",
        "SAINT LEO", "ST LEO", "TRINITY", "SHADY HILLS", "LACOOCHEE", "TRILBY",
        "CRYSTAL SPRINGS",
    ],
}
CITY_TO_COUNTY = {c: county for county, cs in CITIES.items() for c in cs}

# NTEE major groups (first letter of NTEE_CD) in plain words.
NTEE = {
    "A": "Arts and culture",
    "B": "Education",
    "C": "Environment",
    "D": "Animals",
    "E": "Health care",
    "F": "Mental health and crisis help",
    "G": "Diseases and medical conditions",
    "H": "Medical research",
    "I": "Crime prevention and legal help",
    "J": "Jobs and employment",
    "K": "Food and agriculture",
    "L": "Housing and shelter",
    "M": "Public safety and disaster relief",
    "N": "Recreation and sports",
    "O": "Youth development",
    "P": "Human services",
    "Q": "International affairs",
    "R": "Civil rights and advocacy",
    "S": "Community improvement",
    "T": "Philanthropy and grantmaking",
    "U": "Science and technology",
    "V": "Social science",
    "W": "Public and societal benefit",
    "X": "Religion",
    "Y": "Mutual and membership benefit",
    "Z": "Other",
}

PO_BOX = re.compile(r"\b(?:P\s*\.?\s*O\s*\.?\s*(?:BOX|BX|DRAWER)|POST\s+OFFICE\s+BOX|^BOX\s+\d+)\b", re.I)


def fail(msg):
    print(f"\nFAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def normalize_city(s):
    s = (s or "").upper().replace(".", "").replace("'", "").replace("’", "")
    return re.sub(r"\s+", " ", s).strip()


def ntee_label(code):
    code = (code or "").strip().upper()
    return NTEE.get(code[:1], "Other") if code else "Other"


def band(rev):
    if rev < 250_000:
        return "Under $250k"
    if rev < 1_000_000:
        return "$250k–$1M"
    return "$1M–$2M"


def download(path):
    if path.exists() and path.stat().st_size > 0:
        print(f"Using cached IRS file: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {IRS_URL} ...")
    try:
        with requests.get(IRS_URL, stream=True, timeout=120) as r:
            r.raise_for_status()
            tmp = path.with_suffix(".part")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
            tmp.rename(path)
    except requests.RequestException as e:
        fail(f"IRS download failed: {e}")
    print(f"Saved {path.stat().st_size / 1e6:.1f} MB")


def load_cache():
    cache = {}
    if CACHE.exists():
        with open(CACHE, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                cache[row["id"]] = row
    return cache


def save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    with open(CACHE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "status", "lat", "lon", "matched"])
        w.writeheader()
        for row in cache.values():
            w.writerow(row)


def parse_census(text):
    """Census batch response: id, input, Match|No_Match|Tie, type, matched addr, 'lon,lat', tiger id, side."""
    out = {}
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        rid = row[0].strip()
        status = row[2].strip() if len(row) > 2 else "No_Match"
        lat = lon = matched = ""
        if status == "Match" and len(row) > 5 and "," in row[5]:
            lon, lat = (v.strip() for v in row[5].split(",", 1))
            matched = row[4].strip()
        out[rid] = {"id": rid, "status": status, "lat": lat, "lon": lon, "matched": matched}
    return out


def geocode(df, cache):
    todo = df[~df["EIN"].isin(cache.keys())]
    if todo.empty:
        print(f"Geocoding: all {len(df)} addresses already cached ({CACHE.name})")
        return
    print(f"Geocoding {len(todo)} new addresses ({len(df) - len(todo)} cached) ...")
    for start in range(0, len(todo), BATCH_ROWS):
        chunk = todo.iloc[start:start + BATCH_ROWS]
        buf = io.StringIO()
        w = csv.writer(buf)
        for r in chunk.itertuples():
            w.writerow([r.EIN, r.STREET, r.CITY, "FL", r.ZIP5])
        payload = buf.getvalue().encode("utf-8")
        if len(payload) > BATCH_MAX_BYTES:
            fail(f"batch of {len(chunk)} rows is {len(payload)} bytes (> 5 MB)")
        print(f"  batch {start // BATCH_ROWS + 1}: {len(chunk)} rows ...", flush=True)
        try:
            r = requests.post(
                CENSUS_URL,
                data={"benchmark": "Public_AR_Current"},
                files={"addressFile": ("addresses.csv", payload, "text/csv")},
                timeout=900,
            )
            r.raise_for_status()
        except requests.RequestException as e:
            save_cache(cache)
            fail(f"Census geocoder request failed: {e} (completed batches are cached; re-run to resume)")
        res = parse_census(r.text)
        if not res:
            save_cache(cache)
            fail(f"Census geocoder returned no rows. First 300 chars: {r.text[:300]!r}")
        for ein in chunk["EIN"]:
            cache[ein] = res.get(ein, {"id": ein, "status": "No_Response", "lat": "", "lon": "", "matched": ""})
        save_cache(cache)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", type=Path, default=RAW_CSV, help="IRS EO CSV path (downloaded if missing)")
    args = ap.parse_args()

    print("City list (normalized: upper case, no periods/apostrophes):")
    for county, cs in CITIES.items():
        print(f"  {county} ({len(cs)}): {', '.join(sorted(cs))}")

    download(args.csv)
    try:
        df = pd.read_csv(args.csv, dtype=str, encoding="latin-1", keep_default_na=False)
    except Exception as e:
        fail(f"could not read {args.csv}: {e}")
    missing = {"EIN", "NAME", "STREET", "CITY", "STATE", "ZIP", "REVENUE_AMT", "NTEE_CD"} - set(df.columns)
    if missing:
        fail(f"IRS file missing columns: {sorted(missing)}")
    total = len(df)

    df["CITY_N"] = df["CITY"].map(normalize_city)
    df = df[df["CITY_N"].isin(CITY_TO_COUNTY)].copy()
    after_city = len(df)

    df["REV"] = pd.to_numeric(df["REVENUE_AMT"], errors="coerce")
    df = df[df["REV"].between(REV_MIN, REV_MAX)].copy()
    after_rev = len(df)

    df["STREET"] = df["STREET"].str.strip()
    df["ZIP5"] = df["ZIP"].str.strip().str[:5]
    is_po = df["STREET"].str.contains(PO_BOX, na=False)
    is_blank = df["STREET"] == ""
    skipped_po, skipped_blank = int(is_po.sum()), int((is_blank & ~is_po).sum())
    geo = df[~is_po & ~is_blank].copy()

    cache = load_cache()
    geocode(geo, cache)

    status = Counter()
    records = []
    for r in geo.itertuples():
        c = cache.get(r.EIN, {})
        st = c.get("status", "No_Response")
        if st != "Match" or not c.get("lat"):
            status[st] += 1
            continue
        rev = int(r.REV)
        records.append({
            "ein": r.EIN,
            "name": r.NAME.strip(),
            "street": r.STREET,
            "city": CITY_DISPLAY.get(r.CITY_N, r.CITY.strip().title()),
            "county": CITY_TO_COUNTY[r.CITY_N],
            "zip": r.ZIP5,
            "ntee_cd": r.NTEE_CD.strip(),
            "type": ntee_label(r.NTEE_CD),
            "revenue": rev,
            "band": band(rev),
            "lat": round(float(c["lat"]), 6),
            "lon": round(float(c["lon"]), 6),
        })
    records.sort(key=lambda x: x["name"])
    add_address_notes(records)

    OUT_JSON.write_text(json.dumps(records, indent=1), encoding="utf-8")
    OUT_JS.write_text("window.NONPROFITS = " + json.dumps(records) + ";\n", encoding="utf-8")
    write_exports(records)
    notes = Counter(n for x in records for n in x["address_note"].split("; ") if n)

    print("\n===== SUMMARY =====")
    print(f"Total rows read (FL):              {total}")
    print(f"After city filter (3 counties):    {after_city}")
    print(f"After revenue filter (50k-2M):     {after_rev}")
    print(f"Skipped - PO Box address:          {skipped_po}")
    print(f"Skipped - blank street:            {skipped_blank}")
    for k in sorted(status):
        print(f"Skipped - geocoder {k + ':':<16}{status[k]}")
    print(f"Rows mapped:                       {len(records)}")
    print(f"By county: {dict(Counter(x['county'] for x in records))}")
    print(f"Address notes (kept, not dropped): {dict(notes)}")
    print(f"Wrote {OUT_JSON.name}, {OUT_JS.name}")
    print(f"Wrote {OUT_CSV.name} and {OUT_XLSX.name} (no category filter): {len(records)} rows")


def add_address_notes(records):
    def key(x):
        return (re.sub(r"\s+", " ", x["street"].upper()).strip(), x["zip"])
    shared = Counter(key(x) for x in records)
    for x in records:
        notes = []
        if PMB.search(x["street"]):
            notes.append(NOTE_PMB)
        if x["zip"] in PO_BOX_ZIPS:
            notes.append(NOTE_PO_ZIP)
        if shared[key(x)] >= 2:
            notes.append(NOTE_SHARED)
        x["address_note"] = "; ".join(notes)


def write_exports(records):
    with open(OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=EXPORT_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)
    try:
        from openpyxl import Workbook
    except ImportError:
        fail("openpyxl not installed (pip install openpyxl) - needed for the .xlsx export")
    wb = Workbook()
    ws = wb.active
    ws.title = "Nonprofits"
    ws.append(EXPORT_COLS)
    for x in records:
        ws.append([x[c] for c in EXPORT_COLS])
    for cell in ws["A"][1:]:
        cell.number_format = "@"          # EIN stored as text, keeps leading zeros
        cell.value = str(cell.value)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for col, width in zip("ABCDEFGHIJKL", [12, 45, 35, 18, 13, 7, 30, 8, 11, 32, 11, 11]):
        ws.column_dimensions[col].width = width
    wb.save(OUT_XLSX)


if __name__ == "__main__":
    main()

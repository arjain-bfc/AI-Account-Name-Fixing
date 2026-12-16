"""Download the FMCSA Company Census File (USDOT, data.transportation.gov dataset az4n-8mr2): one row per USDOT number,
only the columns the pipeline uses, all in one file. Output: data/sources/fmcsa_carriers.csv (about 4.5M rows).

  names        legal_name, dba_name
  contact      phone, cell_phone, fax, email_address, company_officer_1/2 (matching keys)
  addresses    phy_* (physical), carrier_mailing_* (mailing)              (matching keys)
  record info  status_code (A = active), business_org_desc (entity type), mcs150_date (last filing update),
               add_date (first registered)

Public API, no key needed. Pages of 1M rows in a fixed order, each saved as it arrives (re-running resumes),
with back-off when the API rate-limits (takes ~15-30 minutes).
"""
import io, sys, time
from pathlib import Path

import pandas as pd, requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'data/sources/fmcsa_carriers.csv'
URL = 'https://data.transportation.gov/resource/az4n-8mr2.csv'
COLUMNS = ['dot_number', 'legal_name', 'dba_name', 'status_code', 'business_org_desc', 'mcs150_date', 'add_date',
           'phone', 'cell_phone', 'fax', 'email_address', 'company_officer_1', 'company_officer_2',
           'phy_street', 'phy_city', 'phy_state', 'phy_zip',
           'carrier_mailing_street', 'carrier_mailing_city', 'carrier_mailing_state', 'carrier_mailing_zip']
PAGE = 1_000_000

PARTS = OUT.with_name('fmcsa_parts.tmp')            # one file per page, so a stopped download resumes where it was
PARTS.mkdir(exist_ok=True)
offset, t0 = 0, time.time()
while True:
    part = PARTS / f'{offset // PAGE:02d}.csv'
    if part.exists():
        n = sum(1 for _ in open(part, encoding='utf-8')) - 1
        print(f'rows {offset:,}-{offset + n:,} already downloaded', flush=True)
    else:
        params = {'$select': ','.join(COLUMNS), '$order': ':id', '$limit': PAGE, '$offset': offset}
        for attempt in range(12):                    # the public API rate-limits (HTTP 429): back off up to ~10 min
            r = requests.get(URL, params=params, timeout=1800)
            if r.status_code == 200:
                break
            wait = min(60 * (attempt + 1), 600)
            print(f'  HTTP {r.status_code}, retrying in {wait}s', flush=True)
            time.sleep(wait)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), dtype=str, keep_default_na=False)
        df.to_csv(part, index=False)
        n = len(df)
        print(f'rows {offset:,}-{offset + n:,}  ({time.time() - t0:,.0f}s)', flush=True)
    if n < PAGE:
        break
    offset += PAGE

parts = [pd.read_csv(f, dtype=str, keep_default_na=False) for f in sorted(PARTS.glob('*.csv'))]
out = pd.concat(parts, ignore_index=True)
out = out.drop_duplicates('dot_number')
missing = [c for c in COLUMNS if c not in out.columns]
if missing:
    sys.exit(f'columns missing from the API answer: {missing}')
tmp = OUT.with_suffix('.csv.part')
out[COLUMNS].to_csv(tmp, index=False)
tmp.replace(OUT)
for f in PARTS.glob('*.csv'):
    f.unlink()
PARTS.rmdir()
print(f'done: {len(out):,} carriers -> {OUT}  ({time.time() - t0:,.0f}s)')

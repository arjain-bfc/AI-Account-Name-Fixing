"""Download FMCSA carrier emails (DOT number + email only) to join onto data/sources/fmcsa_census.csv.
Pages of 1M rows, ordered, with retries for rate limits. Output: data/sources/fmcsa_emails.csv
"""
import time, io
import requests, pandas as pd

URL = 'https://data.transportation.gov/resource/az4n-8mr2.csv'
OUT = 'data/sources/fmcsa_emails.csv'
PAGE = 1_000_000
parts, offset = [], 0
while True:
    params = {'$select': 'dot_number,email_address', '$where': 'email_address IS NOT NULL',
              '$order': ':id', '$limit': PAGE, '$offset': offset}
    for attempt in range(8):
        r = requests.get(URL, params=params, timeout=900)
        if r.status_code == 200:
            break
        wait = 30 * (attempt + 1)
        print(f'  HTTP {r.status_code}, waiting {wait}s', flush=True)
        time.sleep(wait)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text), dtype=str)
    parts.append(df)
    print(f'offset {offset:,}: {len(df):,} rows', flush=True)
    if len(df) < PAGE:
        break
    offset += PAGE
out = pd.concat(parts).drop_duplicates()
out.to_csv(OUT, index=False)
print(f'done: {len(out):,} carriers with email -> {OUT}')

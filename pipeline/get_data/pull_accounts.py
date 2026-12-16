"""Run accounts.sql against the DWH and save data/account_name_fixing_records.csv.
The previous extract is kept as data/old/account_name_fixing_records_<its date>.csv.
federal_tax_id is kept for local exact matching only; it can hold SSNs and must never go to the AI or a search.
"""
import os, time, warnings
from pathlib import Path
import pandas as pd, pyodbc
from dotenv import load_dotenv

warnings.filterwarnings('ignore')
HERE = Path(__file__).resolve().parents[2]
OUT = HERE / 'data/account_name_fixing_records.csv'
load_dotenv(HERE / '.env')      # DWH_SERVER (and optionally DWH_DATABASE)

if OUT.exists():
    stamp = time.strftime('%Y%m%d', time.localtime(OUT.stat().st_mtime))
    backup = OUT.parent / 'old' / f'{OUT.stem}_{stamp}.csv'
    backup.parent.mkdir(exist_ok=True)
    if not backup.exists():
        os.replace(OUT, backup)
        print('previous extract kept as', backup)

con = pyodbc.connect('Driver={ODBC Driver 18 for SQL Server};'
                     f"Server={os.environ['DWH_SERVER']};Database={os.environ.get('DWH_DATABASE', 'DataWarehouse')};"
                     'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;',
                     timeout=20, readonly=True)
t0 = time.time()
df = pd.read_sql((Path(__file__).parent / 'accounts.sql').read_text(), con)
# tax ID as digits only (dashes/spaces dropped); anything not 9 digits is blanked
tax = df.federal_tax_id.astype('string').str.replace(r'[^0-9]', '', regex=True)
df['federal_tax_id'] = tax.where(tax.str.len() == 9)
df.to_csv(OUT, index=False, encoding='utf-8-sig')
print(f'{len(df):,} accounts in {time.time() - t0:,.0f}s -> {OUT.name}; booked {int(df.is_booked.sum()):,}; '
      f'with tax ID {df.federal_tax_id.notna().sum():,}')

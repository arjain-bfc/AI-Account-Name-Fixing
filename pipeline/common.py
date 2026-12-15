"""Paths and small helpers used by every step."""
import re
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
STORE_DB = DATA / 'evidence_store.duckdb'

# how firmly an evidence item is tied to the account (see evidence.py)
STRONG, MEDIUM, WEAK = 'strong', 'medium', 'weak'


def txt(v):
    """A CSV value as clean text ('' for blank or NaN)."""
    return '' if v is None or v != v else str(v).strip()


def connect(db=STORE_DB):
    con = duckdb.connect(str(db))
    con.execute("SET preserve_insertion_order = false")
    con.execute("SET enable_progress_bar = false")
    # ZIP5 for display: ZIP+4 cut, a leading zero lost in a spreadsheet put back (same rule as normalize.zip5)
    con.execute("""CREATE OR REPLACE MACRO zip5(z) AS CASE
        WHEN length(regexp_replace(CAST(z AS VARCHAR), '[^0-9]', '', 'g')) IN (5, 9) THEN left(regexp_replace(CAST(z AS VARCHAR), '[^0-9]', '', 'g'), 5)
        WHEN length(regexp_replace(CAST(z AS VARCHAR), '[^0-9]', '', 'g')) IN (4, 8) THEN '0' || left(regexp_replace(CAST(z AS VARCHAR), '[^0-9]', '', 'g'), 4)
        END""")
    return con


def run_sql_file(con, path):
    """Run a .sql file statement by statement; {DATA} is replaced by the data folder."""
    text = re.sub(r'--[^\n]*', '', Path(path).read_text(encoding='utf-8'))
    for stmt in text.replace('{DATA}', DATA.as_posix()).split(';'):
        if stmt.strip():
            con.execute(stmt)

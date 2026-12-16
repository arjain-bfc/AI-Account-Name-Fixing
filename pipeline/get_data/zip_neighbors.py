"""Run once: the ZIP-neighbour table in data/reference/reference.duckdb, used by match.py for the "similar name nearby"
search: every pair of ZIPs whose centres are within 30 km (self included).
Source: Census ZCTA centres (data/reference/zip_centroids.csv, from data/reference/zcta_gazetteer.zip).
"""
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DATA

KM = 30
con = duckdb.connect(str(DATA / 'reference' / 'reference.duckdb'))
con.execute(f"""CREATE OR REPLACE TABLE zip_pt AS SELECT lpad(trim(GEOID::VARCHAR), 5, '0') zip5,
    trim(INTPTLAT::VARCHAR)::DOUBLE lat, trim(INTPTLONG::VARCHAR)::DOUBLE lon
    FROM read_csv('{(DATA / 'reference' / 'zip_centroids.csv').as_posix()}', all_varchar = true)""")
con.execute(f"""CREATE OR REPLACE TABLE zip_nb AS
    SELECT a.zip5 zip_a, b.zip5 zip_b,
           2 * 6371 * asin(sqrt(pow(sin(radians(b.lat - a.lat) / 2), 2)
               + cos(radians(a.lat)) * cos(radians(b.lat)) * pow(sin(radians(b.lon - a.lon) / 2), 2))) km
    FROM zip_pt a JOIN zip_pt b ON abs(a.lat - b.lat) < 0.3 AND abs(a.lon - b.lon) < 0.6""")
con.execute(f'DELETE FROM zip_nb WHERE km > {KM}')
print(con.execute('SELECT count(*), count(DISTINCT zip_a), round(avg(km), 1) FROM zip_nb').fetchone())
print(con.execute("SELECT km FROM zip_nb WHERE zip_a = '33166' AND zip_b = '33130'").fetchall(), '(Doral -> Miami)')

"""One-time download of Overture places in the US (lower 48 + AK + HI), only the columns the pipeline uses.
Output: data/sources/overture_us_places.parquet (about 17.7M places; read straight from Overture's public S3, ~1 hour).

  names        name (primary), alt_names (official / alternate / short names), brand (chain brand name)
  contact      phones, websites, emails, socials                                    (matching keys)
  address      street, town, region, postcode (the first address)                  (matching key)
  record info  operating_status, basic_category, confidence, sources (which feeds)
(Overture's per-source update times are not kept: in this release every place carries the same date.)
"""
import time
import duckdb
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]

RELEASE = "2026-11-18.0"
PLACES = f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=places/type=place/*.parquet"
OUT = HERE / "data/sources/overture_us_places.parquet"
US_BOXES = [(-125.0, 24.0, -66.5, 49.5), (-170.0, 51.0, -129.0, 71.5), (-161.0, 18.5, -154.5, 22.5)]  # lower 48, AK, HI

con = duckdb.connect()
con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; SET parquet_metadata_cache=true;")
start = time.time()
for i, (x1, y1, x2, y2) in enumerate(US_BOXES):
    part = OUT.with_name(f"overture_us_part{i}.tmp.parquet")
    con.execute(f"""
        COPY (
            SELECT id, names.primary AS name,
                   list_distinct(list_filter(list_transform(names.rules, lambda r: r.value),
                                             lambda v: v IS NOT NULL AND v <> names.primary)) AS alt_names,
                   brand.names.primary AS brand, phones, websites, socials, emails,
                   addresses[1].freeform AS street, addresses[1].locality AS town, addresses[1].region AS region,
                   addresses[1].postcode AS postcode, confidence, basic_category AS category, operating_status AS status,
                   list_transform(sources, lambda s: s.dataset) AS sources,
                   bbox.xmin AS lon, bbox.ymin AS lat
            FROM read_parquet('{PLACES}', hive_partitioning=1)
            WHERE bbox.xmin BETWEEN {x1} AND {x2} AND bbox.ymin BETWEEN {y1} AND {y2}
        ) TO '{part.as_posix()}' (FORMAT parquet)""")
    n = con.execute(f"SELECT count(*) FROM read_parquet('{part.as_posix()}')").fetchone()[0]
    print(f"part {i}: {n} places, {time.time() - start:.0f}s", flush=True)
parts = [OUT.with_name(f"overture_us_part{i}.tmp.parquet") for i in range(len(US_BOXES))]
files = ', '.join(f"'{p.as_posix()}'" for p in parts)
con.execute(f"COPY (SELECT * FROM read_parquet([{files}])) TO '{OUT.as_posix()}' (FORMAT parquet)")
for p in parts:
    p.unlink()                                       # the parts are only a step towards the one file
print("saved", OUT, f"{time.time() - start:.0f}s")

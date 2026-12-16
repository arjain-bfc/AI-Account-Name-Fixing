"""Build the evidence store (data/evidence_store.duckdb) from the downloaded public data. Run once; about 5 hours from scratch, about 1.5 hours when
the cleaned values (tables norm, nmclean) are carried over from an earlier store.

Steps
  1. extract   sources/<source>.sql pulls raw values out of each source file:
                 rec   one row per source record (display name, status, address, reference, detail such as
                       FMCSA filing dates and mailing address, or an Overture chain brand)
                 nm    every name a record carries (legal, dba, previous, owner company ...)
                 kraw  every raw search value (phone, email, website, address, person, EIN) + its role
  2. normalize every distinct raw value is turned into a key ONCE by the libraries in normalize.py, on all cores,
               and cached in table `norm` (names: table `nmclean`). Re-runs only process new values.
  3. keys      k = kraw joined to its key
  4. shared    keys_shared: keys used by more than CAP different businesses (registered-agent firms, accountants,
               call centres, malls, gmail.com ...) - these prove nothing and are ignored when matching
  5. words     tok/idf: name words by ZIP for the nearby-name search; idf = how rare a word is

Run:  python pipeline/build_store.py              (all sources)
      python pipeline/build_store.py overture     (re-extract one source, then redo steps 2-5)
      python pipeline/build_store.py --no-extract (redo steps 2-5 only, e.g. after a normalize.py change)

"""
import sys, time, os
from multiprocessing import Pool
from pathlib import Path
import pyarrow as pa, pyarrow.parquet as pq

from common import connect, run_sql_file, DATA

SOURCES = {'fmcsa': ['FMCSA'], 'overture': ['Overture']}
CAPS = {'phone': 10, 'email': 10, 'domain': 10, 'addr': 10, 'person': 25, 'ein': 10}
TMP = DATA / 'evidence_store_tmp'
LOG = DATA / 'evidence_store_build_log.txt'
T0 = time.time()


def say(m):
    line = f'{time.strftime("%H:%M:%S")} {time.time() - T0:7.0f}s  {m}'
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def normalize_todo(con, todo_sql, out_table, kind):
    """Run the library functions over the distinct values selected by todo_sql (columns key_type, raw, extra)
    and append (key_type, raw, extra, key) to out_table."""
    import normalize
    TMP.mkdir(exist_ok=True)
    src = TMP / f'{kind}_todo.parquet'
    if not (src.exists() and src.stat().st_size > 0):        # resume: reuse the to-do list and finished parts
        for f in TMP.glob(f'{kind}_*.parquet'):
            f.unlink()
        con.execute(f"COPY ({todo_sql}) TO '{src.as_posix()}' (FORMAT parquet)")
    n = pq.ParquetFile(src).metadata.num_rows
    say(f'  {kind}: {n:,} new distinct values to clean')
    if n == 0:
        src.unlink()                      # an empty list must not be reused by the next run
        return
    done, part = 0, 0
    with Pool(max(1, os.cpu_count() - 1)) as pool:
        for batch in pq.ParquetFile(src).iter_batches(batch_size=600_000):
            out = TMP / f'{kind}_done_{part:04d}.parquet'
            if out.exists():
                part += 1
                done += batch.num_rows
                continue
            kt, raw, extra = (batch.column(i).to_pylist() for i in range(3))
            by_type = {}
            for i, t in enumerate(kt):
                by_type.setdefault(t, []).append(i)
            jobs, idx = [], []
            for t, ids in by_type.items():          # chunks of 4,000 values of one key type per worker job
                for j in range(0, len(ids), 4000):
                    sl = ids[j:j + 4000]
                    jobs.append((t, [(raw[i], extra[i]) for i in sl]))
                    idx.append(sl)
            keys = [None] * len(kt)
            for sl, res in zip(idx, pool.imap(normalize.run_batch, jobs, chunksize=1)):
                for i, k in zip(sl, res):
                    keys[i] = k
            pq.write_table(pa.table({'key_type': kt, 'raw': raw, 'extra': extra, 'key': pa.array(keys, pa.string())}),
                           out)
            part += 1
            done += len(kt)
            if part % 5 == 0 or done == n:
                say(f'  {kind}: {done:,} / {n:,}')
    con.execute(f"INSERT INTO {out_table} SELECT * FROM '{(TMP / f'{kind}_done_*.parquet').as_posix()}'")
    for f in TMP.glob(f'{kind}_*.parquet'):
        f.unlink()


def main():
    con = connect()
    con.execute("SET memory_limit = '26GB'")
    con.execute(f"SET temp_directory = '{(DATA / 'duckdb_tmp').as_posix()}'")
    con.execute("""CREATE TABLE IF NOT EXISTS rec (source VARCHAR, rec_id VARCHAR, name VARCHAR, status VARCHAR,
                       street VARCHAR, city VARCHAR, state VARCHAR, zip5 VARCHAR, reference VARCHAR, detail VARCHAR)""")
    con.execute("ALTER TABLE rec ADD COLUMN IF NOT EXISTS detail VARCHAR")      # stores built before detail existed
    con.execute("CREATE TABLE IF NOT EXISTS nm (source VARCHAR, rec_id VARCHAR, name VARCHAR, name_type VARCHAR)")
    con.execute("""CREATE TABLE IF NOT EXISTS kraw (source VARCHAR, rec_id VARCHAR, key_type VARCHAR, raw VARCHAR,
                       extra VARCHAR, role VARCHAR, shown VARCHAR)""")
    con.execute("CREATE TABLE IF NOT EXISTS norm (key_type VARCHAR, raw VARCHAR, extra VARCHAR, key VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS nmclean (key_type VARCHAR, raw VARCHAR, extra VARCHAR, clean VARCHAR)")

    # 1. extract   ('--no-extract' = keep what is already extracted)
    todo = [] if '--no-extract' in sys.argv else [a for a in sys.argv[1:] if not a.startswith('--')] or list(SOURCES)
    for f in todo:
        codes = ', '.join(f"'{c}'" for c in SOURCES[f])
        for t in ('rec', 'nm', 'kraw'):
            con.execute(f"DELETE FROM {t} WHERE source IN ({codes})")
        run_sql_file(con, Path(__file__).parent / 'sources' / f'{f}.sql')
        n, nk = (con.execute(f"SELECT count(*) FROM {t} WHERE source IN ({codes})").fetchone()[0] for t in ('rec', 'kraw'))
        say(f'extract {f}: {n:,} records, {nk:,} raw values')
    con.execute("CHECKPOINT")

    # 2. normalize (only values not cleaned before)
    say('normalize: search values')
    normalize_todo(con, """SELECT DISTINCT key_type, raw, extra FROM kraw
                           ANTI JOIN norm USING (key_type, raw, extra)""", 'norm', 'keys')
    say('normalize: business names')
    normalize_todo(con, """SELECT DISTINCT 'name' key_type, name raw, '' extra FROM nm
                           ANTI JOIN nmclean ON nmclean.raw = nm.name""", 'nmclean', 'names')
    con.execute("CHECKPOINT")

    # 3. keys
    con.execute("""CREATE OR REPLACE TABLE k AS
        SELECT r.source, r.rec_id, r.key_type, unnest(string_split(n.key, '|')) key, r.role, r.shown
        FROM kraw r JOIN norm n USING (key_type, raw, extra) WHERE n.key IS NOT NULL""")
    say(f"keys: {con.execute('SELECT count(*) FROM k').fetchone()[0]:,}")

    # 4. shared keys: how many different businesses (cleaned names) sit behind each key
    con.execute("""CREATE OR REPLACE TABLE rec_clean AS
        SELECT r.source, r.rec_id, c.clean FROM rec r JOIN nmclean c ON c.raw = r.name""")
    cap_case = ' '.join(f"WHEN '{t}' THEN {n}" for t, n in CAPS.items())
    con.execute(f"""CREATE OR REPLACE TABLE keys_shared AS
        SELECT key_type, key, count(DISTINCT r.clean) n_businesses FROM k JOIN rec_clean r USING (source, rec_id)
        GROUP BY key_type, key HAVING count(DISTINCT r.clean) > CASE key_type {cap_case} END""")
    say('shared keys (ignored): ' + ', '.join(f'{t} {n:,}' for t, n in con.execute(
        "SELECT key_type, count(*) FROM keys_shared GROUP BY 1 ORDER BY 1").fetchall()))

    # 5. name words by ZIP, and how rare each word is
    con.execute("""CREATE OR REPLACE TABLE tok AS
        SELECT DISTINCT w, r.zip5, m.source, m.rec_id
        FROM (SELECT source, rec_id, unnest(string_split(c.clean, ' ')) w FROM nm JOIN nmclean c ON c.raw = nm.name) m
        JOIN rec r USING (source, rec_id)
        WHERE r.zip5 IS NOT NULL AND length(w) > 1 AND NOT regexp_matches(w, '^[0-9]+$')""")
    n_rec = con.execute("SELECT count(*) FROM rec").fetchone()[0]
    con.execute(f"""CREATE OR REPLACE TABLE idf AS
        SELECT w, count(*) df, ln({n_rec} / count(*)) idf FROM tok GROUP BY w""")
    say(f"name words: {con.execute('SELECT count(*) FROM tok').fetchone()[0]:,} rows, "
        f"{con.execute('SELECT count(*) FROM idf').fetchone()[0]:,} distinct words")
    say('totals: ' + ', '.join(f'{s} {n:,}' for s, n in con.execute(
        "SELECT source, count(*) FROM rec GROUP BY 1 ORDER BY 1").fetchall()))
    con.execute("CHECKPOINT")
    say('DONE')


if __name__ == '__main__':
    main()

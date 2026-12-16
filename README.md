# Account name cleanup (Beacon Funding)

Fixes the legal **NAME** and the public-facing **DBA** of the unbooked accounts in DWH `dim.Account` (~347k).
For each account the system gathers evidence (public records, Google results, the business's own website), one AI
call decides both fields, and code checks the AI's answer before anything is written.

- **Booked deals** take the LeasePlus name and DBA as they are.
- **Accounts with no evidence** keep their current values (formatted).
- **Every write** lists the evidence behind it.

## Folders

| Folder | What is in it | In git |
|---|---|---|
| `pipeline/` | the code (see *How a run flows*) | yes |
| `pipeline/get_data/` | one-time downloads: the account extract, FMCSA, Overture, the ZIP-neighbour table | yes |
| `pipeline/sources/` | one SQL file per public source: how its download is loaded into the evidence store | yes |
| `notebooks/walkthrough.ipynb` | one account through every step, tracing a written value to its source, batch checks | yes |
| `docs/` | one-page write-ups: how it works, for data people and for business users | yes |
| `data/` | all data (below) | **no**: customer data, ~70 GB |
| `archive/` | earlier experiments, kept for reference | **no** |

## Data (`data/`, local only)

| Path | What it is | Made by |
|---|---|---|
| `account_name_fixing_records.csv` | the accounts from DWH `dim.Account`, with contacts; the pipeline's input | `get_data/pull_accounts.py` |
| `sources/fmcsa_carriers.csv` | FMCSA motor-carrier census, one row per USDOT number (see *Public sources*) | `get_data/fmcsa_download.py` |
| `sources/overture_us_places.parquet` | Overture Maps places in the US (see *Public sources*) | `get_data/overture_download.py` |
| `reference/reference.duckdb` | ZIP codes within 30 km of each other, for the "similar name nearby" search | `get_data/zip_neighbors.py` |
| `evidence_store.duckdb` | **the evidence store**: every FMCSA and Overture record with its names and match keys | `build_store.py` |
| `business_words.txt` | words common in business names, used to tell a person's name from a business name | `flags.py` |
| `cache.sqlite` | every Google search, website read and AI web search, as received (each paid for once) | `run.py fetch` |
| `runs/<batch>/` | one folder per batch: accounts, store matches, evidence, AI answers, results, write-back, `runs.jsonl` | `run.py` |
| `writeback.sqlite` | every field decision from every run, one row per account, field and run | `run.py finish` |
| `batch_ids/` | the account-ID lists that define each test batch | by hand |
| `reports/` | spreadsheets for people: summaries, Amber's reviews, examples | by hand |
| `analysis/` | one-off test results and logs | by hand |
| `sources/old_downloads/`, `sources/not_used/`, `old/` | earlier downloads and extracts, sources tried and dropped (USPTO, state registries), backups | kept for reference |

**What DuckDB does here.** DuckDB is a database that lives in a single file and runs inside Python, with no server.
It does three jobs:
1. **Holds the evidence store** (`evidence_store.duckdb`): ~22M public records, every name they carry and every
   phone/email/website/address turned into a standard match key. Matching 300 accounts against all of it takes about
   90 seconds (`match.py`), because the lookups are joins on those keys.
2. **Loads the downloads**: the `pipeline/sources/*.sql` files read the CSV and Parquet files directly with SQL.
3. **Downloads Overture**: `overture_download.py` queries Overture's public files on Amazon S3 and keeps only US places
   and the columns we use.

SQLite (also one file, built into Python) is used for the two small row-by-row stores: the search cache and the
write-back log.

## Public sources

Each source is downloaded once into `data/sources/`, then loaded into the evidence store by its SQL file.

| | FMCSA (US DOT motor-carrier census) | Overture Maps places |
|---|---|---|
| Size | ~4.5M carriers | ~17.7M US places |
| Names | legal name, DBA | main name, plus official / alternate / short names (rare: ~15k places) |
| Match keys | main phone, cell, fax, email (and its domain), physical address, mailing address (when different), officers | phones, emails (and their domains), websites, address |
| Record detail shown to the AI | active / inactive, entity type (corporation, individual, partnership; filled for ~16%), last filing update, first registered | open / closed, category, which feeds it came from (Meta, Microsoft, Foursquare, BrightQuery), chain brand |
| Cost | free, public API (data.transportation.gov) | free, public files (Amazon S3) |

## How a run flows

```
flags.py      which fields are open for update for each account: NAME, DBA, both or neither (booked / person's name / no DBA)
   │
store         match.py      FMCSA + Overture records in the evidence store tied to the account by phone,
                            email, domain or address                                                     -> 1_store.pkl
fetch         search.py     Google Maps and web searches (Serper, paid, cached)
              websites.py   the home page of the account's own website
              websearch.py  OPTIONAL, off by default (--max-websearch 0): an AI web search for accounts where nothing
                            tied; meant as a separate later pass (see below)
build         evidence.py   every item tied to the account, rated strong / medium / weak
              names.py      legal endings shown next to the account's names
              ai.py         the AI request (prompt + account + evidence)                                 -> 3_build.jsonl
ai            ai.py         one call per account                                                         -> 4_ai_<tag>.jsonl
finish        finish.py     proof check, legal-ending check, one spelling, CRM write-back rows           -> 5_results_<tag>.csv
                                                                                                         -> 6_writeback_<tag>.csv
```

Shared pieces: `normalize.py` turns phones, emails, domains, addresses and names into match keys with standard
libraries (the same code on both sides); `cache.py` stores searches and website reads; `common.py` holds paths.

## Setup

```
pip install -r requirements.txt          # Python 3.12
crawl4ai-setup                           # once, for the website reader
copy .env.example .env                   # then fill in the keys
```

One-time data setup, in this order (everything goes to `data/`):

| Step | Command | Time |
|---|---|---|
| 1. Accounts from the DWH (`DWH_SERVER` in `.env`) | `python pipeline/get_data/pull_accounts.py` | minutes |
| 2. FMCSA download | `python pipeline/get_data/fmcsa_download.py` | ~30 min |
| 3. Overture download | `python pipeline/get_data/overture_download.py` | ~1 hour |
| 4. ZIP neighbours (needs `data/reference/zip_centroids.csv`) | `python pipeline/get_data/zip_neighbors.py` | 1 min |
| 5. Evidence store | `python pipeline/build_store.py` (or `build_store.py fmcsa` to reload one source) | hours |
| 6. Business-word list | `python pipeline/flags.py` | 1 min |

## Run it

```
python pipeline/run.py <batch> --accounts-file <ids.csv> --max-credits 3000 --max-scrapes 300
python pipeline/run.py <batch> ai finish --tag B      # a second AI run on the same evidence
python pipeline/run.py <batch> finish --tag B         # re-apply finish.py rules to saved answers (free)
```

`--max-credits` caps new Google searches (0 = cache only); `--max-websearch` the optional AI web search (0 = off).

## Tracing and checks

- **Every written value** has a chain: `6_writeback_<tag>.csv` (old value, new value, decision, evidence IDs, check
  note, AI reason) → `5_results_<tag>.csv` (what the AI proposed vs what was written) → `3_build.jsonl` (each evidence
  item: source, record ID or URL, name shown, and `linked_by`: which phone/email/address tied it) → the raw result in
  `cache.sqlite` or the source record. `trace()` in the notebook prints this chain for any account.
- **Every run** appends a line to `data/runs/<batch>/runs.jsonl`: date, steps, settings, git commit, code and prompt
  fingerprints, AI model, and the dates of the input files.
- **Regression check** after changing `finish.py`, `names.py` or `flags.py` (free, uses saved AI answers):
  `python pipeline/replay.py random300:D sample1000:B` lists every account that would now come out differently.
- **Prompt changes**: a new AI run on the same evidence with a new tag (`ai finish --tag X`), then compare the two
  `5_results` files.

## The rules, in one place each

- **Which fields are open for update:** `flags.py`.
- **How the AI decides** (the NAME steps 1–5, DBA rules, formatting): the prompt in `ai.py`.
- **What code double-checks** (`finish.py`):
  - A new value must be shown by a strong item or two independent medium items.
  - A legal ending must be shown with the name.
  - A person's name never replaces a business name.
  - A name with a legal ending isn't swapped for one without.
  - The old name becomes the DBA when NAME changes to a different company.

## Optional: AI web search pass

Off by default. With `--max-websearch N` the fetch step runs an AI web search (Azure, built-in web search tool, at most
4 searches per account, capped at N new calls) for accounts where nothing else tied but there is a real name (2+ words)
and a real street. Answers are cached; the build step uses any cached answer.

- When: as a separate pass after the main run, on the accounts that found nothing (newest first), with a set budget.
- Value: improves about 9% of the accounts it runs on, mostly a missing legal ending; finds some names nothing else
  does (state registries). Tested on ~250 calls.
- Cost: about $0.041 per account searched (~$14 per 1,000 Bing searches + tokens); ~8% of accounts are eligible,
  about $1,100 if run on all of them. The main run without it is about $740.


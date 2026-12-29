# Account name cleanup (Beacon Funding)

Fixes the legal **NAME** and the public-facing **DBA** of the unbooked accounts in DWH `dim.Account` (~347k).
For each account the system gathers evidence (public records, Google results, the business's own website), one AI
call decides both fields, and code checks the AI's answer before anything is written.

- **Booked deals** take the LeasePlus name and DBA as they are.
- **Accounts with no evidence** keep their current values (AI only formats).
- **Every write** lists the evidence behind it.

## Folders

| Folder | What is in it | In git |
|---|---|---|
| `pipeline/` | the code (see *How a run flows*) | yes |
| `pipeline/get_data/` | one-time downloads: the account extract, FMCSA, Overture, the ZIP-neighbour table | yes |
| `pipeline/sources/` | one SQL file per public source: how its download is loaded into the evidence store | yes |
| `notebooks/walkthrough.ipynb` | one account through every step, tracing a written value to its source, batch checks | yes |
| `docs/` | one-page write-ups: how it works, for data people and for business users | yes |
| `data/` | all data (below) | **no**: customer data, ~35 GB (evidence store ~18 GB, raw FMCSA + Overture downloads ~16 GB) |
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
   phone/email/website/address turned into a standard match key. Matching a batch of accounts against all of it takes
   about 1.5–2.5 minutes (`match.py`), because the lookups are joins on those keys.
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
| Names | legal name, DBA | main name |
| Match keys | main phone, cell, fax, email (and its domain), physical address, mailing address (when different), officers | phones, emails (and their domains), websites, address |
| Record detail shown to the AI | active / inactive, last filing update, first registered, mailing address | open / closed, category, which feeds it came from (Meta, Microsoft, Foursquare, BrightQuery), chain brand |
| Cost | free, public API (data.transportation.gov) | free, public files (Amazon S3) |

## Tech used

| What | Used for | Where |
|---|---|---|
| Python 3.12 | everything | `pipeline/` |
| Azure OpenAI (deployment set in `.env`) | the one AI call per account; optional AI web search | `ai.py`, `websearch.py` |
| Serper (Google search API, paid) | Google Maps and web searches | `search.py` |
| Crawl4AI | reads the home page of the account's own website | `websites.py` |
| DuckDB | evidence store, loading the downloads, Overture download (see *What DuckDB does here*) | `build_store.py`, `match.py`, `sources/*.sql` |
| SQLite | search cache, write-back log | `cache.py`, `run.py` |
| SQL Server (pyodbc) | account extract from the DWH | `get_data/pull_accounts.py` |
| FMCSA public API (Socrata), Overture public files (S3) | the two public sources | `get_data/` |
| phonenumbers, email-validator, tldextract | phone, email and website keys | `normalize.py` |
| usaddress, usaddress-scourgify | address keys (USPS standard form) | `normalize.py` |
| cleanco, nameparser, probablepeople, python-stdnum | legal suffixes, person names, person-vs-business, tax IDs | `normalize.py`, `names.py`, `flags.py` |
| RapidFuzz | name similarity | `match.py`, `evidence.py`, `search.py`, `finish.py` |
| pandas, pyarrow | tables and Parquet files | throughout |
| Jupyter | the walkthrough notebook | `notebooks/` |

Versions are pinned in `requirements.txt`.

## How a run flows

```
flags.py      which fields are open for update for each account: NAME, DBA, both or neither (booked / person's name / no DBA)
   │
store         match.py      FMCSA + Overture records in the evidence store tied to the account by phone,
                            email, domain or address                                                     -> 1_store.parquet
fetch         search.py     Google Maps and web searches (Serper, paid, cached)
              websites.py   the home page of the account's own website
              websearch.py  OPTIONAL, off by default (--max-websearch 0): an AI web search for accounts where nothing
                            tied; meant as a separate later pass (see below)
build         evidence.py   every item tied to the account, rated strong / medium / weak
              names.py      legal suffixes shown next to the account's names
              ai.py         the AI request (prompt + account + evidence)                                 -> 3_build.jsonl
ai            ai.py         one call per account                                                         -> 4_ai_<tag>.jsonl
              people.py     capitals of people's names, a separate short prompt                          -> 4_people_<tag>.jsonl
finish        finish.py     proof check, legal-suffix check, one spelling, CRM write-back rows           -> 5_results_<tag>.csv
                                                                                                         -> 6_writeback_<tag>.csv
```

Shared pieces: `normalize.py` puts phones, emails, websites, addresses and names into one standard form (a *match
key*) so the same value written two ways still matches, using the same code for our accounts and the public records;
`cache.py` saves every search and website read; `common.py` holds file paths.

## Words used here

| Word | Meaning |
|---|---|
| **batch** | a set of accounts processed together; its files are in `data/runs/<batch>/` |
| **run name** (`--tag`) | a label for one AI run on a batch, so runs sit side by side instead of overwriting each other. Use the date plus what changed, e.g. `2026-12-15_fmcsa-fax-mailing` (older runs use single letters A, B, C, D) |
| **evidence item** | one thing found about an account (a public record, a search result, its website), numbered E1, E2 ... |
| **tied** | an evidence item counts only if it shares a phone, email, website or address with the account |
| **strong / medium / weak** | how an item is tied: strong = phone, email or own website; medium = address; weak = a value many businesses share, or the name only |
| **match key** | a phone, email, website or address in one standard form (see above) |
| **evidence store** | the local database of public records (FMCSA, Overture) searched for every account |
| **open for update / not_changed** | whether a field may be changed for an account; a field not open keeps its current value (decision `not_changed`, with the reason in `hold_note`, e.g. "DBA left blank: the CRM has no DBA") |
| **write-back** | the rows to be written to the CRM: old value, new value, and the evidence behind it |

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
python pipeline/run.py <batch> ai finish --tag 2026-12-15_new-prompt   # another AI run on the same evidence
python pipeline/run.py <batch> finish --tag 2026-12-15_new-prompt       # re-apply finish.py rules to saved answers (free)
```

`--max-credits` caps new paid Google searches (0 = use only searches already saved); `--max-websearch` caps the
optional AI web search (0 = off).

## Tracing a value back, and checking changes

- **Where did a written value come from?** Follow the files back: `6_writeback_<run>.csv` (old value, new value,
  decision, evidence IDs, AI reason) → `5_results_<run>.csv` (what the AI proposed and what was finally written) →
  `3_build.jsonl` (each evidence item: source, record ID or link, name shown, and `linked_by`: which phone, email or
  address tied it) → the saved search result in `cache.sqlite` or the public record. `trace()` in the notebook prints
  all of this for any account.
- **What exactly ran?** Every run adds a line to `data/runs/<batch>/runs.jsonl`: date, steps, settings, the git commit,
  a short code that changes whenever the code or the prompt changes (so two runs with the same code are known to match),
  the AI model, and the dates of the input files.
- **Re-check after a rule change** (free, no AI calls): after editing `finish.py`, `names.py` or `flags.py`, run
  `python pipeline/replay.py random300:D sample1000:B`. It re-applies the current rules to AI answers already saved and
  lists every account that would now come out differently. If only the accounts you meant to change are listed, the
  edit is safe.
- **Trying a prompt change:** run the AI again on the same evidence under a new run name, then compare the two
  `5_results` files. Expect some difference from the AI alone: two runs of the same prompt differ on about 10% of
  accounts, mostly wording and capitals.

## The rules, in one place each

- **Which fields are open for update:** `flags.py`.
- **How the AI decides** (the NAME steps 1–5, DBA rules, formatting): the prompt in `ai.py`.
- **What code double-checks** (`finish.py`):
  - A new value must be shown by a strong item or two independent medium items.
  - A legal suffix must be shown with the name.
  - A business registered under its owner's name (shown by a state, federal or FMCSA record with the business as its DBA): the person goes in NAME and the business in DBA, unless the business has its own LLC or Inc. Otherwise a person's name never replaces a business name.
  - A name with a legal suffix isn't swapped for one without.
  - When the CRM has no DBA and NAME changes to a different company, a DBA is still written: the AI's, or else the
    old name (in testing the AI often left it out, and the name we knew the account by was lost).

## Optional: AI web search pass

Off by default. With `--max-websearch N` the fetch step runs an AI web search (Azure, built-in web search tool, at most
4 searches per account, capped at N new calls) for accounts where nothing else tied but there is a real name (2+ words)
and a real street. Answers are cached; the build step uses any cached answer.

- When: as a separate pass after the main run, on the accounts that found nothing (newest first), with a set budget.
- Value: improves about 9% of the accounts it runs on, mostly a missing legal suffix; finds some names nothing else
  does (state registries). Tested on ~250 calls.
- Cost: about $0.041 per account searched (~$14 per 1,000 Bing searches + tokens); ~8% of accounts are eligible,
  about $1,100 if run on all of them. The main run without it is about $740.


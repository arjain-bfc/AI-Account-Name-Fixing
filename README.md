# Account name cleanup (Beacon Funding)

Fixes the legal **NAME** and the public-facing **DBA** of the unbooked accounts in DWH `dim.Account` (~347k).
For each account the system gathers evidence (public records, Google results, the business's own website), one AI
call decides both fields, and code checks the AI's answer before anything is written.

- **Booked deals** take the LeasePlus name and DBA as they are.
- **Accounts with no evidence** keep their current values (formatted).
- **Every write** lists the evidence behind it.

## Folders

| Folder | What is in it |
|---|---|
| `pipeline/` | the code (below) |
| `pipeline/get_data/` | one-off downloads: the account extract (`accounts.sql`, `pull_accounts.py`), Overture places, FMCSA emails, the ZIP-neighbour table |
| `pipeline/sources/` | one SQL file per public source, read by `build_store.py` |
| `notebooks/walkthrough.ipynb` | one account through every step, tracing a written value to its source, batch checks (no cost) |
| `docs/` | one-page write-ups: how it works, for data people and for business users |
| `data/` | **local only, not in git** (customer data, ~70 GB): inputs, the evidence store (`evidence_store.duckdb`), the search cache (`cache.sqlite`), every run in `data/runs/<batch>/` |
| `archive/` | **local only, not in git**: earlier experiments, kept for reference |

## How a run flows

```
flags.py      which fields are open for update for each account: NAME, DBA, both or neither (booked / person's name / no DBA)
   │
store         match.py      FMCSA + Overture records tied to the account by phone, email, domain, address  -> 1_store.pkl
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

One-time data setup (all output goes to `data/`):
- `python pipeline/get_data/pull_accounts.py` extracts the accounts from the DWH (`DWH_SERVER` in `.env`).
- The source downloads go in `data/sources/` (FMCSA census and emails, Overture places: see `pipeline/get_data/`).
- `python pipeline/get_data/zip_neighbors.py` builds the ZIP-neighbour table from `data/zip_centroids.csv`.
- `python pipeline/build_store.py` builds the evidence store, which takes about 5 hours.
- `python pipeline/flags.py` builds the business-word list.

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
  `python pipeline/replay.py random300:C sample1000:B` lists every account that would now come out differently.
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


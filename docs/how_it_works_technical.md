# Account Name Cleanup – How the System Works (technical)

**Goal:** for each unbooked CRM account (347k in `dim.Account`), set NAME = legal name and DBA = public-facing name, based on evidence. Booked deals take their LeasePlus values and are out of scope.

## Flow

| Step | What happens | Output |
|---|---|---|
| 0. Flags (`flags.py`) | Decide which fields are open for update (NAME, DBA, both or neither). Booked deals: neither. NAME is a person's name: hold NAME, only its capitals are fixed, by a separate short AI prompt (`people.py`: asked until two answers agree; an answer that changes anything but capitals is thrown out). With no DBA, the account is not searched or sent to the main prompt. A placeholder DBA (TBD, N/A) counts as blank and is cleared. Blank DBA: filled only from the business's own home page, or when NAME is replaced. | `fields` per account |
| 1. Store (`match.py`) | Match each account to **FMCSA** (4.5M carriers) and **Overture** (17.7M places), held in the DuckDB evidence store (`evidence_store.duckdb`), on phone (incl. FMCSA cell and fax), email, web domain, address (incl. FMCSA mailing address), owner name and business name. Matched records also show their detail: FMCSA last filing update and first registration, Overture chain brand. Values are put into one standard form by standard libraries (phonenumbers, usaddress + scourgify, tldextract, email-validator, cleanco, nameparser) on both sides. Values used by many businesses (gmail.com, City Hall addresses) are listed in the `keys_shared` table and flagged *used by many businesses*. | `1_store.parquet` |
| 2. Fetch (`search.py`, `websites.py`, `websearch.py`) | Paid, cached in `cache.sqlite`:<br>• the account's own website home page (from its website or email domain)<br>• **Google Maps**: name + city, state<br>• **Google web**: name + full address (property and people-search sites excluded)<br>• **AI web search fallback (optional, off by default)**: `--max-websearch N`; only when nothing tied *and* the account has a real name (2+ words) and a real street; at most 4 searches. Planned as a separate pass after the main run | cache |
| 3. Build (`evidence.py`) | Every item must **match** the account by a phone, email, own domain or address. It either **matches the account** (its own CRM value) or **matches via a record**: a value on an FMCSA/Overture record already matched to the account (e.g. a BBB page with the phone on FMCSA record E1). Matching via a record finds listings when the CRM phone or address is out of date. It is rated medium at most, because it rests on the record's own match to the account, and it is not used in the own-website check: that check tests whether the CRM website really is this business, and a wrong CRM website would otherwise confirm itself through the records it matched. Each item keeps its matches as fields (`_matches`: what, value, matched_against, `crm_value` true/false, `used_by_many_businesses` true/false) and as a plain sentence (`linked_by`) made from them; the AI reads the sentence, scoring reads the fields. A value **used by many businesses** (gmail.com, a registered-agent or City Hall address, an address where the store shows several businesses) says little about which business this is. Strength: **strong** = phone / email / own domain matching the account; **medium** = address matching the account, or any match via a record; **weak** = only values used by many businesses, or the name alone. Items get IDs (E1…), and the names shown are grouped into candidates (C1…). | `3_build.jsonl` |
| 4. AI (`ai.py`) | **One call per account** (Azure `gpt-6-luna`, strict JSON). For NAME and DBA separately it chooses `keep_current` / `tidy_up` / `change` and cites evidence IDs. The rules live in the prompt (legal name vs DBA, "X dba Y" splits, government bodies, never a person's name over a company name). | `4_ai_<tag>.jsonl` |
| 5. Finish (`finish.py`) | Code enforces a minimum proof floor: a new value must be shown by a **strong item or two independent medium items**. A legal suffix is kept only if evidence shows it, and names are put in one consistent format. Write-back is one row per field. | `5_results`, `6_writeback`, `writeback.sqlite` |

**Completely different NAME.** `finish.other_company` allows it only when a strong or medium item shows the current name (same business) and a source shows the new one as a legal name. `sources.py` lists which sites count: state, federal and FMCSA records with or without LLC or Inc.; own website, BBB and BuildZoom, or two different other sites, when they show it with a legal suffix or say "X dba Y". When sources disagree, the prompt (`ai.py`) tells the AI which kind to prefer. Initials, short forms and fuller forms of the current name are the same name, not a different one. `finish.owner_is_legal`: a business registered under its owner's name gets the person in NAME and the business in DBA, only when a state, federal or FMCSA record shows both and nothing shows the business with its own LLC or Inc.

Run: `python pipeline/run.py <batch> [store fetch build ai finish] --accounts-file … --max-credits … --max-websearch … --tag …`. Each step can be re-run on its own, and a finish-rule change needs no new AI calls.

## Design choices

- **Evidence first, AI second.** The AI only sees items code has already tied to the account, and code re-checks its citations.
- **No manual review queue.** In doubt, the current name is kept and formatted.
- **Deterministic where possible.** Searches are cached, so re-runs reproduce the same evidence.
- **Sources:** FMCSA and Overture only. USPTO was removed (false matches); ZoomInfo names are not used.

## How it was validated

- **Code tidy-up check:** after the code was reorganised, 6 test runs gave identical results and write-back.
- **Amber's hand-checked set (152 accounts):**
  - 105 same name;
  - 20 differ only in the legal suffix;
  - 3 have her name in our DBA;
  - 24 differ. Of those 24: 7 listing names put into NAME, 4 abbreviations kept, 6 where our name is evidence-backed, 3 where Amber had outside information.
- **Fallback test (optional pass):** right name for 8 of 15 hard cases, with no confident wrong answers. On ~250 calls it improved about 9% of the accounts it ran on, mostly a missing legal suffix, at about $0.041 per account (~$1,100 for all eligible accounts; the main run is about $740).

## Known limits

- Businesses with almost no web presence keep their CRM name. Google ranking for vague names ("Lawn Svc") is noisy run to run.
- **Dissolved entities:** a dissolved LLC at the same address can be an old name. It's flagged to the AI, not filtered out.
- **Address spelling variants** the normalising library doesn't merge ("Freehill Road" vs "Free Hill Rd") don't tie.

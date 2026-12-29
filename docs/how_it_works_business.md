# Account Name Cleanup – What It Does

**The problem:** many CRM account names are messy: all capitals, abbreviations ("SPM LLC", "Landscpg Mntnc"), missing or wrong legal suffixes, or the trading name where the legal name should be. That hurts client communications and loan documents.

**What we fix:**
- **Account Name** → the company's **legal name** (e.g. "Schneider Property Management LLC").
- **DBA** → the name the business **trades under** with the public (signs, website, Google).

Booked deals are not touched; they take their names from LeasePlus.

## How it works, in four steps

1. **Gather evidence.** For each account we look the business up in government trucking records (FMCSA), a large business-listings database, its own website, Google Maps and Google search. An optional extra step, run later and only for accounts where nothing was found, has an AI search the web, including state business registries.
2. **Check it's really the same business.** Evidence only counts if it shows the account's **own phone, email, website or address**. A similar name alone never counts.
3. **AI decides.** The AI reads the checked evidence and, for each field, either keeps the current name (tidied), improves it, or replaces it. It must point to the evidence it used.
4. **Safety check.** A name change goes through only if it's backed by strong evidence (same phone, email or website) or by two separate sources matching the address. Otherwise the current name stays, just formatted properly.

## What to expect

- **Most changes are improvements to the same name:** proper capitals, abbreviations spelled out, correct "LLC / Inc.".
- **A smaller share are real corrections,** e.g. the legal name replacing a nickname.
- **When we can't prove anything, nothing changes** except formatting. A wrong company name is worse than an untidy one.
- **Every change is traceable** to its source (registry page, website, listing).
- **Not done yet:** blank DBAs are left blank for now. The AI's suggestions for them are saved, so they can be used later.

## How we know it works

- We compared it with **Amber's hand-checked accounts**: it agreed on most names, and where it differed it usually had evidence for its choice.
- On the hardest cases, the optional AI web search found the right legal name about half the time and **never guessed wrong with confidence**. It improves about 1 in 11 of the accounts it runs on, so it is kept as a separate step with its own budget.

## Limits

- Very small businesses with almost no online presence will keep their current name.
- A business that recently changed hands may still show its old registered name.

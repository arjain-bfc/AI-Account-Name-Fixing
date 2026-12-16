"""Step 4 (ai): one request per account (prompt + account + evidence), one call, a JSON answer.

  One prompt for every account: the legal NAME and the public-facing DBA, each with its own decision and evidence.
  The AI always gives both; the account's flags (flags.py) decide which are used (finish.py).

  build_request(a, ev, groups, endings)  ->  request dict, saved to disk by the build phase
  call(client, request)                  ->  (answer, cost); waits out Azure's per-minute token limit
"""
import json, os, time

from openai import OpenAI

from common import txt

LUNA_IN, LUNA_OUT = 0.10 / 1e6, 0.50 / 1e6     # $ per token


EVIDENCE = """Evidence
- Code tied each item to the account ("linked_by"): strong = same phone, email or own website; medium = same address;
  weak = only a shared value or a similar name.
- A tie shows an item is connected to the account, not that it is the same company. Related companies (a sister
  company, the owner's other business, another branch) often share a phone, email domain, office or officer.
- Names: store records, Google Maps and the knowledge panel give name_shown; for web pages read page_title and
  snippet (ignore site names like "Yelp" and list pages like "Top 10 ...").
- Kinds: registry = FMCSA or a state licence/registry page (other_names can list the carrier's DBA); self-published =
  the business's own website or social page; listings = Google Maps, Overture, BBB and other directories.
- Store records can carry "detail". FMCSA: the entity type from the carrier's own filing (corporation, individual or
  partnership; often missing), the date of its last filing update and when it first registered; Overture: the chain
  brand, if any. "corporation" means a registered company (Inc., Corp. or LLC - it does not say which ending);
  "individual" means the registered name is the owner, not a company. A record not updated for many years may show an
  old name.
- Own website = the home page of the account's website or email domain; weak when nothing on it matches the account
  (an old, reused or unrelated domain).
- "web page (AI web search)": found by a last-resort AI web search; snippet is the page text it quoted, which code
  matched to the account. A status of dissolved or inactive means that name may be out of date."""

DECISIONS = """Each field gets a decision:
- keep_current: no better value is shown. Only format the current value.
- tidy_up: the same company, its name written better or more fully (spelling, missing words, legal ending).
- change: a different name.
Any new value must be shown by a strong item or by two independent medium items."""

NAME_RULES = """NAME is the company's legal name. Decide in this order and stop at the first step that applies:
1. The current NAME is blank or not a name (an email, web address, username, number, placeholder): use the
   best-proven name for the business.
2. The current NAME holds both names ("X dba Y", "X d/b/a Y", "X doing business as Y"): the legal name (the registered
   entity, or the owner for a sole proprietor) goes to NAME and the trading name to DBA, even when current_dba is
   empty. Drop the "dba" text and stray brackets or characters. The split itself needs no evidence.
3. Same company, better name: a registry, the business's own site or listings show this business's own name written
   more fully or correctly (spelling, abbreviation spelled out, a missing word, legal ending) -> tidy_up to that.
   A name with another place, person or set of words added ("X of Minnesota", "George W. X Company") is another
   company or branch: step 4 applies.
4. A different company: change NAME to it only if BOTH
   a) it is linked to this business by one of: a registry that lists the current NAME or DBA as its DBA; the
      business's own website or copyright line naming that company; our contact as its registered officer; the
      account's own email address (the full address, not only the domain) on its record; AND
   b) nothing shows the current name as a company of its own: the current NAME has no legal ending, and no strong or
      medium item shows the current name with LLC, Inc. or similar.
   A shared phone, email domain, office or address alone is not a link: that is usually a related company. A record
   in another state is this business only if it lists the current name as its DBA or the business's own site names it. The
   other company must be a company: a person's name (a sole proprietor or owner, e.g. a carrier registered as
   "John A Smith") never replaces a business name - keep the current name. A new trading name with no legal entity (a rebrand on listings) is a
   DBA, not a NAME.
5. Otherwise keep the current name (keep_current, or tidy_up if you add its legal ending).
Apart from the step 2 split, never replace a business name with a person's name: the owner's name on a registry is
not the business's legal name when the business shows itself as a company. When unsure between 4 and 5, choose 5: a wrong company is worse
than a missing ending.
Government bodies (city, county, town, state agency, school district): when the current name includes a department or
division, keep it in NAME, written in full ("CITY OF SPRINGFIELD STREETS" -> "City of Springfield Street Department");
never cut it to the bare government name, and never add a department the current name does not have.
Legal ending: you decide it. Add one only if a strong item, or two independent items, show that ending right after
this name for this business (legal_endings_found lists what code found; code drops an ending no strong or
medium item shows).
Spelling: a registry proves which company it is and its ending, not its spelling (registry records can hold typos);
use the spelling the business's own pages and listings use."""

DBA_RULES = """DBA is the public-facing name: what the business is called on Google Maps, its signs, website and social pages.
- tidy_up the DBA when listings or self-published items show it spelled better or more completely; change it when they
  show the business now trades under a different name.
- No legal ending on the DBA unless the business writes it that way itself.
- If the current DBA is the same name as the current NAME, give the DBA the same value as your NAME, unless the
  evidence shows a different public name.
- If the account has no DBA: when NAME changes to a different company (step 4), give the name the business trades
  under (usually the current NAME, formatted) as the DBA; otherwise give one only when the evidence shows the business
  trading under a name different from its legal name; else leave it empty with keep_current.
- If the current NAME is a person's name, the evidence was gathered with the DBA."""

FORMAT = """Formatting: title case, keeping the business's own acronyms and initials (LLC, USA, J&R) and its own "&" or "and";
no trailing city or state ("Acme Lawn - Dallas, TX" -> "Acme Lawn").
"value" is the field's final value (the formatted current value for keep_current). "current_formatted": the current
value with only these formatting rules applied, whatever you decide ("" if it is blank). "from": "current" if it is the
current value, the candidate ID (C1, C2 ...) it comes from, or "other". Cite evidence by ID only: for both NAME and
DBA, cite every item that shows the value you give, including one where it appears only among other_names (a
registry's DBA, for example)."""

PROMPT = f"""You decide the correct legal business NAME and the public-facing DBA for one account in Beacon Funding's
equipment-finance CRM. Decide each field on its own evidence.

{EVIDENCE}

{DECISIONS}

{NAME_RULES}

{DBA_RULES}

{FORMAT}

Account and evidence (JSON):
{{payload}}"""

FIELD = {"type": "object", "additionalProperties": False, "required": ["decision", "value", "current_formatted", "from", "evidence_ids"],
         "properties": {"decision": {"type": "string", "enum": ["change", "tidy_up", "keep_current"]},
                        "value": {"type": "string"}, "current_formatted": {"type": "string"}, "from": {"type": "string"},
                        "evidence_ids": {"type": "array", "items": {"type": "string"}}}}


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["name", "dba", "reason"],
          "properties": {"name": FIELD, "dba": FIELD, "reason": {"type": "string"}}}


def build_request(a, ev, groups, endings, effort='medium'):
    acct = {'current_name': txt(a['name']), 'current_dba': txt(a['doing_business_as']) or None,
            'address': ', '.join(x for x in (txt(a['street_address_line_1']), txt(a['city']), txt(a['state']),
                                             txt(a['postal_code'])) if x),
            'phones': txt(a['phone_number']), 'contacts': txt(a['contact_names'])}
    payload = {'account': acct, 'candidate_names': groups, 'legal_endings_found': endings,
               'evidence': [{k: v for k, v in e.items() if not k.startswith('_') and v not in (None, '', False)} for e in ev]}
    return dict(model=os.environ['AZURE_OPENAI_DEPLOYMENT'],
                input=PROMPT.format(payload=json.dumps(payload, indent=1, default=str)), reasoning={'effort': effort},
                text={'format': {'type': 'json_schema', 'name': 'decision', 'schema': SCHEMA, 'strict': True}})


def client():
    return OpenAI(base_url=os.environ['AZURE_OPENAI_ENDPOINT'], api_key=os.environ['AZURE_OPENAI_API_KEY'],
                  max_retries=10)      # the library itself retries 429s a few times with short waits


def with_retry(fn):
    for attempt in range(6):           # longer waits than the library's, for a per-minute token limit that is used up
        try:
            return fn()
        except Exception as ex:
            if '429' not in str(ex) or attempt == 5:
                raise
            time.sleep(20 * (attempt + 1))


def call(cl, req):
    r = with_retry(lambda: cl.responses.create(**req))
    return json.loads(r.output_text), r.usage.input_tokens * LUNA_IN + r.usage.output_tokens * LUNA_OUT

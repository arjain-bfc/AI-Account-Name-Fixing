"""Step 4 (ai): one request per account (prompt + account + evidence), one call, a JSON answer.

  One prompt for every account: the legal NAME and the public-facing DBA, each with its own decision and evidence.
  The AI always gives both; the account's flags (flags.py) decide which are used (finish.py).

  build_request(a, ev, groups, endings)  ->  request dict, saved to disk by the build phase
  call(client, request)                  ->  (answer, cost); waits out Azure's per-minute token limit
"""
import json, os, time

from openai import OpenAI

import sources
from common import txt

LUNA_IN, LUNA_OUT = 0.10 / 1e6, 0.50 / 1e6     # $ per token


EVIDENCE = """Evidence
- strength: how firmly code tied the item to the account (strong, medium or weak); linked_by says how.
- A tie shows an item is connected to the account, not that it is the same company. Related companies (a sister
  company, the owner's other business, another branch) often share a phone, email domain, office or officer.
- Names: store records, Google Maps and the knowledge panel give name_shown; for web pages read page_title and
  snippet (ignore site names like "Yelp" and list pages like "Top 10 ...").
- Kinds: registry = FMCSA or a state licence/registry page (other_names can list the carrier's DBA); self-published =
  the business's own website or social page; listings = Google Maps, Overture, BBB and other directories.
- Store records can carry "detail". FMCSA: the date of the carrier's last filing update and when it first registered
  (a record not updated for many years may show an old name); Overture: the chain brand, if any.
- Own website = the home page of the account's website or email domain, or of a site search found for it; weak when nothing on it matches the account
  (an old, reused or unrelated domain).
- "web page (opened)": a search result whose title is close to the account's name, opened because nothing else tied;
  snippet is the page text around the matched phone, email or address.
- "web page (research)": a page cited by an AI research service; snippet is the page text it quoted, which code
  matched to the account.
- "web page (AI web search)": found by a last-resort AI web search; snippet is the page text it quoted, which code
  matched to the account. A status of dissolved or inactive means that name may be out of date."""

DECISIONS = """Each field gets a decision:
- keep_current: no better value is shown. Give the current value with the formatting rules below applied (formatting
  needs no evidence).
- tidy_up: the same company, its name written better or more fully (spelling, missing words, legal suffix).
- change: a different name.
Any new value must be shown by a strong item or by two independent medium items."""

NAME_RULES = """NAME is the legal name of the business in this account. DBA is the name its customers know it by.
- First decide whether an item is about this business or another company. A shared phone, email, address or officer
  alone often means a related company (a sister company, the owner's other business, another branch). Extra words
  that say what the business does still mean the same business; a different place, person or trade usually does not ("Acme Towing of Ohio" or "John Q. Acme Towing" is not "Acme Towing").
- Same business: write NAME as fully and correctly as the evidence shows it. A fuller name shown with LLC, Inc. or
  similar is the legal name and belongs in NAME. When a registry or its own legal suffix confirms the current name, a
  different or longer public name belongs in DBA. When nothing shows a legal name, NAME is what the business calls
  itself: take a fuller form of the current name when its own website or social page and at least one other source
  show it, without adding a place, branch or slogan. If the sources disagree, keep the current name.
- Initials, a short form, an abbreviation, another spelling or a fuller form of the current name is the same name, not a
  completely different one: the same-business rule above applies, and the two conditions below do not. Initials count when
  they fit the full name and the item is tied to this account ("ABC LLC" and "Allen Brick Contractors LLC").
- A completely different name replaces NAME only when both hold, and nothing shows the current name as a company of its own:
  1. Same business: the evidence shows the current name too, tied to the new one (a registry gives it as the company's
     DBA, or the business's own website or a listing names both). The account's contact owning or working for the
     other company, or a tie through the contact's phone or email, is not enough.
  2. Legal name: it is shown by a state record, federal record or FMCSA record, with or without LLC or Inc. (many legal
     names have neither); or the business's own website, BBB or BuildZoom, or two different other sources, present it as
     the legal name: with LLC, Inc. or similar, or in words such as "X doing business as Y".
  When unsure, keep the current name: a wrong company is worse than an incomplete name. A different public name that
  is not shown to be a legal name belongs in DBA.
- source_kind says how far to trust an item for the legal name. When items of this same business show different legal
  names, prefer in this order: state record, federal record, FMCSA, own website or BBB or BuildZoom, other. Never take the legal
  name from an item marked "not used".
- A record that shows the name without LLC, Inc. or similar does not rule it out: when another item of this business shows the
  same name with one, add it.
- A business can be registered under its owner's name. When a state, federal or FMCSA record gives a person as the legal
  name and the current name as the DBA, the person's name goes in NAME and the business name in DBA. But if any item of
  this business shows the business name with its own LLC, Inc. or similar, that is the legal name, not the person.
  Without such a record, a person's name never replaces a business name.
- Current NAME blank or not a name (an email, web address, number, placeholder): use the best-proven name.
- Current NAME holds both names ("X dba Y"): the legal name goes to NAME, the trading name to DBA; no evidence needed.
- A government body keeps the words in its current name that say which government it is ("City of", "Town of",
  "Village of", "Borough of", "Township of", "County of", "Parish of", "State of", "Commonwealth of", also after the
  place: "... County") and its department, with abbreviations written out ("OH Parks Office" is "Ohio Parks Office").
  Never drop these words, and never add them when the current name does not have them, whatever its website shows. A
  business that only sounds like one ("City of Trees Landscaping") is not a government body.
- Legal suffix (LLC, Inc. ...): add one only if a strong item, a registry record tied to this account, or two
  independent items show it right after this name (legal_suffixes_found lists what code found).
- Wording and spelling: trust the business's own website and social pages first, then listings. A registry proves
  the company and its suffix, not the spelling."""

DBA_RULES = """DBA: the name on the business's signs, website, social pages and Google Maps, not the owner's other business.
- Correct it when the evidence shows it written better, or shows the business now trades under a different name.
- No legal suffix unless the business itself uses one there.
- If the current DBA repeats the current NAME, repeat your NAME, unless the evidence shows a different public name.
- No DBA on the account: give one only when customers know the business by a name that differs from NAME, or when NAME
  changes to another company (then the name it trades under); otherwise leave it empty with keep_current."""

FORMAT = """Formatting - apply it to every value you give, also for keep_current and when there is no evidence:
- Title case, with small words (and, of, the, for, to) in lower case unless they come first. Initials and acronyms stay
  in capitals. Keep the business's own inner capitals and its own "&" or "and".
- Spell out abbreviations of ordinary trade words when the meaning is certain (Svc -> Service, Ctr -> Center,
  Mgmt -> Management, Maint -> Maintenance, Lndscpg -> Landscaping, Const -> Construction).
  Never expand initials, brand words, "Co", "Bros" or a legal suffix.
- Keep unusual spellings, which are often the brand, unless the evidence shows the right one.
- Add a missing possessive apostrophe when the word is clearly a person's first name or nickname, or matches one of the
  account's contacts, or the evidence writes it. "Mikes Towing" -> "Mike's Towing". Not when the
  word is itself a surname or an ordinary word ending in "s": "Williams Towing" stays.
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


def build_payload(a, ev, groups, endings):
    """The account and its evidence, as the AI sees them (saved by build; the prompt is added when the AI step runs)."""
    acct = {'current_name': txt(a['name']), 'current_dba': txt(a['doing_business_as']) or None,
            'address': ', '.join(x for x in (txt(a['street_address_line_1']), txt(a['city']), txt(a['state']),
                                             txt(a['postal_code'])) if x),
            'phones': txt(a['phone_number']), 'contacts': txt(a['contact_names']),
            'emails': ', '.join(dict.fromkeys(x for x in (txt(a['email_address']), txt(a['contact_emails'])) if x)),
            'website': txt(a['company_website'])}
    payload = {'account': acct, 'candidate_names': groups, 'legal_suffixes_found': endings,
               'evidence': [{**{k: v for k, v in e.items() if not k.startswith('_') and v not in (None, '', False)},
                             'source_kind': sources.kind(e)} for e in ev]}
    return payload


def build_request(payload, effort='medium'):
    """The full request: today's prompt with the saved payload."""
    return dict(model=os.environ['AZURE_OPENAI_DEPLOYMENT'],
                input=PROMPT.format(payload=json.dumps(payload, indent=1, default=str)), reasoning={'effort': effort},
                text={'format': {'type': 'json_schema', 'name': 'decision', 'schema': SCHEMA, 'strict': True}})


def client():
    return OpenAI(base_url=os.environ['AZURE_OPENAI_ENDPOINT'], api_key=os.environ['AZURE_OPENAI_API_KEY'],
                  max_retries=10, timeout=180)   # retries 429s with short waits; a call that hangs is dropped after 3 min and retried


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

"""Capitals for accounts named after a person, typed in all capitals or all lower case ('WILLIAM MCMILLAN'). Part of the
'ai' step (run.py). NAME stays the same name (flags.py); only its capitals are fixed. Kept apart from the main prompt
(ai.py), so neither can affect the other.

  needs(a)                      is this such an account? (never booked deals or names already in mixed case)
  capitals(cl, name, contacts)  ->  (name in normal capitals, or None to leave it as it is; cost)

One answer is wrong in about 1 of 50 hard names, at random, so the AI is asked until two answers agree (2 calls for most
names, at most 5). An answer that changes anything but capitals is thrown out: the AI sometimes copies a contact's spelling.
Two things are then certain, so code settles them (settle): the same word on a contact, and a letter on its own.
"""
import json, os, re
from collections import Counter

import ai
from common import txt

MAX_CALLS = 5

PROMPT = """You write one person's name in normal capitals for a CRM. The name was typed in all capitals or all lower case.
- Change only capitals. Keep every letter, space, punctuation mark and the word order exactly as given, even if the name looks misspelled.
- contacts lists the people on the account. First decide which contact, if any, is the same person or family as the name. Use how that contact is capitalized as a guide (McDonald, DeLeon, MacArthur). Ignore contacts who are someone else, placeholders (Unknown, New Owner) and contacts whose own capitals look wrong.
- Never copy a contact's spelling. With no contact to go by, use the usual capitals for that name. Initials and III stay in capitals; Jr and Sr do not. A single letter standing on its own is an initial.

Name and contacts (JSON):
"""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["name", "matching_contact"],
          "properties": {"name": {"type": "string"}, "matching_contact": {"type": "string"}}}


def needs(a):
    return bool(a['name_is_person']) and (a['crm_name'].isupper() or a['crm_name'].islower())


def settle(value, contacts):
    """A contact with the same word (3+ letters) and only its first letter a capital wins over the AI's ('BockenHauer' with
    contact Leisa Bockenhauer). A capital inside a contact's word is only a hint to the AI (McDonald, but also typos:
    'MarLon', 'DelGado'), so it is never copied by code. A letter standing on its own is an initial ('Maria y Lopez' -> 'Maria Y Lopez')."""
    known = {w.lower(): w for w in re.findall(r'[^\W\d_]{3,}', txt(contacts)) if w == w.capitalize()}
    value = re.sub(r'[^\W\d_]{3,}', lambda m: known.get(m.group().lower(), m.group()), value)
    return re.sub(r"(?<![\w'’])[^\W\d_](?![\w'’])", lambda m: m.group().upper(), value)


def capitals(cl, name, contacts):
    payload = {'name': name, 'contacts': [c.strip() for c in txt(contacts).split(',') if c.strip()]}
    req = dict(model=os.environ['AZURE_OPENAI_DEPLOYMENT'], input=PROMPT + json.dumps(payload, ensure_ascii=False),
               reasoning={'effort': 'low'},
               text={'format': {'type': 'json_schema', 'name': 'name', 'schema': SCHEMA, 'strict': True}})
    seen, cost = Counter(), 0.0
    for _ in range(MAX_CALLS):
        answer, c = ai.call(cl, req)
        cost += c
        value = answer['name']
        if value.lower() == name.lower():
            seen[value] += 1
            if seen[value] == 2:
                return settle(value, contacts), cost
    return None, cost

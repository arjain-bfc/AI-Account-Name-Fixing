"""Flags, set in code: for each account, whether the AI's NAME and the AI's DBA are used (written back to the CRM).
The AI always gives both; every rule about which fields are open for update lives here. Accounts with both flags off are skipped (not
matched, searched or sent to the AI).

  NAME is the legal name (the registered company, or the owner for a sole proprietor).
  DBA  is the public-facing name. It is corrected when the CRM has one; a blank one is filled only with a name the
       business's own home page shows (finish.fill_blank_dba).

  use_ai_name  off when: booked (LeasePlus name stands) | NAME is a person's name
  use_ai_dba   off when: booked | the CRM has no DBA (a placeholder such as TBD, N/A or a date counts as no DBA, and is cleared)
  exception: NAME holding "X dba Y" -> both on (the AI splits it into NAME and DBA)

  prepare(accounts) adds:
    crm_name / crm_dba        the CRM values, unchanged (write-back compares against these)
    use_ai_name / use_ai_dba  the flags; hold_note says why a field keeps its CRM value
    name_is_person            NAME is a person's name (searches then use the DBA only)
    fields                    'name+dba', 'name', 'dba' or 'none' - a label for counts
    doing_business_as         working value: a placeholder DBA is blanked, so it is not searched, sent to the AI or kept

  python pipeline/flags.py      rebuilds data/business_words.txt and prints the flag counts for all accounts
"""
import collections, functools, re, sys

import pandas as pd
import probablepeople as pp

from common import txt, DATA
from names import ending_of

WORDS_FILE = DATA / 'business_words.txt'
PLACEHOLDERS = {'na', 'n a', 'none', 'same', 'same as above', 'same as name', 'dba', 'self', 'null', 'tbd', 'unknown',
                'no', 'not applicable', 'x', 'test', 'self employed', 'mr', 'mrs', 'ms'}
# common in public bodies' names, which have no legal suffix, so build_business_words does not learn them
PUBLIC_WORDS = {'department', 'authority', 'association', 'commission', 'division', 'government', 'district'}
DBA_IN_TEXT = re.compile(r'(?<![a-z])(?:d\.?\s*/?\s*b\.?\s*/?\s*a\b\.?|doing business as\b)\s*:?', re.I)


def words(s):
    return re.findall(r'[a-z0-9]+', (s or '').lower().replace('&', ' and '))


# ---------------------------------------------------------------- person names
def build_business_words(names, min_count=20, max_first=0.4):
    """Words common in registered business names (those with a legal suffix) that rarely come first:
    'towing', 'services', 'landscaping' ... but not 'john' or 'smith'. Learnt from our own accounts."""
    seen, first = collections.Counter(), collections.Counter()
    for n in names:
        core, end = ending_of(txt(n))
        t = re.findall(r'[a-z]+', core.lower())
        if end and t:
            seen.update(set(t))
            first[t[0]] += 1
    return sorted(w for w, k in seen.items() if k >= min_count and first[w] / k < max_first)


@functools.lru_cache(None)
def business_words():
    if not WORDS_FILE.exists():
        sys.exit(f'{WORDS_FILE} missing: run python pipeline/flags.py once')
    return frozenset(WORDS_FILE.read_text().split()) | PUBLIC_WORDS


def is_person(name, contacts=''):
    """A person's name, not a business. It must have no legal suffix, no business word and 2+ words, and match one of the
    account's own contacts: all its words in a contact's name, or a contact's name in it plus at most one more word (a
    middle name). A looser tie - one shared word, as in "Ken Kramer" / "Kenneth Kramer" - counts only if the
    probablepeople library also reads it as a person. With no tie to a contact, the library alone is not trusted: on our
    data it calls about 3 in 4 of those businesses ("Know Fear", "Motown Dumpster") people."""
    t = {w for w in words(name) if len(w) > 1}
    if not name or ending_of(name)[1] or len(t) < 2 or any(w in business_words() or w.isdigit() for w in t):
        return False
    people = [{w for w in words(c) if len(w) > 1} for c in re.split(r'[|;,]', contacts or '')]
    people = [p for p in people if p]
    if any(t <= p or (len(p) >= 2 and p <= t and len(t - p) <= 1) for p in people):
        return True
    return any(t & p for p in people) and _library_says_person(name)


@functools.lru_cache(None)
def _library_says_person(name):
    try:
        return pp.tag(name)[1] in ('Person', 'Household')
    except pp.RepeatedLabelError as e:
        labels = [l for _, l in e.parsed_string]
        return not any(l.startswith('Corporation') for l in labels) and any(l.startswith(('GivenName', 'Surname')) for l in labels)


# ---------------------------------------------------------------- routing
def is_placeholder(dba):
    w = ' '.join(words(dba))
    return bool(dba) and (w in PLACEHOLDERS or not re.search(r'[a-z]', w))


def flags(name, dba, booked, contacts=''):
    """(use_ai_name, use_ai_dba, working dba, name_is_person, hold_note)."""
    if booked:
        return False, False, dba, False, 'not changed: booked lease, LeasePlus name and DBA stand'
    notes = []
    if is_placeholder(dba):
        notes.append(f'the CRM DBA is a placeholder, treated as blank: "{dba}"')
        dba = ''
    if DBA_IN_TEXT.search(name or ''):
        return True, True, dba, False, '; '.join(notes)
    if not dba:
        notes.append('the CRM has no DBA: filled only from the business\'s own home page')
    person = is_person(name, contacts)
    if person:
        notes.append("NAME not changed, except capitals: it is a person's name (the search finds the person, not the business)")
    return not person, bool(dba), dba, person, '; '.join(notes)


def prepare(acc):
    acc = acc.copy()
    acc['crm_name'] = acc['name'].map(txt)
    acc['crm_dba'] = acc['doing_business_as'].map(txt)
    f = [flags(n, d, b == '1', c) for n, d, b, c in zip(acc.crm_name, acc.crm_dba, acc.is_booked.map(txt), acc.contact_names.map(txt))]
    acc['use_ai_name'], acc['use_ai_dba'], acc['doing_business_as'], acc['name_is_person'], acc['hold_note'] = map(list, zip(*f))
    acc['fields'] = [{(1, 1): 'name+dba', (1, 0): 'name', (0, 1): 'dba', (0, 0): 'none'}[(n, d)]
                     for n, d in zip(acc.use_ai_name, acc.use_ai_dba)]
    return acc


if __name__ == '__main__':
    acc = pd.read_csv(DATA / 'account_name_fixing_records.csv', dtype=str, keep_default_na=False)
    WORDS_FILE.write_text('\n'.join(build_business_words(acc['name'])))
    business_words.cache_clear()
    print(f'{WORDS_FILE.name}: {len(business_words())} words')
    acc = prepare(acc)
    print('AI values used for:'); print(acc.fields.value_counts().to_string())
    print('\nwhy not changed:'); print(acc.hold_note.str.split('; ').explode().str.replace(r' ".*"$', '', regex=True).value_counts().drop('', errors='ignore').to_string())

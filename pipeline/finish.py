"""Step 5 (finish), code only: re-check the AI's proof for each field and its legal suffix, write names in one form,
and lay out what would be written back to the CRM. Runs on saved AI answers, so a rule can be changed and re-run
without new AI calls.

  finalize(a, ev, endings, answer)  ->  one result row for an account the AI decided
  skipped(a)                        ->  result row for an account with neither field open to change, or no AI answer
  writeback_rows(row)               ->  one row per CRM field: CRM value, new value, write yes/no, evidence

The AI's checked value is kept for both fields (ai_name, ai_dba); new_name / new_dba use it only where the account's
flag allows (flags.py).
"""
import re

from rapidfuzz import fuzz, utils as fuzz_utils

import normalize as N
import match as M
import sources
from common import txt, STRONG, MEDIUM, WEAK
from flags import DBA_IN_TEXT, business_words, is_person, is_placeholder, words
from names import US_ENDINGS, ending_of, fmt_name, legal_suffixes

LEGAL_WORDS = {'llc', 'inc', 'corp', 'ltd', 'lp', 'llp', 'pllc', 'pc'}
LEGAL = re.compile(r'\b(L\.?L\.?C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|L\.?P|L\.?L\.?P|P\.?L\.?L\.?C|P\.?C)\b\.?', re.I)
NOT_A_NAME = re.compile(r'www|\.(com|net|org|us|co)\b', re.I)     # a web address typed as the name


def plain(t):
    return fuzz_utils.default_process(re.sub(r"['’]", '', t or ''))


def flat(t):
    """Plain words, single spaces, '&' as 'and': for whole-word comparison."""
    return ' '.join(plain(str(t or '').replace('&', ' and ')).split())


def on_home_page(value, e):
    """The business's own home page shows this name, word for word: title, site name, legal lines or opening text."""
    texts = (e.get('page_title'), e.get('site_name'), e.get('snippet'), e.get('text_start'), *(e.get('legal_lines') or []))
    return e['source_type'] == 'own website' and bool(flat(value)) and any(f' {flat(value)} ' in f' {flat(t)} ' for t in texts)


# ---------------------------------------------------------------- proof
def name_fields(e):
    return [n for n in [e.get('name_shown')] + re.split(r'\s*\|\s*', re.sub(r'\[[^]]*\]', '', str(e.get('other_names') or ''))) if n]


def shows(value, e):
    """The item shows this name: as a name field, in a page's title or preview, or on the business's own home page."""
    want = N.name_clean(value) or value
    return (any(M.name_sim(N.name_clean(n) or '', want) >= 80 for n in name_fields(e)) or
            bool(e.get('page_title') and fuzz.token_set_ratio(plain(value), plain(f"{e['page_title']} {e.get('snippet', '')}")) >= 90) or
            on_home_page(value, e))


def check(decision, value, ids, ev, current=''):
    """The proof floor for one field, on the items the AI cited: (final decision, note). How much more proof a case
    needs is the AI's judgement (see the prompt); code only enforces the minimum."""
    by = {e['id']: e for e in ev}
    same = lambda t: plain(str(t or '').replace('&', ' and ')).replace(' ', '')
    if decision == 'keep_current' and current and value and same(value) != same(fmt_name(current)):
        decision, ids = 'tidy_up', ids or list(by)      # labeled "keep" but written differently ("KY" spelled out): check it, don't drop it
    cited = [by[i] for i in ids if i in by]
    showing = [e for e in cited if shows(value, e)]
    if decision == 'change':
        if any(e['strength'] == STRONG for e in showing) or \
                len({sources.origin(e) for e in showing if e['strength'] == MEDIUM} - {'unknown site'}) >= 2:
            return 'change', ''
        if not (current and fuzz.token_set_ratio(plain(current), plain(value)) >= 90):
            return 'keep_current', f'change not proven by cited items ({len({sources.origin(e) for e in showing})} sources)'
        # the new value only adds to the current one (legal suffix, missing word): judged as a tidy-up below
    if decision in ('tidy_up', 'change'):
        if any(e['strength'] in (STRONG, MEDIUM) for e in showing):
            return 'tidy_up', 'change not proven; judged as tidy-up' if decision == 'change' else ''
        return 'keep_current', 'tidy-up spelling not shown by a strong/medium item'
    return 'keep_current', ''


def with_ending(name, ev):
    """The strong and medium items that show this whole name with its legal suffix right after it ('Smith Towing | Other
    Company LLC' does not show 'Smith Towing LLC'). '&' or 'and', spacing, and small spelling differences in a name
    field, make no difference."""
    core, end = ending_of(name)
    if not end:
        return []
    forms = {core, core.replace('&', ' and '), re.sub(r'\band\b', '&', core, flags=re.I)}
    found = legal_suffixes({'name': core, 'doing_business_as': ''}, ev, [{'names_seen': sorted(forms)}])
    ids = {i for x in found if x['ending'] == end for i in x['evidence']}
    for e in ev:
        for shown in name_fields(e):
            c, x = ending_of(shown)
            if x == end and e['strength'] in (STRONG, MEDIUM) and M.name_sim(N.name_clean(c) or c.lower(), N.name_clean(core) or core.lower()) >= 90:
                ids.add(e['id'])
    return [e for e in ev if e['id'] in ids]


def ending_shown(name, current, ev):
    """Keep the AI's legal suffix only if a strong or medium item shows this name with it (or it is the current
    name's own suffix); otherwise drop it."""
    core, end = ending_of(name)
    on_file = {'id': 'CRM', 'strength': STRONG, 'source_type': 'CRM', 'name_shown': current}      # 'JM Inc Masonry' holds 'JM Inc'
    if not end or end == ending_of(current)[1] or with_ending(name, [on_file, *ev]):
        return name, None
    return core, f'legal suffix {end} not shown with this name by a strong or medium item: dropped'


def different(old, new):
    """The two names share no telling word (business words such as 'towing' or 'services' do not count), and neither is
    a short form or other spelling of the other ('KER' / 'K.E.R.', 'NVA' / 'Northern Virginia')."""
    skip = business_words() | LEGAL_WORDS | {'the', 'and', 'of'}
    telling = lambda t: [w for w in words(t) if w not in skip]
    a, b = telling(old), telling(new)
    if not (a and b):
        a, b = words(old), words(new)
    x, y = flat(old).replace(' ', ''), flat(new).replace(' ', '')
    if any(fuzz.ratio(p, q) >= 80 for p in a for q in b) or fuzz.ratio(''.join(a), ''.join(b)) >= 80 or \
            any(len(p) > 3 and p in y for p in a) or any(len(q) > 3 and q in x for q in b):
        return False

    def short_for(p, full):                             # the same first letter, and its letters in order
        it = iter(full)
        return 2 <= len(p) <= 4 and p[0] == full[:1] and all(ch in it for ch in p)
    return not (any(short_for(p, y) or short_for(p, ''.join(b)) for p in a) or any(short_for(q, x) or short_for(q, ''.join(a)) for q in b))


def says_dba(legal, public, e):
    """The item says in words that one name does business as the other: 'Smith Holdings dba Oak Street Lawn Care', or
    'Oak Street Lawn Care is a DBA of Smith Holdings'."""
    text = ' ' + flat(' '.join(str(t) for t in (e.get('page_title'), e.get('snippet'), e.get('text_start'), *(e.get('legal_lines') or [])) if t)) + ' '
    x, y = (re.escape(flat(ending_of(n)[0])) for n in (legal, public))
    dba = r'(?:dba|d b a|doing business as)'
    return bool(x and y and re.search(rf' {x} (?:\w+ ){{0,3}}{dba} (?:the )?{y} | {y} (?:\w+ ){{0,3}}{dba} (?:of|for) (?:the )?{x} ', text))


def owner_is_legal(person, current, ev):
    """A business registered under its owner's name: a state, federal or FMCSA record shows the person as the legal name and
    the current name with it, and nothing shows the business with its own legal suffix (LLC, Inc.), which would be the legal name."""
    good = [e for e in ev if e['strength'] in (STRONG, MEDIUM)]
    core, end = ending_of(current)
    own = end or any(with_ending(f'{core} {x}', good) for x in dict.fromkeys(US_ENDINGS.values()))
    return not own and any(sources.kind(e) in ('state record', 'federal record', 'FMCSA') and shows(current, e) and
                           shows(person, {**e, 'other_names': None} if sources.kind(e) == 'FMCSA' else e) for e in good)


OTHER_BUSINESS = 'no strong or medium item shows the current name: may be another company of the contact'
NOT_LEGAL = 'not shown to be a legal name'


def other_company(f, current, ev):
    """What is missing before a completely different name may replace NAME ('' when nothing is): the sources must show
    that both names are the same business, and that the new one is a legal name. The name customers know can still go in DBA."""
    value = f['value']
    if not current or is_placeholder(current) or NOT_A_NAME.search(current) or not different(current, value):
        return ''
    good = [e for e in ev if e['strength'] in (STRONG, MEDIUM)]
    old = [n for n in (current, f.get('current_formatted')) if n]
    if not any(shows(n, e) for n in old for e in good):
        return OTHER_BUSINESS
    new = [e for e in good if shows(value, e)]
    as_legal = with_ending(value, ev) + [e for e in good if any(says_dba(value, n, e) for n in old)]      # LLC, Inc. is one sign, not a must
    if any(sources.kind(e) in ('state record', 'federal record') or
           sources.kind(e) == 'FMCSA' and shows(value, {**e, 'other_names': None}) for e in new):      # other_names: its DBA
        return ''
    if any(sources.kind(e) in ('own website', 'BBB or BuildZoom') for e in as_legal) or \
            len({sources.origin(e) for e in as_legal if sources.kind(e) != 'not used'} - {'unknown site'}) >= 2:
        return ''
    return NOT_LEGAL


# ---------------------------------------------------------------- spelling
def spelled_out(short, full):
    """'Svc' -> 'Service', 'Mgmt' -> 'Management': full is a word common in business names (business_words), starts
    with the same letter, holds all of short's letters in order, and is at least 2 letters longer ('CRW' is not 'Crew')."""
    short, full = short.lower(), full.lower()
    it = iter(full)
    return (full in business_words() and short[0] == full[0] and len(full) >= len(short) + 2
            and all(ch in it for ch in short))


def only_formatted(value, current):
    """True when value is current with only formatting changes: case, spacing, punctuation, and common abbreviations
    spelled out. Any other change of letters is not formatting."""
    toks = lambda t: re.findall(r'[a-z0-9]+', re.sub(r"['’]", '', t.lower()))      # apostrophes: 'Shawns' -> "Shawn's" is formatting
    a, b = toks(value), toks(current)
    if a and ''.join(a) == ''.join(b):       # the same letters and digits, only spacing differs ('FloydFinancingLLC')
        return True
    return bool(a) and len(a) == len(b) and all(x == y or spelled_out(y, x) for x, y in zip(a, b))


def kept(f, current):
    """The value for keep_current: the AI's formatting of the current value (also when a change it proposed was not
    proven), if it only re-formats it."""
    given = [v for v in (f.get('current_formatted'), f['value']) if v and current]
    for v in given:
        if only_formatted(v, current):
            return v
    if current and current.isupper():         # ALL CAPS: words the AI also wrote take its capitals, the rest stay
        cased = {w.lower(): w for v in reversed(given) for w in v.split()}
        return ' '.join(cased.get(w.lower(), w) for w in current.split())
    return current


SHORT_WORDS = {'a', 'an', 'as', 'at', 'be', 'by', 'co', 'do', 'go', 'he', 'in', 'is', 'it', 'me', 'my', 'no', 'of', 'on',
               'or', 'so', 'to', 'up', 'we'}


def initials(w):
    """'RJ', 'DTD', 'BBQ': capital letters that stand for words - two letters that are not a word, or no vowel - and
    not a short form of a common business word."""
    return (w.isalpha() and w.isupper() and 2 <= len(w) <= 4
            and ((len(w) == 2 and w.lower() not in SHORT_WORDS) or not re.search(r'[AEIOUY]', w))
            and not (len(w) >= 3 and any(spelled_out(w, b) for b in business_words())))   # 'SVC', 'MGMT': abbreviations


SHORT_NAMES = {'al', 'bo', 'cy', 'di', 'ed', 'jo', 'lu', 'mo', 'ty', 'vi'}      # two-letter first names


def keep_caps(value, current, contacts=None):
    """Words the CRM wrote with their own capitals keep that styling when the new value has the same word: inner
    capitals (WinterGraceCo, DeSirey, McCabe) and initials (RJ, DTD); every other word keeps the AI's formatting.
    A contact's first name is a name, not initials ('AL SMITH' with contact Al Smith is 'Al Smith')."""
    if not (value and current):
        return value
    first = {c.split()[0].lower() for c in re.split(r'[|;,]', contacts or '') if c.strip()} & SHORT_NAMES
    flat = lambda w: re.sub(r'[^a-z0-9]', '', w.lower())
    styled = {flat(w): w for w in re.findall(r"[\w'&.-]+", current)
              if (re.search(r'[a-z][A-Z]', w) and not w.isupper() or initials(w) and w.lower() not in first)
              and not ending_of('x ' + w)[1]}                                    # never a legal suffix ('LlC')
    def restyle(w):
        c = styled.get(flat(w))
        if c is None or (initials(c) and not w.isalnum()):    # initials: 'Rj' -> 'RJ', but 'R.W.' or 'B&G' stays as given
            return w
        return c
    return ' '.join(map(restyle, value.split())) if styled else value


def split_of_name(a, value):
    """NAME held "X dba Y" and value is one part of it (only its own words, plus a legal suffix)."""
    return bool(DBA_IN_TEXT.search(a['crm_name'])) and bool(value) and set(words(value)) <= set(words(a['crm_name'])) | LEGAL_WORDS


def same_name(x, y):
    return bool(x and y) and ending_of(N.name_clean(x) or x)[0] == ending_of(N.name_clean(y) or y)[0]


# ---------------------------------------------------------------- the two fields
def decide_name(a, ev, f):
    """NAME = the legal name. Returns (value, decision, notes)."""
    current = txt(a['name'])
    split = split_of_name(a, f['value'])
    if split:
        name, final, notes = f['value'], 'tidy_up', ['NAME split from "X dba Y"']
    else:
        final, note = check(f['decision'], f['value'], f['evidence_ids'], ev, current)
        name, notes = (f['value'] if final != 'keep_current' else kept(f, current)), [note] if note else []
    if not split and final != 'keep_current' and current:
        if is_person(name, txt(a['contact_names'])) and not owner_is_legal(f['value'], current, ev):
            name, final = kept(f, current), 'keep_current'
            notes.append(f"legal name shown is a person ({f['value']}): no official record shows it with this business as its DBA, or the business has its own LLC or Inc.")
        elif LEGAL.search(current) and not LEGAL.search(name):
            name, final = kept(f, current), 'keep_current'
            notes.append('new name has no legal suffix: a trading name, not the legal name - NAME kept')
        elif missing := other_company(f, current, ev):
            name, final = kept(f, current), 'keep_current'
            notes.append(f"completely different name ({f['value']}) not used: {missing}")
    legal_part = DBA_IN_TEXT.split(current, maxsplit=1)[0] if split else current    # "X LLC dba Y": X LLC is on file
    name, why = ending_shown(name, legal_part, ev)   # the AI decides the ending; code only checks it is shown
    if why:
        notes.append(why)
    name = keep_caps(fmt_name(name) or current, current, txt(a['contact_names']))
    if final == 'tidy_up' and name == fmt_name(current):
        final = 'keep_current'
    return name, final, notes


def decide_dba(a, ev, f, new_name):
    """DBA = the public-facing name. Returns (value, decision, notes)."""
    current = txt(a['doing_business_as'])
    if not current and split_of_name(a, f['value']):
        dba, final, notes = f['value'], 'tidy_up', ['DBA split from "X dba Y" in NAME']
    else:
        final, note = check(f['decision'], f['value'], f['evidence_ids'], ev, current)
        dba, notes = (f['value'] if final != 'keep_current' else kept(f, current)), [note] if note else []
    if not dba and not current and DBA_IN_TEXT.search(a['crm_name']):
        # the AI's fuller DBA was not proven: fall back to the trading name as typed after "dba" in NAME
        dba = re.sub(r'^[\W_]+|[\W_]+$', '', DBA_IN_TEXT.split(a['crm_name'], maxsplit=1)[1])
        final, notes = 'tidy_up', notes + ['DBA taken as typed after "dba" in NAME']
    dba = re.sub(r'^\s*(?:dba|d/b/a)\b[\s:]*|\s*\b(?:dba|d/b/a)\s*$', '', dba or '', flags=re.I) or None   # stray "dba" word
    dba = fmt_name(dba) or current or None
    if not current and dba and same_name(dba, new_name):
        dba, final = None, 'keep_current'           # only the legal name again (without its legal suffix): not a trade name
    if final == 'tidy_up' and dba == fmt_name(current):
        final = 'keep_current'
    return keep_caps(dba, current, txt(a['contact_names'])), final, notes


def fill_dba(a, row, notes, ans):
    """CRM has no DBA and NAME changes to a different company: write the DBA the AI gave, or else the old CRM name
    (unless that is a web address), so the name the business trades under is not lost."""
    if not (a['use_ai_name'] and not txt(a['doing_business_as']) and row['name_decision'] == 'change'):
        return
    old = txt(a['crm_name'])
    value = row.get('ai_dba') or (None if not old or NOT_A_NAME.search(old) or is_placeholder(old) else fmt_name(kept(ans['name'], old)))
    if value and not same_name(value, row['new_name']):
        row.update(new_dba=ending_of(value)[0], dba_decision='filled')
        notes.append('DBA: the trading name kept, as NAME changes to a different company and the CRM had no DBA')


def fill_blank_dba(a, row, ev, notes):
    """CRM has no DBA: write the AI's DBA only when the business's own home page shows that name and it is more than
    the NAME again (without its legal suffix, or spelled differently)."""
    dba = row.get('ai_dba') if row['ai_dba_check'] != 'keep_current' else None
    if not dba and NOT_LEGAL in ' '.join(notes):      # the new public name, not used for NAME
        dba = fmt_name(row['name_ai_value'])
    if not (a['use_ai_name'] and not txt(a['doing_business_as']) and not row['new_dba'] and dba) or OTHER_BUSINESS in ' '.join(notes):
        return
    dba = ending_of(dba)[0]
    if flat(dba).replace(' ', '') == flat(ending_of(row['new_name'] or '')[0]).replace(' ', ''):
        return
    if any(e['strength'] != WEAK and on_home_page(dba, e) for e in ev):
        row.update(new_dba=dba, dba_decision='filled')
        notes.append("DBA: the CRM had none; the business's own home page shows this name")


# ---------------------------------------------------------------- result rows
def held_name(a):
    """NAME when it is not open to change: as in the CRM, but a person's name takes the AI's capitals (people.py)."""
    name, cased = a['crm_name'] or None, txt(a.get('person_name'))
    return cased if a['name_is_person'] and cased.lower() == a['crm_name'].lower() else name


def base_row(a):
    return {'account_id': a['account_id'], 'fields': a['fields'], 'name_is_person': bool(a['name_is_person']),
            'crm_name': a['crm_name'], 'crm_dba': a['crm_dba'] or None, 'hold_note': a['hold_note'] or None}


def cite(ids, ev):
    by = {e['id']: e for e in ev}
    return ' || '.join(f"{i}: {by[i]['source']} | {by[i].get('record')} | shows '{by[i].get('name_shown') or by[i].get('page_title')}' | {by[i]['strength']}"
                       for i in ids if i in by)


def finalize(a, ev, endings, ans):
    row, notes = base_row(a), []
    for field, crm in (('name', a['crm_name']), ('dba', a['crm_dba'])):
        f = ans[field]
        value, final, more = decide_name(a, ev, f) if field == 'name' else decide_dba(a, ev, f, row['ai_name'])
        notes += [f'{field.upper()}: {n}' for n in more if n]
        row.update({f'ai_{field}': value, f'ai_{field}_check': final})
        if a[f'use_ai_{field}']:
            row.update({f'new_{field}': value, f'{field}_decision': final})
        else:
            held = held_name(a) if field == 'name' else txt(a['doing_business_as']) or None      # a placeholder DBA is cleared
            row.update({f'new_{field}': held, f'{field}_decision': 'not_changed' if held == (crm or None) else 'keep_current' if held else 'cleared'})
        row.update({f'{field}_ai_decision': f['decision'], f'{field}_ai_value': f['value'], f'{field}_from': f['from'],
                    f'{field}_cited': cite(f['evidence_ids'], ev)})
    fill_dba(a, row, notes, ans)
    fill_blank_dba(a, row, ev, notes)
    return {**row, 'check_note': '; '.join(n for n in notes if n), 'reason': ans['reason'],
            'legal_suffixes_found': '; '.join(f"{x['name']} {x['ending']} ({','.join(x['evidence'])})" for x in endings),
            'own_site': '; '.join(f"{e['source']}: {e.get('site_status') or e['strength']}" for e in ev if e['source_type'] == 'own website'),
            'n_evidence': len(ev), 'n_store': sum(e['source_type'] == 'data store' for e in ev),
            'best_strength': min((e['strength'] for e in ev), key=[STRONG, MEDIUM, WEAK].index, default=None)}


def skipped(a, decision='not_changed', reason=None):
    """No AI answer: neither field open to change, or the call failed / has not run. CRM values stay (a person's name gets normal capitals) - except booked deals, which
    take the LeasePlus name and DBA as they are (a blank LeasePlus DBA clears the CRM DBA)."""
    row = {**base_row(a), 'new_name': held_name(a),
           'name_decision': decision if held_name(a) == (a['crm_name'] or None) else 'keep_current',      # capitals fixed
           'new_dba': a['crm_dba'] or None, 'dba_decision': decision, 'reason': reason}
    if decision == 'not_changed' and row['new_dba'] and not txt(a['doing_business_as']):      # a placeholder DBA
        row.update(new_dba=None, dba_decision='cleared')
    if txt(a['is_booked']) == '1':
        row.update(new_name=txt(a['lease_plus_customer_name']) or row['new_name'], name_decision='leaseplus',
                   new_dba=txt(a['lease_plus_doing_business_as']) or None, dba_decision='leaseplus')
    return row


def writeback_rows(row):
    """One row per CRM field: what is there now, what goes there, and why."""
    out = []
    for field, (old, new, dec, cited) in {'name': ('crm_name', 'new_name', 'name_decision', 'name_cited'),
                                          'doing_business_as': ('crm_dba', 'new_dba', 'dba_decision', 'dba_cited')}.items():
        before, after = txt(row.get(old)), txt(row.get(new))
        out.append({'account_id': row['account_id'], 'crm_field': field, 'crm_value': before or None,
                    'new_value': after or None, 'write': after != before,      # a blank new value clears the field (booked deals, placeholder DBAs)
                    'decision': row.get(dec), 'fields': row['fields'], 'evidence': row.get(cited),
                    'note': '; '.join(x for x in (row.get('hold_note'), row.get('check_note')) if x) or None,
                    'reason': row.get('reason')})
    return out

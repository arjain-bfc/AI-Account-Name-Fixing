"""Step 5 (finish), code only: re-check the AI's proof for each field and its legal ending, write names in one form,
and lay out what would be written back to the CRM. Runs on saved AI answers, so a rule can be changed and re-run
without new AI calls.

  finalize(a, ev, endings, answer)  ->  one result row for an account the AI decided
  skipped(a)                        ->  result row for an account with both fields held, or no AI answer
  writeback_rows(row)               ->  one row per CRM field: CRM value, new value, write yes/no, evidence

The AI's checked value is kept for both fields (ai_name, ai_dba); new_name / new_dba use it only where the account's
flag allows (flags.py).
"""
import re

from rapidfuzz import fuzz, utils as fuzz_utils

import normalize as N
import match as M
from common import txt, STRONG, MEDIUM, WEAK
from flags import DBA_IN_TEXT, is_person, words
from names import ending_of, fmt_name

LEGAL_WORDS = {'llc', 'inc', 'corp', 'ltd', 'lp', 'llp', 'pllc', 'pc'}
LEGAL = re.compile(r'\b(L\.?L\.?C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|L\.?P|L\.?L\.?P|P\.?L\.?L\.?C|P\.?C)\b\.?', re.I)
NOT_A_NAME = re.compile(r'www|\.(com|net|org|us|co)\b', re.I)     # a web address typed as the name
# sites that copy another source: they don't count as a second, independent source
COPIES = {'movecars.com': 'FMCSA', 'carrierchk.com': 'FMCSA', 'brokersnapshot.com': 'FMCSA', 'otrucking.com': 'FMCSA',
          'Overture (meta feed)': 'facebook.com'}      # Overture's Meta feed is built from Facebook pages


def plain(t):
    return fuzz_utils.default_process(re.sub(r"['’]", '', t or ''))


def source_key(e):
    s = e['source']
    return 'FMCSA' if 'fmcsa' in s.lower() else COPIES.get(s, s)


# ---------------------------------------------------------------- proof
def check(decision, value, ids, ev, current=''):
    """The proof floor for one field, on the items the AI cited: (final decision, note). How much more proof a case
    needs is the AI's judgement (see the prompt); code only enforces the minimum."""
    by = {e['id']: e for e in ev}
    cited = [by[i] for i in ids if i in by]
    want = N.name_clean(value) or value
    names = lambda e: [e.get('name_shown')] + re.split(r'\s*\|\s*', re.sub(r'\[[^]]*\]', '', str(e.get('other_names') or '')))
    showing = [e for e in cited if
               any(n and M.name_sim(N.name_clean(n) or '', want) >= 80 for n in names(e)) or
               (e.get('page_title') and fuzz.token_set_ratio(plain(value), plain(f"{e['page_title']} {e.get('snippet', '')}")) >= 90)]
    if decision == 'change':
        if any(e['strength'] == STRONG for e in showing) or len({source_key(e) for e in showing if e['strength'] == MEDIUM}) >= 2:
            return 'change', ''
        if not (current and fuzz.token_set_ratio(plain(current), plain(value)) >= 90):
            return 'keep_current', f'change not proven by cited items ({len({source_key(e) for e in showing})} sources)'
        # the new value only adds to the current one (legal ending, missing word): judged as a tidy-up below
    if decision in ('tidy_up', 'change'):
        if any(e['strength'] in (STRONG, MEDIUM) for e in showing):
            return 'tidy_up', 'change not proven; judged as tidy-up' if decision == 'change' else ''
        return 'keep_current', 'tidy-up spelling not shown by a strong/medium item'
    return 'keep_current', ''


def ending_shown(name, current, ev):
    """Keep the AI's legal ending only if a strong or medium item shows this name with it (or it is the current
    name's own ending); otherwise drop it."""
    core, end = ending_of(name)
    if not end or end == ending_of(current)[1]:
        return name, None
    z = lambda t: re.sub(r'[^a-z0-9]', '', str(t).lower().replace('&', 'and').replace('company', 'co'))
    head = z(' '.join(re.findall(r'[\w&]+', core)[:2]))           # first two words of the name
    pat = {'LLC': r'l\.?\s?l\.?\s?c', 'Inc.': r'inc\b|incorporated', 'Corp.': r'corp\b|corporation', 'Ltd.': r'ltd|limited',
           'LP': r'\bl\.?p\b', 'LLP': r'l\.?l\.?p', 'PLLC': r'p\.?l\.?l\.?c', 'PC': r'\bp\.?c\b'}.get(end, re.escape(end.lower()))
    for e in ev:
        if e['strength'] in (STRONG, MEDIUM):
            t = ' '.join(str(e.get(k) or '') for k in ('name_shown', 'other_names', 'page_title', 'snippet', 'legal_lines', 'text_start'))
            if head and head in z(t) and re.search(pat, t, re.I):
                return name, None
    return core, f'legal ending {end} not shown with this name by a strong or medium item: dropped'


# ---------------------------------------------------------------- spelling
def kept(f, current):
    """The value for keep_current: the AI's formatting of the current value (also when a change it proposed was not
    proven), if it only re-formats it."""
    key = lambda t: re.sub(r'[^a-z0-9]', '', (t or '').lower())
    for v in (f.get('current_formatted'), f['value']):
        if v and key(v) == key(current):
            return v
    return current


def keep_caps(value, current):
    """A word the CRM wrote with its own inner capitals (WinterGraceCo, DeSirey, McCabe) keeps that styling when the
    new value has the same word; every other word keeps the AI's formatting."""
    if not (value and current and re.search(r'[a-z][A-Z]', current)):
        return value
    flat = lambda w: re.sub(r'[^a-z0-9]', '', w.lower())
    styled = {flat(w): w for w in re.findall(r"[\w'&.-]+", current)
              if re.search(r'[a-z][A-Z]', w) and not w.isupper() and not ending_of('x ' + w)[1]}   # never a legal ending ('LlC')
    return ' '.join(styled.get(flat(w), w) for w in value.split())


def split_of_name(a, value):
    """NAME held "X dba Y" and value is one part of it (only its own words, plus a legal ending)."""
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
        if is_person(name, txt(a['contact_names'])):
            name, final = current, 'keep_current'
            notes.append(f"legal name shown is a person ({f['value']}): business name kept")
        elif LEGAL.search(current) and not LEGAL.search(name):
            name, final = current, 'keep_current'
            notes.append('new name has no legal ending: a trading name, not the legal name - NAME kept')
    legal_part = DBA_IN_TEXT.split(current, maxsplit=1)[0] if split else current    # "X LLC dba Y": X LLC is on file
    name, why = ending_shown(name, legal_part, ev)   # the AI decides the ending; code only checks it is shown
    if why:
        notes.append(why)
    name = keep_caps(fmt_name(name) or current, current)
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
        dba, final = None, 'keep_current'           # only the legal name again (without its ending): not a trade name
    if final == 'tidy_up' and dba == fmt_name(current):
        final = 'keep_current'
    return keep_caps(dba, current), final, notes


def fill_dba(a, row, notes, ans):
    """CRM has no DBA and NAME changes to a different company: write the DBA the AI gave, or else the old CRM name
    (unless that is a web address), so the name the business trades under is not lost."""
    if not (a['use_ai_name'] and not txt(a['crm_dba']) and row['name_decision'] == 'change'):
        return
    old = txt(a['crm_name'])
    value = row.get('ai_dba') or (None if not old or NOT_A_NAME.search(old) else fmt_name(kept(ans['name'], old)))
    if value:
        row.update(new_dba=ending_of(value)[0], dba_decision='filled')
        notes.append('DBA: the trading name kept, as NAME changes to a different company and the CRM had no DBA')


# ---------------------------------------------------------------- result rows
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
            row.update({f'new_{field}': crm or None, f'{field}_decision': 'held'})
        row.update({f'{field}_ai_decision': f['decision'], f'{field}_ai_value': f['value'], f'{field}_from': f['from'],
                    f'{field}_cited': cite(f['evidence_ids'], ev)})
    fill_dba(a, row, notes, ans)
    return {**row, 'check_note': '; '.join(n for n in notes if n), 'reason': ans['reason'],
            'legal_endings_found': '; '.join(f"{x['name']} {x['ending']} ({','.join(x['evidence'])})" for x in endings),
            'own_site': '; '.join(f"{e['source']}: {e.get('site_status') or e['strength']}" for e in ev if e['source_type'] == 'own website'),
            'n_evidence': len(ev), 'n_store': sum(e['source_type'] == 'data store' for e in ev),
            'best_strength': min((e['strength'] for e in ev), key=[STRONG, MEDIUM, WEAK].index, default=None)}


def skipped(a, decision='held', reason=None):
    """No AI answer: both fields held, or the call failed / has not run. CRM values stay - except booked deals, which
    take the LeasePlus name and DBA as they are (a blank LeasePlus DBA clears the CRM DBA)."""
    row = {**base_row(a), 'new_name': a['crm_name'] or None, 'name_decision': decision,
           'new_dba': a['crm_dba'] or None, 'dba_decision': decision, 'reason': reason}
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
                    'new_value': after or None, 'write': after != before,      # a blank new value clears the field (booked deals only)
                    'decision': row.get(dec), 'fields': row['fields'], 'evidence': row.get(cited),
                    'note': '; '.join(x for x in (row.get('hold_note'), row.get('check_note')) if x) or None,
                    'reason': row.get('reason')})
    return out

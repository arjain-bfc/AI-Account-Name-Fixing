"""Business-name spelling done in code, so the same answer is written the same way every run.

  ending_of / fmt_name   split off and write the legal suffix in one form (cleanco, US suffixes only; "Co"/"Company"
                         stay part of the name): "Topp Home, L.L.C." -> "Topp Home LLC"
  legal_suffixes         legal suffixes shown right after one of the account's names in strongly/medium-tied items
"""
import re

from cleanco.clean import custom_basename, prepare_default_terms

from common import txt, STRONG, MEDIUM


US_ENDINGS = {'llc': 'LLC', 'inc': 'Inc.', 'incorporated': 'Inc.', 'corp': 'Corp.', 'corporation': 'Corp.', 'ltd': 'Ltd.',
              'limited': 'Ltd.', 'lp': 'LP', 'llp': 'LLP', 'pllc': 'PLLC', 'pc': 'PC'}
# legal suffixes written out (or spaced), and their short form
LONG_ENDINGS = [(r'professional (?:limited|ltd\.?) liability (?:company|co)', 'PLLC'),
                (r'(?:limited|ltd\.?) liability (?:company|co)|l l c', 'LLC'),
                (r'(?:limited|ltd\.?) liability partnership', 'LLP'),
                (r'(?:limited|ltd\.?) partnership', 'LP'), (r'incorp', 'Inc')]
LONG_RX = [(re.compile(rf'(?<=[\w)])[\s,]+(?:{rx})\.?$', re.I), ' ' + short) for rx, short in LONG_ENDINGS]
TERMS = [t for t in prepare_default_terms() if ' '.join(t[1]) in US_ENDINGS]     # "Co"/"Company" left out: usually part of the name
END_RX = r'((?:Professional )?(?:Limited|Ltd\.?) Liability (?:Company|Co|Partnership)|(?:Limited|Ltd\.?) Partnership|L\.?\s?L\.?\s?C|Inc(?:orporated)?|Corp(?:oration)?|Ltd|Limited|L\.?\s?L\.?\s?P|L\.?\s?P|P\.?\s?L\.?\s?L\.?\s?C|P\.?\s?C)\.?(?![A-Za-z0-9])'
NOT_NAME_START = {'dba', 'welcome', 'contact', 'about', 'copyright', 'by', 'at', 'from', 'the', 'to', 'of', 'call', 'email', 'meet',
                  'home', 'visit', 'with', 'and', 'for', 'is', 'are', 'all', 'rights', 'reserved', 'site', 'menu'}


def ending_of(name):
    """(core name, canonical legal suffix or '') - cleanco strips the US endings; 'Co'/'Company' stay in the name."""
    name = ' '.join((name or '').split())
    for rx, short in LONG_RX:
        name = rx.sub(short, name)
    core = custom_basename(name, TERMS).strip(' ,.-') if name else ''
    if core.count('(') > core.count(')'):            # cleanco drops the ')' before a legal suffix: 'X (J.O.S) LLC'
        core += ')'
    tail = re.sub(r'[^a-z]', '', name[len(core):].lower()) if core and name.lower().startswith(core.lower()) else ''
    return (core or name), US_ENDINGS.get(tail, '')


def fmt_name(name):
    """Same spelling every time: single spaces, legal suffix in one form, no comma before it."""
    if not name:
        return name
    name = re.sub(r'(?<=\S) And (?=\S)', ' and ', name)          # 'Towing And Recovery' -> 'Towing and Recovery'
    name = re.sub(r'\s+&(?=\S)|(?<=\S)&\s+', ' & ', name)      # a space on one side only: 'Plasma &Fabrication'; 'B&G' stays
    core, end = ending_of(name)
    return f'{core} {end}'.strip() if end else ' '.join(name.split()).strip(' ,')


def legal_suffixes(a, ev, groups):
    """Legal suffixes shown right after one of the account's names (current, DBA or a candidate) in items tied by a
    strong or medium link. The whole name must come right before the suffix, so 'Topp Home Window & Door, LLC' does
    not give 'Topp Home' an LLC. Returns [{name, ending, evidence, sources}]."""
    bases = {}
    for n in [txt(a['name']), txt(a['doing_business_as'])] + [x for g in groups for x in g['names_seen']]:
        core = ending_of(n)[0]
        toks = re.findall(r'[a-z0-9]+', core.lower())
        if toks and len(''.join(toks)) >= 3:
            bases.setdefault(' '.join(toks), core)
    found = {}
    for e in ev:
        if e['strength'] not in (STRONG, MEDIUM):
            continue
        texts = [e.get('name_shown'), e.get('other_names'), e.get('page_title'), e.get('snippet'), e.get('detail'),
                 e.get('site_name'), e.get('text_start'), *(e.get('legal_lines') or [])]
        blob = ' \n '.join(str(t) for t in texts if t and not (isinstance(t, float)))
        for key, core in bases.items():
            rx = re.compile(r'(?<![A-Za-z0-9&])' + r'[\W_]*'.join(key.replace(' ', '')) + r'[\s,.\-_]*' + END_RX, re.I)     # spacing and punctuation may differ
            for m in rx.finditer(blob):
                before = re.search(r"([A-Za-z][\w'&]*)([^\w'&]*)$", blob[:m.start()][-40:])
                if before and before[1][0].isupper() and before[1].lower() not in NOT_NAME_START and \
                        (re.fullmatch(r'[\s\-&]*', before[2]) and ' - ' not in before[2] and '\n' not in before[2] or
                         len(before[1]) <= 2 and before[2] == '. '):                     # 'St. '
                    continue                     # a capitalised word right before: a longer, different name
                end = ending_of('x ' + m.group(1))[1]
                if end:
                    f = found.setdefault((key, end), {'name': core, 'ending': end, 'evidence': [], 'sources': []})
                    if e['id'] not in f['evidence']:
                        f['evidence'].append(e['id'])
                        f['sources'].append('registry' if e.get('registry') else 'own website' if e['source_type'] == 'own website'
                                            else 'self-published' if e.get('self_published') else 'listing')
    return list(found.values())

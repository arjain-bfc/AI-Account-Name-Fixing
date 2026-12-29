"""Step 3 (build): the evidence for one account, each item tied to the account.

  store     FMCSA + Overture records the matcher tied to the account (match.py)
  search    Google results (search.py)
  own site  the home page of the account's website or email domain (websites.py)
  match     an item counts only when a phone, email, website domain or address in it matches either
              - the account's own CRM value (crm_value = True), or
              - a value on an FMCSA/Overture record already matched to the account (crm_value = False), e.g. a Google
                Maps listing with the phone shown on FMCSA record E2. Only for Google and web results, never for
                the own-website check: that check tests whether the CRM website is really this business, and the
                record's values can come from that same website (a wrong CRM website would then confirm itself).
            Values are cleaned with normalize.py on both sides. A value used by many unrelated businesses (keys_shared:
            gmail.com, a registered-agent or City Hall address ...) is flagged used_by_many_businesses.
            Each item keeps its matches as fields in '_matches' (what, value, matched_against, crm_value,
            used_by_many_businesses) and as a sentence in 'linked_by', made from those fields; the AI sees the sentence.
  strength  strong = phone / email / own domain matching a CRM value; medium = address matching a CRM value, or any
            match via a record (it rests on the record's match to the account, so it is never strong);
            weak = only values used by many businesses, or the name alone
            one step up: medium by the account's own address, and the company's name carries a contact's surname -> strong

Every item gets an ID (E1, E2 ...); the names shown are grouped into candidates (C1, C2 ...).
"""
import re

import pandas as pd
from rapidfuzz import fuzz

import normalize as N
import match as M
from common import txt, STRONG, MEDIUM, WEAK
from flags import business_words
from names import ending_of

STORE_SOURCES = {'FMCSA', 'Overture'}
OWN_DOMAIN_MAX = 1000


WHAT = {'phone': 'phone', 'email': 'email', 'domain': 'website domain', 'addr': 'address', 'person': 'contact',
        'ein': 'tax ID'}


def match(what, value, against, crm_value, many=False):
    """One match, as fields."""
    return {'what': what, 'value': value, 'matched_against': against, 'crm_value': crm_value,
            'used_by_many_businesses': many}


def describe(matches):
    """The fields as one plain sentence, for the AI and for people reading the evidence."""
    out = []
    for m in matches:
        w = WHAT.get(m['what'], m['what'])
        out.append(f"{w} {m['value']} matches the account's {m['matched_against']}" if m['crm_value'] else
                   f"{w} {m['value']} matches the {w} on {m['matched_against']} (not the account's own value)")
        if m['used_by_many_businesses']:
            out[-1] += ' - used by many businesses'
    return '; '.join(out)


class Known:
    """The account's own CRM keys (by) and the keys of store records matched to it (via): key -> (matched_against, crm_value)."""
    def __init__(self, a, store_ev, rec_keys, shared_n, crowded=False):
        """rec_keys and shared_n come from lookup_keys (one query for all accounts)."""
        self.by = {t: {} for t in ('phone', 'email', 'domain', 'addr')}     # key -> where we know it from
        self.via = {t: {} for t in self.by}
        ak = M.account_keys(pd.DataFrame([a]))
        for r in ak.itertuples():
            if r.key_type in self.by:
                self.by[r.key_type].setdefault(r.key, (r.our_field, True))
        for e in store_ev:
            if e['strength'] in (STRONG, MEDIUM):
                for t, k in rec_keys.get((e['_source'], e['_rec_id']), []):
                    if k not in self.by[t]:
                        self.via[t].setdefault(k, (f"{e['source']} record {e['id']}", False))
        # The account's OWN domain (its email or website) is proof the page or listing belongs to the same organisation,
        # even when the store shows several listings on it (city departments, franchise locations). Only domains used
        # by huge numbers of businesses (gmail.com, facebook.com: 1,000+) stay 'shared'. The name decides the rest.
        self.many = {(t, k) for t, d in self.by.items() for k in d if (t, k) in shared_n
                     and not (t == 'domain' and shared_n[(t, k)] <= OWN_DOMAIN_MAX)}
        self.many |= {(t, k) for t, d in self.via.items() for k in d if (t, k) in shared_n}
        if crowded:     # several businesses at the account address: an address-only web hit is not enough
            self.many |= {('addr', k) for k in self.by['addr']}

    def own_domains(self):
        """The account's own website/email domains that aren't mass domains (gmail.com etc.)."""
        return {k for k in self.by['domain'] if ('domain', k) not in self.many}

    def houses(self):
        """The house numbers of the account's addresses (and of its matched records' addresses)."""
        return {k.split()[0] for k in list(self.by['addr']) + list(self.via['addr'])}

    def link(self, found):
        """The matches (fields) for every found key we know."""
        out = []
        for t, ks in found.items():
            for k in sorted(ks):
                hit = self.by[t].get(k) or self.via[t].get(k)
                if hit:
                    out.append(match(t, k, hit[0], hit[1], (t, k) in self.many))
        return out


def lookup_keys(con, accounts, store_evs):
    """One query each, for all accounts: the keys of every store record linked to them, and which keys are shared."""
    recs = pd.DataFrame({(e['_source'], e['_rec_id']) for ev in store_evs for e in ev if e['strength'] in (STRONG, MEDIUM)},
                        columns=['source', 'rec_id'])
    rec_keys = {}
    if len(recs):
        con.register('qr', recs)
        for src, rid, t, k in con.execute("SELECT source, rec_id, key_type, key FROM k JOIN qr USING (source, rec_id) "
                                          "WHERE key_type IN ('phone','email','domain','addr') ORDER BY 1, 2, 3, 4").fetchall():
            rec_keys.setdefault((src, rid), []).append((t, k))
    keys = {(r.key_type, r.key) for r in M.account_keys(accounts).itertuples()} | {x for v in rec_keys.values() for x in v}
    shared_n = {}
    if keys:
        con.register('qk', pd.DataFrame(sorted(keys), columns=['key_type', 'key']))
        shared_n = {(t, k): n for t, k, n in con.execute(
            "SELECT key_type, key, n_businesses FROM qk JOIN keys_shared USING (key_type, key)").fetchall()}
    return rec_keys, shared_n


def tied(ev):
    """Something ties the account: a strong or medium item."""
    return any(e['strength'] in (STRONG, MEDIUM) for e in ev)


def strength(matches):
    real = [m for m in matches if not m['used_by_many_businesses']]
    if any(m['crm_value'] and m['what'] in ('phone', 'email', 'domain') for m in real):
        return STRONG
    if real:
        return MEDIUM
    if len({m['what'] for m in matches}) >= 2:      # two different common values together (address + domain) - rare by chance
        return MEDIUM
    return WEAK if matches else None


def crowded_address(out):
    """True when store records tied by address show 2+ different businesses (strip mall, office park, shared yard):
    the address then does not tell which of them the account is."""
    names = [N.name_clean(r.record_name) or '' for r in out.dropna(subset=['source']).itertuples()
             if r.source in STORE_SOURCES and 'addr' in str(r.matched_on)]
    groups = []
    for n in names:
        if not any(M.name_sim(n, g) >= 80 for g in groups):
            groups.append(n)
    return len(groups) >= 2


def store_matches(r):
    """The record's matches from match.py (missing in stores built before 17 Dec 2026)."""
    ms = getattr(r, 'matches', None)
    return [] if ms is None or isinstance(ms, float) else list(ms)


def store_evidence(out, crowded=False):
    ev = []
    for r in out.dropna(subset=['source']).itertuples():
        if r.source not in STORE_SOURCES:
            continue
        if str(r.status).lower() in ('inactive', 'permanently_closed'):
            continue          # inactive FMCSA registration / closed Overture listing: the name can be out of date (Gulfsouth)
        matched = [m for m in str(r.matched_on).split(', ') if m and m != 'name']
        st = (STRONG if any(m in ('phone', 'email', 'domain', 'ein') for m in matched)
              else MEDIUM if any(m == 'addr' for m in matched) else WEAK)      # 'person' = surname + initial: weak alone
        if st == MEDIUM and crowded and 'person' not in matched:
            st = WEAK                                                         # address alone, several businesses there
        if st == WEAK and r.name_sim < M.NAME_STRONG:
            continue
        src = 'FMCSA' if r.source == 'FMCSA' else 'Overture (' + str(r.reference).split('|')[0].replace('feed:', '').strip() + ' feed)'
        ev.append({'source_type': 'data store', 'source': src, 'record': str(r.reference).split('|')[0].strip() if r.source == 'FMCSA'
                   else f'Overture place {r.rec_id}', 'name_shown': r.record_name, 'other_names': r.all_names,
                   'address': r.record_address, 'status': None if pd.isna(r.status) else r.status,
                   'detail': getattr(r, 'detail', None) if isinstance(getattr(r, 'detail', None), str) and r.detail else None,
                   'linked_by': (r.evidence if isinstance(r.evidence, str) else 'name similarity only, nearby')
                                + (' (address shared by several businesses)' if crowded and 'addr' in matched else ''),
                   'strength': st, 'registry': r.source == 'FMCSA', 'self_published': False,
                   '_matches': [match(m['what'], m['value'], m['matched_against'], True, crowded and m['what'] == 'addr')
                                for m in store_matches(r)],
                   '_source': r.source, '_rec_id': r.rec_id})
    return ev


def site_evidence(a, known, pages, found=None):
    """One item per own-domain home page. Tied by the account's own website/email domain; strong only when something
    on the page also matches the account (phone, email, ZIP, name, or a domain that spells the name), else weak.
    found = {domain: how search found it} for sites that are not on the account (search.found_sites): the page itself must
    then match: strong with the account's phone or email on it, medium with its ZIP or name, else weak."""
    ev = []
    names = [n for n in (txt(a['name']), txt(a['doing_business_as'])) if n]
    for d, p in pages.items():
        m = [] if found else [match('domain', d, known.by['domain'].get(d, ('website',))[0], True)]
        tie = found[d] if found else describe(m)
        if found and 'error' in p:
            continue
        if 'error' in p:
            ev.append({'source_type': 'own website', 'source': d, 'record': f'https://{d}/', 'site_status': p['error'],
                       'linked_by': describe(m), 'strength': WEAK, 'registry': False, 'self_published': True,
                       '_matches': m})
            continue
        why = []
        if {N.phone(x) for x in p['phones']} & set(known.by['phone']):
            why.append('same phone')
        if {N.email(x) for x in p['emails']} & set(known.by['email']):
            why.append('same email')
        if N.zip5(a['postal_code']) and N.zip5(a['postal_code']) in p['zips']:
            why.append('same ZIP')
        shown = [p['title'], p['site_name'], *p['structured_names'], *p['copyright']]
        if any(fuzz.token_set_ratio(N.name_clean(n) or '', N.name_clean(s) or '') >= 85 for n in names for s in shown if s):
            why.append('page shows the account name')
        label = re.sub(r'[^a-z0-9]', '', d.split('.')[0])
        if not found and label and any(fuzz.partial_ratio(label, re.sub(r'[^a-z0-9]', '', n.lower())) >= 85 for n in names if len(label) >= 4):
            why.append('domain spells the account name')
        moved = p['final_host'] and p['final_host'] != d and not p['final_host'].endswith('.' + d)
        ev.append({'source_type': 'own website', 'source': d, 'record': p['url'],
                   'page_title': p['title'], 'site_name': p['site_name'],
                   'snippet': ' | '.join([*p['structured_names'], *p['copyright'], *p['social_links']])[:400],
                   'legal_lines': p['legal_lines'][:8], 'text_start': p['text_start'],
                   'linked_by': tie + (f'; redirects to {p["final_host"]}' if moved else '')
                                + ('; ' + ', '.join(why) if why else '; nothing on the page matches the account'),
                   'strength': (WEAK if not why else STRONG if not found or {'same phone', 'same email'} & set(why) else MEDIUM),
                   'registry': False, 'self_published': True, '_matches': m, '_page': p})
    return ev


def surnames(contacts):
    out = set()
    for c in re.split(r'[|;,]', contacts or ''):
        w = [x for x in re.findall(r'[a-z]+', c.lower().replace("'", '')) if len(x) > 1 and x not in ('jr', 'sr', 'ii', 'iii')]
        if len(w) >= 2 and len(w[-1]) >= 3 and w[-1] not in business_words():
            out.add(w[-1])
    return out


def surname_clue(a, ev):
    """Address + a contact's surname in the company's name are two separate clues ('Schneider Property Management LLC' at
    the address of contact Austin Schneider): such a medium item becomes strong. Not for addresses shared by many."""
    people = surnames(txt(a['contact_names']))
    for e in ev:
        if e['strength'] != MEDIUM or not any(m['what'] == 'addr' and m['crm_value'] and not m['used_by_many_businesses']
                                              for m in e.get('_matches') or []):
            continue
        name = e.get('name_shown') or re.split(r'\s[|–—-]\s', e.get('page_title') or '')[0]
        words = {re.sub(r"'s?$", '', w).replace("'", '') for w in re.findall(r"[a-z']+", name.lower())}
        hit = {p for p in people if p in words or p + 's' in words}
        if hit and (ending_of(name)[1] or (words - hit) & business_words()):
            e['strength'] = STRONG
            e['linked_by'] += f"; the name also carries the surname of the account's contact ({', '.join(sorted(hit))})"


def group_names(ev):
    groups = []
    for e in ev:
        if not e.get('name_shown'):
            continue
        c = N.name_clean(e['name_shown']) or e['name_shown'].upper()
        for g in groups:
            if max(fuzz.token_sort_ratio(c, x) for x in g['keys']) >= 85:
                g['keys'].add(c); g['ids'].append(e['id']); g['names'].add(e['name_shown']); break
        else:
            groups.append({'keys': {c}, 'ids': [e['id']], 'names': {e['name_shown']}})
    return [{'id': f'C{n}', 'names_seen': sorted(g['names']), 'evidence': g['ids']} for n, g in enumerate(groups, 1)]

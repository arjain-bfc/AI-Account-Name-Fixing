"""Step 3 (build): the evidence for one account, each item tied to the account.

  store     FMCSA + Overture records the matcher tied to the account (match.py)
  search    Google results (search.py)
  own site  the home page of the account's website or email domain (websites.py)
  tie       an item counts only when a phone, email, website domain or address in it matches either
              - the account's own value (a direct link), or
              - a value on an FMCSA/Overture record already linked to the account (an indirect link), e.g. a Google
                Maps listing with the phone shown on the FMCSA record E2. Only for Google and web results, never for
                the own-website check: that check tests whether the CRM website is really this business, and the
                record's values can come from that same website (a wrong CRM website would then confirm itself).
            Values are cleaned with normalize.py on both sides. Keys shared by many businesses
            (keys_shared: gmail.com, City Hall addresses ...) only count as 'shared'.
  strength  strong = direct phone / email / own domain; medium = direct address, or any indirect link (it rests on
            the record's link to the account, so it is never strong); weak = shared value or name only

Every item gets an ID (E1, E2 ...); the names shown are grouped into candidates (C1, C2 ...).
"""
import re

import pandas as pd
from rapidfuzz import fuzz

import normalize as N
import match as M
from common import txt, STRONG, MEDIUM, WEAK

STORE_SOURCES = {'FMCSA', 'Overture'}
OWN_DOMAIN_MAX = 1000


class Known:
    """The account's own keys (by: direct links) and the keys of store records linked to it (via: indirect links)."""
    def __init__(self, a, store_ev, rec_keys, shared_n, crowded=False):
        """rec_keys and shared_n come from lookup_keys (one query for all accounts)."""
        self.by = {t: {} for t in ('phone', 'email', 'domain', 'addr')}     # key -> where we know it from
        self.via = {t: {} for t in self.by}
        ak = M.account_keys(pd.DataFrame([a]))
        for r in ak.itertuples():
            if r.key_type in self.by:
                self.by[r.key_type].setdefault(r.key, f'account {r.our_field}')
        for e in store_ev:
            if e['strength'] in (STRONG, MEDIUM):
                for t, k in rec_keys.get((e['_source'], e['_rec_id']), []):
                    if k not in self.by[t]:
                        self.via[t].setdefault(k, f"{t} on record {e['id']} ({e['source']}) - indirect link")
        # The account's OWN domain (its email or website) is proof the page or listing belongs to the same organisation,
        # even when the store shows several listings on it (city departments, franchise locations). Only domains used
        # by huge numbers of businesses (gmail.com, facebook.com: 1,000+) stay 'shared'. The name decides the rest.
        self.shared = {(t, k) for t, d in self.by.items() for k in d if (t, k) in shared_n
                       and not (t == 'domain' and d[k].startswith('account') and shared_n[(t, k)] <= OWN_DOMAIN_MAX)}
        self.shared |= {(t, k) for t, d in self.via.items() for k in d if (t, k) in shared_n}
        if crowded:     # several businesses at the account address: an address-only web hit is not enough
            self.shared |= {('addr', k) for k in self.by['addr']}

    def own_domains(self):
        """The account's own website/email domains that aren't mass domains (gmail.com etc.)."""
        return {k for k, src in self.by['domain'].items() if src.startswith('account') and ('domain', k) not in self.shared}

    def link(self, found):
        """[(what, value, where-from, shared?)] for every found key we know."""
        out = []
        for t, ks in found.items():
            for k in sorted(ks):
                src = self.by[t].get(k) or self.via[t].get(k)
                if src:
                    out.append((t, k, src, (t, k) in self.shared))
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


def strength(links):
    real = [l for l in links if not l[3]]
    direct = [l for l in real if l[2].startswith('account')]
    if any(t in ('phone', 'email', 'domain') for t, *_ in direct):
        return STRONG
    if real:
        return MEDIUM
    if len({t for t, *_ in links}) >= 2:      # two different shared values together (address + domain) - rare by chance
        return MEDIUM
    return WEAK if links else None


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
                   '_source': r.source, '_rec_id': r.rec_id})
    return ev


def site_evidence(a, known, pages):
    """One item per own-domain home page. Tied by the account's own website/email domain; strong only when something
    on the page also matches the account (phone, email, ZIP, name, or a domain that spells the name), else weak."""
    ev = []
    names = [n for n in (txt(a['name']), txt(a['doing_business_as'])) if n]
    for d, p in pages.items():
        src = known.by['domain'].get(d, 'account')
        if 'error' in p:
            ev.append({'source_type': 'own website', 'source': d, 'record': f'https://{d}/', 'site_status': p['error'],
                       'linked_by': f'domain {d} = {src}', 'strength': WEAK, 'registry': False, 'self_published': True})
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
        if label and any(fuzz.partial_ratio(label, re.sub(r'[^a-z0-9]', '', n.lower())) >= 85 for n in names if len(label) >= 4):
            why.append('domain spells the account name')
        moved = p['final_host'] and p['final_host'] != d and not p['final_host'].endswith('.' + d)
        ev.append({'source_type': 'own website', 'source': d, 'record': p['url'],
                   'page_title': p['title'], 'site_name': p['site_name'],
                   'snippet': ' | '.join([*p['structured_names'], *p['copyright'], *p['social_links']])[:400],
                   'legal_lines': p['legal_lines'][:8], 'text_start': p['text_start'],
                   'linked_by': f'domain {d} = {src}' + (f'; redirects to {p["final_host"]}' if moved else '')
                                + ('; ' + ', '.join(why) if why else '; nothing on the page matches the account'),
                   'strength': STRONG if why else WEAK, 'registry': False, 'self_published': True,
                   '_page': p})
    return ev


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

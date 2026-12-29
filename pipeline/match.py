"""Step 1 (store): find the FMCSA and Overture records that belong to each account.

For every account:
  1. exact keys    phone, email, website/email domain, address, contact person, tax ID -> source records with the
                   same key (keys shared by too many different businesses are ignored, see build_store.py)
  2. nearby names  records within 30 km sharing a rare-ish word with our name or DBA
  3. name score    rapidfuzz token_sort_ratio (0-100, whole names, word order ignored) between our name/DBA and
                   every name the record carries (best pair)
  4. points        ein 5, phone 4, email 4, domain 3, address 2, person 1, name >= 90: 3, name >= 75: 1.5
                   -> top 5 records per account
"""
import time

import pandas as pd
from rapidfuzz import fuzz

import normalize as N
from common import connect, DATA

POINTS = {'ein': 5, 'phone': 4, 'email': 4, 'domain': 3, 'addr': 2, 'person': 1}   # person = last name + initial: weak alone
NAME_STRONG, NAME_WEAK = 90, 75
MAX_WORD_DF = 200_000          # words in more records than this ('SERVICE', 'JOHN') are not used to find candidates
NAME_CANDIDATES = 40           # nearby-name candidates kept per account before scoring
T0 = time.time()


def say(m):
    print(f'{time.time() - T0:6.0f}s  {m}', flush=True)


def name_sim(a, b):
    """0-100: whole-name similarity, word order ignored; also compared with spaces removed ('LAWNCARE' = 'LAWN CARE')."""
    if not (isinstance(a, str) and isinstance(b, str) and a and b):
        return 0
    return max(fuzz.token_sort_ratio(a, b), fuzz.ratio(a.replace(' ', ''), b.replace(' ', '')))


def split(v, sep=','):
    return [x.strip() for x in str(v).split(sep) if x and x.strip() and x.strip().lower() != 'nan'] if pd.notna(v) else []


def account_keys(acc):
    rows = []
    for a in acc.itertuples():
        def add(kt, key, field, value):
            for kk in (key or '').split('|'):
                if kk:
                    rows.append((a.account_id, kt, kk, field, value))
        # a contact's own phone or email is labelled as such: it can also lead to the contact's other businesses
        for p, own in [(a.phone_number, '')] + [(x, 'contact ') for x in split(a.contact_phones)]:
            if pd.notna(p):
                add('phone', N.phone(p), own + 'phone', p)
        for e, own in [(a.email_address, '')] + [(x, 'contact ') for x in split(a.contact_emails)]:
            if pd.notna(e):
                add('email', N.email(e), own + 'email', e)
                add('domain', N.domain(e), own + 'email domain', e)
        if pd.notna(a.company_website):
            add('domain', N.domain(a.company_website), 'website', a.company_website)
        if pd.notna(a.street_address_line_1):
            add('addr', N.addr(a.street_address_line_1, a.postal_code), 'address',
                f'{a.street_address_line_1}, {a.city} {a.postal_code}')
        for c in split(a.contact_names, ', '):
            add('person', N.person(c, a.state), 'contact', c)
        if pd.notna(a.federal_tax_id):
            add('ein', N.ein(a.federal_tax_id), 'tax ID', '(tax ID on file)')   # value never shown
    return pd.DataFrame(rows, columns=['account_id', 'key_type', 'key', 'our_field', 'our_value']).drop_duplicates()


def run(acc, sources):
    """The top 5 store records per account (one row each; accounts with none keep one empty row)."""
    con = connect()
    con.execute(f"ATTACH IF NOT EXISTS '{(DATA / 'reference' / 'reference.duckdb').as_posix()}' AS ref (READ_ONLY)")
    acc = acc.copy()
    acc['zip'] = acc.postal_code.map(N.zip5)
    acc['names'] = [sorted(n for n in {N.name_clean(x), N.name_clean(y)} if n) for x, y in zip(acc.name, acc.doing_business_as)]

    # 1. exact keys
    ak = account_keys(acc)
    con.register('ak', ak)
    hits = con.execute("""
        SELECT ak.account_id, k.source, k.rec_id, k.key_type, ak.our_field, ak.our_value, k.role, k.shown their_value
        FROM ak JOIN k USING (key_type, key)
        WHERE NOT EXISTS (SELECT 1 FROM keys_shared s WHERE s.key_type = ak.key_type AND s.key = ak.key)""").df()
    say(f'{len(ak):,} account keys, {len(hits):,} exact hits')

    # 2. nearby names: account words x name-word index, limited to ZIPs within 30 km
    aw = pd.DataFrame([(a, w) for a, ns in zip(acc.account_id, acc.names) for n in ns for w in set(n.split())
                       if len(w) > 1 and not w.isdigit()], columns=['account_id', 'w']).drop_duplicates()
    az = acc[['account_id', 'zip']].dropna()
    con.register('aw', aw)
    con.register('az', az)
    near = con.execute(f"""
        WITH zips AS (SELECT account_id, zip zip5 FROM az
                      UNION SELECT az.account_id, n.zip_b FROM az JOIN ref.zip_nb n ON n.zip_a = az.zip),
             hit AS (SELECT aw.account_id, t.source, t.rec_id, sum(i.idf) score
                     FROM aw JOIN idf i USING (w) JOIN tok t USING (w) JOIN zips z ON z.account_id = aw.account_id AND z.zip5 = t.zip5
                     WHERE i.df <= {MAX_WORD_DF} GROUP BY 1, 2, 3)
        SELECT * FROM hit QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY score DESC, source, rec_id) <= {NAME_CANDIDATES}""").df()
    say(f'{len(near):,} nearby-name candidates')

    # 3. name score for every candidate record (exact-key hits and nearby names)
    cand = pd.concat([hits[['account_id', 'source', 'rec_id']], near[['account_id', 'source', 'rec_id']]]).drop_duplicates()
    cand = cand[cand.source.isin(sources)]
    hits = hits[hits.source.isin(sources)]
    con.register('cand', cand)
    names = con.execute("""
        SELECT DISTINCT c.source, c.rec_id, m.name, m.name_type, nc.clean
        FROM (SELECT DISTINCT source, rec_id FROM cand) c JOIN nm m USING (source, rec_id) JOIN nmclean nc ON nc.raw = m.name
        ORDER BY 1, 2, 3, 4""").df()
    by_rec = {k: g for k, g in names.groupby(['source', 'rec_id'])}
    our = dict(zip(acc.account_id, acc.names))
    rows = []
    for c in cand.itertuples():
        best = (0, None, None)
        g = by_rec.get((c.source, c.rec_id))
        if g is not None:
            for ours in our.get(c.account_id, []):
                for nm_, nt, cl in zip(g.name, g.name_type, g.clean):
                    if cl:
                        s = name_sim(ours, cl)
                        if s > best[0]:
                            best = (s, nm_, nt)
        rows.append((c.account_id, c.source, c.rec_id, round(best[0]), best[1], best[2]))
    ns = pd.DataFrame(rows, columns=['account_id', 'source', 'rec_id', 'name_sim', 'name_matched', 'name_type'])

    # 4. evidence + points per record
    if len(hits):
        hits = hits.fillna('')          # a record can lack a shown value
        hits['line'] = hits.key_type + ': our ' + hits.our_field + ' ' + hits.our_value.astype(str) + ' = their ' + \
            hits.role + ' ' + hits.their_value.where(hits.key_type != 'ein', '(EIN matches)').astype(str)
        hits['m'] = [(t, str(v), f) for t, v, f in zip(hits.key_type, hits.our_value, hits.our_field)]
        kev = hits.groupby(['account_id', 'source', 'rec_id']).agg(
            matched=('key_type', lambda s: sorted(set(s))), evidence=('line', lambda s: ' || '.join(sorted(set(s)))),
            matches=('m', lambda s: [{'what': t, 'value': v, 'matched_against': f} for t, v, f in sorted(set(s))])).reset_index()
    else:
        kev = pd.DataFrame(columns=['account_id', 'source', 'rec_id', 'matched', 'evidence', 'matches'])
    ev = ns.merge(kev, how='left')
    ev['matched'] = ev.matched.apply(lambda m: m if isinstance(m, list) else [])
    ev['key_points'] = ev.matched.apply(lambda m: sum(POINTS[t] for t in m))
    ev['name_points'] = ev.name_sim.apply(lambda s: 3 if s >= NAME_STRONG else 1.5 if s >= NAME_WEAK else 0)
    ev = ev[(ev.key_points > 0) | (ev.name_points > 0)].copy()
    ev['points'] = ev.key_points + ev.name_points
    ev['signals'] = ev.matched.apply(len) + (ev.name_points > 0)
    ev['matched_on'] = [', '.join(m + (['name'] if p > 0 else [])) for m, p in zip(ev.matched, ev.name_points)]
    ev = ev.sort_values(['account_id', 'points', 'name_sim', 'source', 'rec_id'], ascending=[True, False, False, True, True])
    ev['rank'] = ev.groupby('account_id').cumcount() + 1
    top = ev[ev['rank'] <= 5]

    # record details for display
    con.register('topk', top[['source', 'rec_id']].drop_duplicates())
    det = con.execute("""
        WITH names AS (SELECT m.source, m.rec_id, string_agg(DISTINCT m.name || ' [' || m.name_type || ']', ' | ' ORDER BY m.name || ' [' || m.name_type || ']') all_names
                       FROM nm m JOIN topk USING (source, rec_id) GROUP BY 1, 2)
        SELECT r.source, r.rec_id, r.name record_name, r.status, concat_ws(', ', r.street, r.city, r.state, r.zip5) record_address,
               r.reference, r.detail, names.all_names
        FROM rec r JOIN topk USING (source, rec_id) LEFT JOIN names USING (source, rec_id)""").df()
    top = top.merge(det, how='left')
    cols = ['account_id', 'rank', 'points', 'signals', 'matched_on', 'source', 'record_name', 'all_names', 'status',
            'record_address', 'reference', 'detail', 'name_sim', 'name_matched', 'evidence', 'matches', 'rec_id']
    out = acc.drop(columns=['names', 'zip', 'federal_tax_id'], errors='ignore').merge(top[cols], how='left', on='account_id')
    return out

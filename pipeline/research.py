"""Last fallback (fetch + build): one Parallel 'lite' research run for accounts where nothing else tied.

  eligible   no strong/medium evidence after the store, own website, Google searches, the plain fallback search and
             the opened result pages; a name, plus a phone, email or street to check pages against
  fetch      one research run per account, cached per account. A run takes 1-3 minutes, so many run at once
             (--research-workers); Parallel allows 2,000 new runs a minute per key
  evidence   every page it cites becomes an evidence item only if our own matching ties the quoted text to the account
             (phone, email, website or address), exactly like a search result. Parallel collects; it decides nothing.

Why a separate service: it reads business databases and directories (Enigma, Dun & Bradstreet, Yellow Pages, MapQuest,
state registries) that Google ranks low for small businesses. Tested 19 Dec on accounts nothing else tied.
Cost: $0.005 per run (Parallel 'lite' processor). Off by default: --max-research N.
"""
import os, threading, time

import requests

import normalize as N
import search as S
from cache import Cache
from common import txt, STRONG, MEDIUM
from evidence import tied, describe, strength

VERSION = 'v1'
WAIT = 300          # seconds to wait for one research run; lite usually takes 1-3 minutes (39-71 s in a test)
URL = 'https://api.parallel.ai/v1/tasks/runs'
EXCLUDE = S.EXCLUDE + ['cyberbackgroundchecks.com', 'fastbackgroundcheck.com', 'ownerly.com', 'xome.com', 'beenverified.com',
                       'radaris.com', 'peoplefinders.com', 'mylife.com', 'neighborwho.com']        # people-search and property pages

PROMPT = """Google searches for the business below found no page that could be tied to it. Find pages that show this
business, so its name can be confirmed. Search beyond Google's first results:
- business databases and registries: the state business registry, Enigma, Bizapedia, OpenCorporates,
  Dun & Bradstreet, Buzzfile, FMCSA/USDOT;
- directories: Yellow Pages, MapQuest, Manta, Chamber of Commerce, BBB, Yelp, Angi, HomeAdvisor;
- social pages: Facebook, Instagram, Nextdoor;
- search by the phone number and the email address, not only by the name and town.
A page counts only if it shows this business's phone, email, website or street address. For every value you report,
cite the page and quote the text where the name appears together with that phone, email, website or address.
Ignore businesses with a similar name elsewhere, and pages about people or houses. Write names exactly as the page
does. Do not guess: leave a field empty when no page shows it.

Business:
{account}"""

F = lambda d: {'type': 'string', 'description': d}
SCHEMA = {'type': 'json', 'json_schema': {'type': 'object', 'additionalProperties': False,
          'required': ['legal_name', 'public_name', 'other_names', 'phone', 'address', 'website'], 'properties': {
              'legal_name': F('registered legal entity name as the registry or page writes it (with LLC/Inc if shown); empty if none'),
              'public_name': F('name the business uses publicly, as its listing or page writes it; empty if none'),
              'other_names': F('other names of this same business (DBA, former name), separated by " | "; empty if none'),
              'phone': F("the business's phone as a page shows it"), 'address': F("the business's street address as a page shows it"),
              'website': F("the business's own website")}}}


def eligible(a, ev):
    has_contact = txt(a['phone_number']) or txt(a['email_address']) or S.street(a)
    return not tied(ev) and bool(txt(a['doing_business_as']) or txt(a['name'])) and bool(has_contact)


def account_text(a):
    lines = [('Name', txt(a['name'])), ('DBA', txt(a['doing_business_as'])), ('Street address', S.full_address(a)),
             ('Phone', txt(a['phone_number'])), ('Email', txt(a['email_address'])), ('Website', txt(a.get('company_website'))),
             ('Contacts', txt(a.get('contact_names')))]
    return '\n'.join(f'{k}: {v}' for k, v in lines if v)          # never the tax ID


class Research:
    """Cached; new runs only when allowed and under the cap (like search.Serper). label: a second, separate test run."""
    def __init__(self, max_runs=0, label=''):
        self.cache, self.max, self.used, self.label, self._lock = Cache('research'), max_runs, 0, label, threading.Lock()

    def __call__(self, a):
        k = f"{VERSION}{self.label}|{a['account_id']}"
        hit = self.cache.get(k)
        if hit is not None or self.max == 0:
            return hit
        h = {'x-api-key': os.environ['PARALLEL_API_KEY'], 'Content-Type': 'application/json'}
        err = 'run limit reached'
        for attempt in range(3):
            with self._lock:                    # every attempt counts, so the cap also holds for retries
                if self.used >= self.max:
                    break
                self.used += 1
            try:
                r = requests.post(URL, headers=h, timeout=120, json={
                    'input': PROMPT.format(account=account_text(a)), 'processor': 'lite',
                    'task_spec': {'output_schema': SCHEMA}, 'source_policy': {'exclude_domains': EXCLUDE}})
                r.raise_for_status()
                rid, t0 = r.json()['run_id'], time.time()
                while True:                         # wait for the run, at most WAIT seconds in all
                    g = requests.get(f'{URL}/{rid}/result', headers=h, params={'timeout': 60}, timeout=90)
                    if g.status_code == 200 or time.time() - t0 > WAIT:
                        break
                    if requests.get(f'{URL}/{rid}', headers=h, timeout=30).json().get('status') == 'failed':
                        break
                    time.sleep(5)
                if g.status_code != 200:            # too slow or failed: give up on this account (not cached, no retry)
                    print(f'research gave up on {a["account_id"]} after {time.time() - t0:.0f}s', flush=True)
                    return None
                g.raise_for_status()
                out = g.json().get('output') or {}
                self.cache.put(k, out)
                return out
            except Exception as ex:          # not cached: a later run retries it
                err = str(ex)[:150]
                time.sleep(5 * (attempt + 1))
        if attempt or err != 'run limit reached':
            print(f'research failed for {a["account_id"]}: {err}', flush=True)
        return None


def research_evidence(a, known, answer):
    """One item per cited page (its quotes from all fields merged); kept only if our matching ties it."""
    pages = {}
    for b in (answer or {}).get('basis') or []:
        for c in b.get('citations') or []:
            if c.get('url'):
                p = pages.setdefault(c['url'], {'title': c.get('title') or '', 'quotes': []})
                p['quotes'] += [q for q in c.get('excerpts') or [] if q not in p['quotes']]
    ev, own = [], known.own_domains()
    for url, p in pages.items():
        h = S.host(url)
        if h.endswith(tuple(EXCLUDE)):
            continue
        links = known.link(S.keys_in(f"{p['title']} {' '.join(p['quotes'])}", url, N.zip5(a['postal_code']),
                                     known.houses(), txt(a['city'])))
        st = strength(links)
        if st not in (STRONG, MEDIUM):
            continue
        ev.append({'source_type': 'web page (research)', 'source': h, 'record': url, 'page_title': p['title'][:200],
                   'snippet': ' ... '.join(' '.join(q.split()) for q in p['quotes'])[:600], 'linked_by': describe(links),
                   '_matches': links, 'strength': st, 'registry': h.endswith(S.REGISTRY_HOSTS),
                   'self_published': h.endswith(S.SOCIAL_HOSTS) or any(h.endswith(o) for o in own)})
    return ev

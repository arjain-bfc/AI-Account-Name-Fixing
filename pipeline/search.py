"""Step 2 (fetch) and 3 (build): Google searches through Serper, and turning their results into evidence.

  queries          Google Maps by name/DBA + city + state; web by name/DBA + street + city + state (noise sites left
                   out)
  search_evidence  keeps a result only when a phone, email, domain or address in it matches the account (Known)
Searches are cached (cache.py), so the build step re-reads them without paying again.
"""
import os, re, threading, time
from urllib.parse import urlparse

import phonenumbers
import requests
from rapidfuzz import fuzz

import normalize as N
from cache import Cache
from common import txt, WEAK
from flags import is_placeholder
from evidence import strength

EXCLUDE = ['zillow.com', 'realtor.com', 'redfin.com', 'trulia.com', 'homes.com', 'apartments.com', 'compass.com', 'loopnet.com',
           'whitepages.com', 'intelius.com', 'truepeoplesearch.com', 'fastpeoplesearch.com', 'spokeo.com']   # property and people-search sites
REGISTRY_HOSTS = ('opencorporates.com', 'bizapedia.com', 'bizprofile.net', 'fmcsa.dot.gov', 'sunbiz.org', 'corporationwiki.com')
SOCIAL_HOSTS = ('facebook.com', 'instagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'tiktok.com', 'youtube.com')
PROFILE_HOSTS = SOCIAL_HOSTS + REGISTRY_HOSTS + (
    'yelp.com', 'bbb.org', 'manta.com', 'yellowpages.com', 'superpages.com', 'chamberofcommerce.com', 'buzzfile.com',
    'angi.com', 'homeadvisor.com', 'thumbtack.com', 'buildzoom.com', 'houzz.com', 'nextdoor.com', 'towtrucksearch.com',
    'birdeye.com', 'porch.com', 'dnb.com')


class Serper:
    """Google search through Serper, cached. New (paid) searches only when allowed and under the credit cap."""
    def __init__(self, max_credits=0, allow_new=False):
        self.cache, self.key = Cache('serper'), os.environ.get('SERPER_API_KEY')
        self.max, self.allow, self.used = max_credits, allow_new, 0
        self.error = None                      # set when searching stopped on an error
        self._lock = threading.Lock()

    def __call__(self, endpoint, q):
        k = f'{endpoint}|{q.lower()}'
        hit = self.cache.get(k)
        if hit is not None:
            return hit
        with self._lock:                       # reserve a credit before searching, so the cap holds across threads
            if not self.allow or self.used >= self.max:
                return None
            self.used += 1
        for attempt in range(5):                     # temporary errors (server error, rate limit, timeout): wait and retry
            try:
                r = requests.post(f'https://google.serper.dev/{endpoint}', timeout=30, json={'q': q, 'gl': 'us'},
                                  headers={'X-API-KEY': self.key, 'Content-Type': 'application/json'})
                if r.status_code == 429 or r.status_code >= 500:
                    raise requests.ConnectionError(f'HTTP {r.status_code}')
                r.raise_for_status()                 # other errors (bad key, out of credits) are not retried
                break
            except (requests.ConnectionError, requests.Timeout) as ex:
                if attempt == 4:
                    return self._stop(ex)
                time.sleep(5 * 2 ** attempt)         # 5, 10, 20, 40 s
            except requests.RequestException as ex:
                return self._stop(ex)
        self.cache.put(k, r.json())
        return r.json()

    def _stop(self, ex):
        """Stop searching for the rest of the run; run.py then stops before the AI step."""
        if self.allow:
            print(f'Serper stopped: {str(ex)[:150]}', flush=True)
        self.allow, self.error = False, str(ex)[:150]
        return None


def full_address(a):
    """The CRM address as one line, as listings write it: '7197 Rickett Rd, Brighton, MI 48116' (the DWH's
    address_composite without line breaks and country). Only a placeholder street ('1', 'Na', 'Unknown') is left out."""
    state_zip = ' '.join(x for x in (txt(a['state']), N.zip5(a['postal_code'])) if x)
    return ', '.join(x for x in (street(a), txt(a['city']), state_zip) if x)


def street(a):
    """The CRM street, or '' when it is blank or a placeholder ('1', 'Na', 'Unknown')."""
    s = txt(a['street_address_line_1'])
    return '' if is_placeholder(s) else s


def queries(a, own_domains=()):
    """maps: name + city, state | web: name + full address, property and people-search sites excluded.
    The DBA is searched whenever there is one: Google Maps by the DBA alone (the public name is what listings show),
    web by NAME OR DBA. A person's name in NAME is left out: it finds people-search pages, not the business."""
    name, dba = txt(a['name']), txt(a['doing_business_as'])
    if dba and a.get('name_is_person'):
        name = ''
    both = (dba or name) if not (dba and name) or dba.lower() == name.lower() else f'{name} OR {dba}'
    place = ' '.join(x for x in (txt(a['city']), txt(a['state'])) if x)
    address = full_address(a)
    if not street(a):                                    # no street: add the business's own domain instead
        address = ' '.join([address] + sorted(own_domains)[:1])
    excl = ' '.join(f'-site:{s}' for s in EXCLUDE)
    return {'maps': ('places', f'{dba or name} {place}'),
            'web': ('search', f'{both} {address} {excl}'.replace('  ', ' '))}


# ---------------------------------------------------------------- keys found in a result
def host(u):
    h = urlparse(u or '').netloc.lower()
    return h[4:] if h.startswith('www.') else h[2:] if h.startswith('m.') else h


def split_keys(v):
    return {k for k in (v or '').split('|') if k}


ADDR_SPAN = re.compile(r'\b\d{1,6}\s+(?:[NSEW]\.?\s+)?[A-Za-z0-9.\' ]{2,40}?\b(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Blvd|'
                       r'Boulevard|Ln|Lane|Way|Ct|Court|Pkwy|Parkway|Hwy|Highway|Pl|Place|Cir|Circle|Ter|Terrace|Trl|Trail)\b\.?', re.I)


def keys_in(text, link, zip_hint):
    """Phones (phonenumbers' own text matcher), emails, the page's domain, and street addresses in a result."""
    f = {'phone': set(), 'email': set(), 'domain': split_keys(N.domain(link)) if link else set(), 'addr': set()}
    for m in phonenumbers.PhoneNumberMatcher(text, 'US'):
        p = N.phone(phonenumbers.format_number(m.number, phonenumbers.PhoneNumberFormat.NATIONAL))
        if p:
            f['phone'].add(p)
    for e in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', text):
        if N.email(e):
            f['email'].add(N.email(e))
            f['domain'] |= split_keys(N.domain(e))
    zips = re.findall(r'\b(\d{5})(?:-\d{4})?\b', text)
    for span in ADDR_SPAN.findall(text):
        for z in (zips[-1:] or []) + ([zip_hint] if zip_hint else []):
            k = N.addr(span, z)
            if k:
                f['addr'] |= split_keys(k)
    return f


# ---------------------------------------------------------------- evidence from the results
def search_evidence(a, known, serper):
    """Google Maps and the web search."""
    ev, used = [], []
    if not txt(a['name']) and not txt(a['doing_business_as']):
        return ev, used
    q = queries(a, known.own_domains())
    mine = [n for n in (txt(a['name']), txt(a['doing_business_as'])) if n]
    zip_hint = N.zip5(a['postal_code'])

    def add_result(kind, name, link, extra, found):
        links = known.link(found)
        st = strength(links)
        if not st:
            return False
        h = host(link)
        own = any(t == 'domain' and not sh and src.startswith('account') for t, k, src, sh in links) and not h.endswith(PROFILE_HOSTS)
        structured = kind in ('Google Maps', 'Google knowledge panel')     # a real name field; web pages only have titles
        if st == WEAK and max(fuzz.token_set_ratio(N.name_clean(name) or '', N.name_clean(n) or '') for n in mine) < 60:
            return False                                   # shared link only, and a different name: neighbour, not us
        ev.append({'source_type': kind if kind.startswith('Google') else 'web page',
                   'source': kind if kind.startswith('Google') else h, 'record': link or extra.get('cid'),
                   'name_shown': name if structured else None,
                   'page_title': None if kind.startswith('Google') else name, **{k: v for k, v in extra.items() if v},
                   'linked_by': '; '.join(f"{t} {k} = {src}" + (' (shared by many businesses)' if sh else '') for t, k, src, sh in links),
                   'strength': st, 'registry': h.endswith(REGISTRY_HOSTS),
                   'self_published': not structured and (own or h.endswith(SOCIAL_HOSTS))})   # Maps names are often keyword-stuffed

    for step in ('maps', 'web'):
        ep, query = q[step]
        res = serper(ep, query)
        used.append((step, query, res is not None))
        if res is None:
            continue
        if step == 'maps':
            for p in res.get('places', [])[:5]:
                addr = p.get('address', '')
                z = (re.findall(r'\b\d{5}\b', addr) or [zip_hint])[-1]
                found = {'phone': split_keys(N.phone(p.get('phoneNumber'))), 'email': set(),
                         'domain': split_keys(N.domain(p['website'])) if p.get('website') else set(),
                         'addr': split_keys(N.addr(addr.split(',')[0], z)) if addr else set()}
                add_result('Google Maps', p.get('title'), None,
                                        {'cid': f"Google Maps place {p.get('cid')}", 'address': addr, 'phone': p.get('phoneNumber'),
                                         'website': p.get('website'), 'category': p.get('category'),
                                         'reviews': p.get('ratingCount')}, found)
        else:
            kg = res.get('knowledgeGraph')
            if kg and kg.get('title'):
                t = ' '.join(f'{k}: {v}' for k, v in (kg.get('attributes') or {}).items())
                add_result('Google knowledge panel', kg['title'], kg.get('website'),
                                        {'detail': (kg.get('type') or '') + ' ' + t}, keys_in(t, kg.get('website'), zip_hint))
            for o in res.get('organic', []):
                t = f"{o.get('title', '')} {o.get('snippet', '')} " + ' '.join(map(str, (o.get('attributes') or {}).values()))
                add_result('web', o.get('title', ''), o.get('link'), {'snippet': (o.get('snippet') or '')[:220]},
                                        keys_in(t, o.get('link'), zip_hint))
    return ev, used

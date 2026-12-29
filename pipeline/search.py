"""Step 2 (fetch) and 3 (build): Google searches through Serper, and turning their results into evidence.

  queries          Google Maps by name/DBA + city + state; web by name/DBA + street + city + state (noise sites left
                   out); trade abbreviations spelled out (Svc -> Service)
  search_evidence  keeps a result only when a phone, email, domain or address in it matches the account (Known)
  page_evidence    when nothing else ties: opens the results whose title is close to the account's name and keeps
                   a page that shows the account's phone, email or address (the preview often leaves these out)
Searches are cached (cache.py), so the build step re-reads them without paying again.
"""
import os, re, threading, time
from urllib.parse import urlparse

import phonenumbers
import requests
from rapidfuzz import fuzz

import normalize as N
import sources
from cache import Cache
from common import txt, WEAK, STRONG, MEDIUM
from flags import is_placeholder
from evidence import describe, strength

EXCLUDE = ['zillow.com', 'realtor.com', 'redfin.com', 'trulia.com', 'homes.com', 'apartments.com', 'compass.com', 'loopnet.com',
           'whitepages.com', 'intelius.com', 'truepeoplesearch.com', 'fastpeoplesearch.com', 'spokeo.com']   # property and people-search sites
REGISTRY_HOSTS = sources.REGISTRY
SOCIAL_HOSTS = ('facebook.com', 'instagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'tiktok.com', 'youtube.com')
PROFILE_HOSTS = SOCIAL_HOSTS + REGISTRY_HOSTS + (
    'yelp.com', 'bbb.org', 'manta.com', 'yellowpages.com', 'superpages.com', 'chamberofcommerce.com', 'buzzfile.com',
    'angi.com', 'homeadvisor.com', 'thumbtack.com', 'buildzoom.com', 'houzz.com', 'nextdoor.com', 'towtrucksearch.com',
    'birdeye.com', 'porch.com', 'dnb.com')


class Serper:
    """Google search through Serper, cached. New (paid) searches only when allowed and under the credit cap."""
    def __init__(self, max_credits=0, allow_new=False):
        self.cache = Cache('serper')
        self.keys = [k.strip() for k in os.environ.get('SERPER_API_KEY', '').split(',') if k.strip()]   # used in order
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
        attempt = 0
        while True:                                  # temporary errors (server error, rate limit, timeout): wait and retry
            key = self.keys[0] if self.keys else ''
            try:
                r = requests.post(f'https://google.serper.dev/{endpoint}', timeout=30, json={'q': q, 'gl': 'us'},
                                  headers={'X-API-KEY': key, 'Content-Type': 'application/json'})
                if r.status_code == 429 or r.status_code >= 500:
                    raise requests.ConnectionError(f'HTTP {r.status_code}')
                if r.status_code in (401, 402, 403) or (r.status_code == 400 and 'credit' in r.text.lower()):
                    with self._lock:                 # bad key or out of credits: go on with the next key, if there is one
                        if len(self.keys) > 1 and self.keys[0] == key:
                            self.keys.pop(0)
                            print(f'Serper: moved to the next key ({len(self.keys)} left)', flush=True)
                    if self.keys and self.keys[0] != key:
                        continue
                r.raise_for_status()                 # other errors are not retried
                break
            except (requests.ConnectionError, requests.Timeout) as ex:
                if attempt == 4:
                    return self._stop(ex)
                time.sleep(5 * 2 ** attempt)         # 5, 10, 20, 40 s
                attempt += 1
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


# Trade abbreviations spelled out in the search wording only (Google finds "Lawn Service ..." but not "Lawn Svc ...").
# Unambiguous ones only (Ptg = printing or painting, Assoc, Dist, Exc, Mtn, Contr, Co are left), found in our names.
SPELL_OUT = {
    'Service': 'svc srvc serv', 'Services': 'svcs srvcs', 'Landscaping': 'landscpg lndscpg landscpng lndscpng',
    'Landscape': 'landscp lndscp', 'Maintenance': 'mntnc maint mntc mtce', 'Management': 'mgmt mgt',
    'Construction': 'constr const cnstr', 'Contractors': 'contrs', 'Printing': 'prtg printg', 'Printers': 'prtrs',
    'Manufacturing': 'mfg', 'Brothers': 'bros', 'Embroidery': 'emb embr embroid embrdy', 'Screen': 'scrn',
    'Excavating': 'excavtg excvtg excav', 'Trucking': 'trkg', 'Towing': 'twng', 'Wrecking': 'wrckg',
    'Removal': 'remvl rmvl', 'Repair': 'rpr', 'Repairs': 'rprs', 'Plumbing': 'plbg', 'Heating': 'htg',
    'Cleaning': 'clnng clng', 'Design': 'dsgn', 'Solutions': 'sltns', 'Custom': 'cstm', 'Salvage': 'slvg',
    'Garden': 'gdn', 'Center': 'ctr', 'Equipment': 'equip eqpt', 'Association': 'assn', 'International': 'intl',
    'Development': 'devmnt', 'Automotive': 'automtv', 'Systems': 'systs sys', 'Marketing': 'mktg',
    'Electric': 'elec', 'Building': 'bldg'}
SPELL = {short: full for full, shorts in SPELL_OUT.items() for short in shorts.split()}


def spelled(name):
    """'Bullinger Tree Svc' -> 'Bullinger Tree Service'. The first word is never changed: there it is usually the
    business's own initials ('CTR Logistics', 'PTG Landscape')."""
    words = name.split()
    return ' '.join(words[:1] + [SPELL.get(re.sub(r'[^a-z]', '', w.lower()), w) for w in words[1:]])


def queries(a, own_domains=()):
    """maps: name + city, state | web: name + full address, property and people-search sites excluded |
    plain: the web search without exclusions (fallback only, see search_evidence).
    The DBA is searched whenever there is one: Google Maps by the DBA alone (the public name is what listings show),
    web by NAME OR DBA. A person's name in NAME is left out: it finds people-search pages, not the business."""
    name, dba = spelled(txt(a['name'])), spelled(txt(a['doing_business_as']))
    if dba and a.get('name_is_person'):
        name = ''
    both = (dba or name) if not (dba and name) or dba.lower() == name.lower() else f'{name} OR {dba}'
    place = ' '.join(x for x in (txt(a['city']), txt(a['state'])) if x)
    address = full_address(a)
    if not street(a):                                    # no street: add the business's own domain instead
        address = ' '.join([address] + sorted(own_domains)[:1])
    excl = ' '.join(f'-site:{s}' for s in EXCLUDE)
    return {'maps': ('places', f'{dba or name} {place}'),
            'web': ('search', f'{both} {address} {excl}'.replace('  ', ' ')),
            'plain': ('search', f'{both} {address}'.replace('  ', ' '))}   # fallback: no -site: (Google ranks it differently)


# ---------------------------------------------------------------- keys found in a result
def host(u):
    h = urlparse(u or '').netloc.lower()
    return h[4:] if h.startswith('www.') else h[2:] if h.startswith('m.') else h


UNKNOWN_SITE = 'unknown site'
SHOWN_SITE = re.compile(r'^(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?=$|[\s/:›])', re.I)
REDIRECT = re.compile(r'^https?://(?:www\.)?google\.com/goto\b', re.I)


def page_link(o):
    """The link of a web result. Google often gives a redirect (google.com/goto?...) instead of the page's address; then
    the address it displays is used ('https://www.bbb.org › us › tx'), or '' when it displays none ('50+ followers')."""
    link = o.get('link') or ''
    if not REDIRECT.match(link):
        return link
    shown = (o.get('displayedLink') or '').strip()
    m = SHOWN_SITE.match(shown)
    if not m:
        return ''
    return f'https://{m.group(1).lower()}/' + shown[m.end():].strip(' /').replace(' › ', '/').lstrip('› ').replace(' ', '')


def split_keys(v):
    return {k for k in (v or '').split('|') if k}


US_PHONE = re.compile(r'(?<![\d-])\(?\d{3}\)?[ .-]{0,2}\d{3}[ .-]\d{4}(?![\d-])')


def keys_in(text, link, zip_hint, houses=(), city=''):
    """Phones (phonenumbers' own text matcher), emails, the page's domain, and our street addresses in a result.
    Addresses: from each of our house numbers found in the text, the next 2-7 words are read by the same address library
    as the CRM side (County Road 27, State Route 7, Hwy 64 E all work), with the ZIP written after it, or the
    account's ZIP when no ZIP is written but the account's city is next to it (else "105 Browns Neck Rd, Poquoson VA 23662" or
    a table of numbers would match any account at 105 Browns or on Highway 44)."""
    f = {'phone': set(), 'email': set(), 'domain': split_keys(N.domain(link)) if link else set(), 'addr': set()}
    for m in phonenumbers.PhoneNumberMatcher(text, 'US'):
        p = N.phone(phonenumbers.format_number(m.number, phonenumbers.PhoneNumberFormat.NATIONAL))
        if p:
            f['phone'].add(p)
    for m in US_PHONE.findall(text):         # the matcher skips a phone with another number right after it ('563-3546 94%')
        if N.phone(m):
            f['phone'].add(N.phone(m))
    for e in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', text):
        if N.email(e):
            f['email'].add(N.email(e))
            f['domain'] |= split_keys(N.domain(e))
    for h in houses:
        for m in re.finditer(rf'(?<![\d-]){re.escape(h)}(?!\d)', text):
            words = re.split(r'[,|·•;()\n]| - | \.\.\. ', text[m.start():m.start() + 80])[0].split()
            after = text[m.end():m.end() + 120]
            zips = re.findall(r'(?<!\d)(\d{5})(?:-\d{4})?(?!\d)', after)[:1]      # 'SC29505' too
            near = text[max(0, m.start() - 120):m.end() + 120].lower()
            if not zips and zip_hint and city.strip(' .,') and city.strip(' .,').lower() in near:
                zips = [zip_hint]          # no ZIP written: the account's own, only when its city is next to the street
            for n in range(2, min(len(words), 7) + 1):
                for z in zips:
                    f['addr'] |= split_keys(N.addr(' '.join(words[:n]), z))
    return f


# ---------------------------------------------------------------- evidence from the results
def search_evidence(a, known, serper, steps=('maps', 'web')):
    """Google Maps and the web search; steps=('plain',) is the fallback web search without -site: exclusions, for
    accounts nothing else ties (it finds some businesses the main search misses, e.g. 'Lawn Service ...', but also more
    document dumps, so it is not the main search). Results from the excluded sites are dropped here instead."""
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
        h = host(link) or (UNKNOWN_SITE if kind == 'web' else '')
        own = any(m['what'] == 'domain' and m['crm_value'] and not m['used_by_many_businesses'] for m in links) and not h.endswith(PROFILE_HOSTS)
        structured = kind in ('Google Maps', 'Google knowledge panel')     # a real name field; web pages only have titles
        if st == WEAK and max(fuzz.token_set_ratio(N.name_clean(name) or '', N.name_clean(n) or '') for n in mine) < 60:
            return False                                   # shared link only, and a different name: neighbour, not us
        ev.append({'source_type': kind if kind.startswith('Google') else 'web page',
                   'source': kind if kind.startswith('Google') else h, 'record': link or extra.get('cid') or name,
                   'name_shown': name if structured else None,
                   'page_title': None if kind.startswith('Google') else name, **{k: v for k, v in extra.items() if v},
                   'linked_by': describe(links), '_matches': links,
                   'strength': st, 'registry': h.endswith(REGISTRY_HOSTS),
                   'self_published': not structured and (own or h.endswith(SOCIAL_HOSTS))})   # Maps names are often keyword-stuffed

    for step in steps:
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
                                        {'detail': (kg.get('type') or '') + ' ' + t}, keys_in(t, kg.get('website'), zip_hint, known.houses(), txt(a['city'])))
            for o in res.get('organic', []):
                link = page_link(o)
                if host(link).endswith(tuple(EXCLUDE)):    # the web search leaves these out itself, but not always
                    continue
                t = f"{o.get('title', '')} {o.get('snippet', '')} " + ' '.join(map(str, (o.get('attributes') or {}).values()))
                add_result('web', o.get('title', ''), link, {'snippet': (o.get('snippet') or '')[:220]},
                                        keys_in(t, link, zip_hint, known.houses(), txt(a['city'])))
    return ev, used


# ---------------------------------------------------------------- the business's website, when the account has none
SITE_BUILDERS = ('wixsite.com', 'wix.to', 'google.com', 'weebly.com', 'square.site', 'business.site', 'godaddysites.com')


def found_sites(a, ev):
    """{domain: how found} for the business's own website when it is not on the account: the website on a tied Google
    Maps listing, a tied web result whose domain spells the account's name, or a site's home page that came up with the
    account's own phone (main domains only: directories use subdomains and inner pages). Its home page is then read too."""
    flat = lambda s: re.sub(r'[^a-z0-9]', '', str(s or '').lower())
    mine = [flat(n) for n in (txt(a['name']), txt(a['doing_business_as'])) if n]
    own = {e['source'] for e in ev if e['source_type'] == 'own website'}
    out = {}
    for e in ev:
        maps = e['source'] == 'Google Maps'
        url = e.get('website') if maps else e.get('record') if e['source_type'].startswith('web page') else None
        h = host(url) if url and e['strength'] != 'weak' else ''
        if not h or any(h == o or h.endswith('.' + o) for o in own) or h.endswith(PROFILE_HOSTS + SITE_BUILDERS):
            continue
        label = flat((N.domain(h) or '').split('|')[0].split('.')[0])      # the main domain: a directory's subdomain is not a site
        if maps:
            out[h] = 'website shown on the matched Google Maps listing'
        elif len(label) >= 8 and any(fuzz.partial_ratio(label, m) >= 85 for m in mine):
            out.setdefault(h, 'website found by search, its address spells the account name')
        elif h == N.domain(h) and not urlparse(url).path.strip('/') and not urlparse(url).query and any(
                m['what'] == 'phone' and m['crm_value'] and not m['used_by_many_businesses'] for m in e.get('_matches') or []):
            out.setdefault(h, "website found by search, its home page came up with the account's phone")
    return out


# ---------------------------------------------------------------- result pages, when nothing else ties
def close_name_pages(a, known, serper, top=3, steps=('web',)):
    """Web results (not the account's own site) whose title is close to the account's name: pages worth opening."""
    mine = [N.name_clean(n) or n for n in (txt(a['name']), txt(a['doing_business_as'])) if n]
    if not any(len(m.split()) >= 2 for m in mine):        # one-word names ("Michael") find everyone else's pages
        return []
    q = queries(a, known.own_domains())
    results = [o for st in steps for o in (serper(*q[st]) or {}).get('organic', [])]
    urls = []
    for o in results:
        title = re.split(r' - | \| ', o.get('title') or '')[0]
        if o.get('link') and host(page_link(o)) not in known.own_domains() \
                and not host(page_link(o)).endswith((*EXCLUDE, *sources.NEVER_OPEN)) and o['link'] not in urls \
                and max(fuzz.token_set_ratio(N.name_clean(title) or title, m) for m in mine) >= 85:
            urls.append(o['link'])
    return urls[:top]


def _around(text, m):
    """The page text around a matched phone or address, for the AI to read."""
    v = str(m['value'])
    pat = r'\D{0,3}'.join([v[:3], v[3:6], v[6:]]) if m['what'] == 'phone' and v.isdigit() else re.escape(v.split()[0])
    hit = re.search(pat, text)
    return ' '.join(text[max(0, hit.start() - 150):hit.end() + 150].split()) if hit else None


def page_evidence(a, known, pages):
    """Opened result pages: kept when the page shows the account's own phone, email or address (strong or medium)."""
    ev = []
    for url, p in pages.items():
        if 'error' in p:
            continue
        links = known.link(keys_in(p['text'], None, N.zip5(a['postal_code']), known.houses(), txt(a['city'])))
        st = strength(links)
        if st not in (STRONG, MEDIUM):
            continue
        h = host(url)
        ev.append({'source_type': 'web page (opened)', 'source': h, 'record': url, 'page_title': p['title'],
                   'snippet': (_around(p['text'], links[0]) or '')[:320], 'linked_by': describe(links), '_matches': links,
                   'strength': st, 'registry': h.endswith(REGISTRY_HOSTS), 'self_published': h.endswith(SOCIAL_HOSTS)})
    return ev


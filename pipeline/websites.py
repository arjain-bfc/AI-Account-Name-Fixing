"""Step 2 (fetch): read each business's own website, home page only, for name evidence.

  read_sites(domains, max_scrapes)  ->  {domain: facts}
  read_pages(urls)                  ->  {url: page text}  search-result pages, for accounts nothing else ties

Fetch order per domain:
  1. Crawl4AI plain HTTP, presenting a normal browser user-agent and not failing on bad certificates (free, ~80% of sites)
  2. Serper scrape, only when the site answers but its page could not be read (blocked, too little text, timeout)
  3. nothing for dead, parked or for-sale domains and server errors - there is no page to read

Only facts that help with the name are kept (title, site name, structured-data names, copyright lines, lines that
carry a legal suffix, social-link names, phones, emails, ZIPs, the start of the text). Results are cached per domain in
the cache (cache.py, table 'sites'), so a site is fetched once.
"""
import asyncio, json, os, re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, unquote

import requests
from crawl4ai import AsyncWebCrawler, CacheMode, CrawlerRunConfig, HTTPCrawlerConfig
from crawl4ai.async_crawler_strategy import AsyncHTTPCrawlerStrategy

from cache import Cache

os.environ.setdefault('CRAWL4AI_NO_CLOUD_NOTICE', '1')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36'
MIN_WORDS = 30
PARKED = re.compile(r'domain (is )?for sale|buy this domain|this domain (name )?(may be|is) (for sale|available)|hugedomains|'
                    r'parked (free|domain)|domain parking|account (has been )?suspended|website (has )?expired|'
                    r'coming soon|under construction|future home of', re.I)
DEAD_ERR = re.compile(r'getaddrinfo|name or service not known|nodename nor servname|cannot connect|connection refused|'
                      r'no address associated|dns', re.I)
LEGAL_WORD = re.compile(r'\b(L\.?\s?L\.?\s?C|Inc|Incorporated|Corp|Corporation|Ltd|L\.?L\.?P|P\.?L\.?L\.?C)\b', re.I)
SOCIAL = ('facebook.com', 'instagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'youtube.com', 'tiktok.com', 'yelp.com')


def _host(u):
    h = urlparse(u or '').netloc.lower().split(':')[0]
    return h[4:] if h.startswith('www.') else h


def facts(url, title, site_name, text, html, links):
    names = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html or '', re.S | re.I):
        names += re.findall(r'"(?:legalName|name|alternateName)"\s*:\s*"([^"]{2,90})"', block)
    lines = [' '.join(l.split()) for l in (text or '').splitlines() if l.strip()]
    plain = [re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', l) for l in lines]           # markdown links -> their text
    social = sorted({unquote(urlparse(l).path).strip('/').replace('-', ' ').replace('_', ' ')[:80]
                     for l in links if _host(l).endswith(SOCIAL) and urlparse(l).path.strip('/')})
    words = ' '.join(plain).split()
    return {'url': url, 'final_host': _host(url),
            'title': (title or '').strip()[:150], 'site_name': (site_name or '').strip()[:100],
            'structured_names': sorted(set(names))[:6],
            'copyright': [l[:160] for l in plain if '©' in l or 'copyright' in l.lower()][:3],
            'legal_lines': [l[:160] for l in plain if LEGAL_WORD.search(l)][:15],
            'social_links': social[:6],
            'phones': sorted(set(re.findall(r'\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}\b', text or '')))[:8],
            'emails': sorted(set(re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', text or '')))[:5],
            'zips': sorted(set(re.findall(r'\b[A-Z]{2},?\s+(\d{5})\b', ' '.join(plain))))[:5],
            'text_start': ' '.join(words[:80])}


def readable(text):
    return len((text or '').split()) >= MIN_WORDS and not PARKED.search((text or '')[:4000])


async def _crawl(domains, urls=None):
    """Home pages of domains (as facts), or with urls given, those pages as plain text (for search-result pages)."""
    st = AsyncHTTPCrawlerStrategy(browser_config=HTTPCrawlerConfig(method='GET', follow_redirects=True, verify_ssl=False,
                                                                   headers={'User-Agent': UA}))
    cfg = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=15000, verbose=False)
    pages_only = urls is not None
    urls = {u: u for u in urls} if pages_only else {f'https://{d}/': d for d in domains}
    out = {}
    async with AsyncWebCrawler(crawler_strategy=st, verbose=False) as cr:
        for r in await cr.arun_many(list(urls), config=cfg):        # results come back in any order: key by url
            d = urls.get(r.url)
            if not d:
                continue
            text = r.markdown.raw_markdown if r.success and r.markdown else ''
            final = r.redirected_url or r.url
            if pages_only:
                out[d] = {'title': ((r.metadata or {}).get('title') or '')[:150], 'text': text[:30000]} if r.success and text \
                    else {'error': f'unreadable ({r.status_code or (r.error_message or "")[:60]})'}
                continue
            if r.success and readable(text):
                m = r.metadata or {}
                links = [l.get('href', '') for kind in ('internal', 'external') for l in (r.links or {}).get(kind, [])]
                out[d] = {**facts(final, m.get('title'), m.get('og:site_name'), text, r.html, links), 'fetched_by': 'direct'}
            elif text and PARKED.search(text[:4000]):
                out[d] = {'error': 'parked or for sale'}
            elif (r.status_code or 0) >= 500 or (not r.status_code and DEAD_ERR.search(r.error_message or '')):
                out[d] = {'error': f'dead ({r.status_code or (r.error_message or "")[:60]})'}
            elif r.status_code in (404, 410):
                out[d] = {'error': f'no home page ({r.status_code})'}
            else:
                out[d] = {'retry': f'{r.status_code} {(r.error_message or "")[:60]}'.strip()}   # live but unreadable
    return out


def _scrape(domain):
    url = f'https://{domain}/'
    try:
        r = requests.post('https://scrape.serper.dev', timeout=40, json={'url': url, 'includeMarkdown': True},
                          headers={'X-API-KEY': os.environ['SERPER_API_KEY'].split(',')[0].strip(), 'Content-Type': 'application/json'})
        r.raise_for_status()
        page = r.json()
    except Exception as ex:
        return {'error': f'unreadable (serper: {str(ex)[:60]})'}
    text = page.get('markdown') or page.get('text') or ''
    if not readable(text):
        return {'error': 'unreadable (serper: too little text)'}
    m = page.get('metadata') or {}
    html = ''.join(f'<script type="application/ld+json">{json.dumps(j)}</script>' for j in page.get('jsonld') or [])
    links = re.findall(r'\((https?://[^)\s]+)\)', text)
    return {**facts(url, m.get('title') or m.get('og:title'), m.get('og:site_name'), text, html, links), 'fetched_by': 'serper'}


def read_pages(urls, allow_new=True):
    """Search-result pages opened with Crawl4AI (free), cached per URL: {url: {'title', 'text'} or {'error'}}.
    With allow_new=False (build step) only cached pages are returned."""
    cache = Cache('pages')
    todo = sorted({u for u in urls if u not in cache})
    if allow_new and todo:
        got = asyncio.run(_crawl(None, todo))
        cache.put_many((u, got.get(u) or {'error': 'unreadable'}) for u in todo)
    return {u: cache.get(u) for u in urls if u in cache}


def saved_sites(domains):
    """Home pages already read (build step); none are fetched."""
    cache = Cache('sites')
    return {d: p for d in domains if (p := cache.get(d)) is not None}


def read_sites(domains, max_scrapes=0, batch=500):
    """Read every domain not read before; returns ({domain: facts or {'error': ...}}, Serper page fetches used).
    Works in batches so progress is saved as it goes and a stopped run resumes where it was."""
    cache = Cache('sites')
    todo = sorted({d for d in domains if d not in cache})
    used = 0
    for n in range(0, len(todo), batch):
        part = todo[n:n + batch]
        got = asyncio.run(_crawl(part))
        retry = [d for d in part if 'retry' in (got.get(d) or {'retry': 1})][:max(0, max_scrapes - used)]
        with ThreadPoolExecutor(10) as pool:                  # Serper page fetches in parallel
            got.update(zip(retry, pool.map(_scrape, retry)))
        used += len(retry)
        cache.put_many((d, got[d]) for d in part if 'retry' not in (got.get(d) or {'retry': 1}))
        # unread and over the Serper cap: not cached, so a later run tries it again
        if len(todo) > batch:
            print(f'  sites {min(n + batch, len(todo)):,}/{len(todo):,}  serper page fetches {used}', flush=True)
    pages = {d: cache.get(d) for d in domains}
    return {d: p for d, p in pages.items() if p is not None}, used

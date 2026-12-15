"""Fallback (fetch + build): an AI web search for accounts where nothing else tied, but that have a real business name
and a real street - the cases where a search has something to go on.

  eligible      no strong/medium evidence from the store, own site or Google searches; name or DBA of 2+ words; a street
  fetch         one Luna call with the built-in web_search tool (at most MAX_SEARCHES searches), cached per account
  evidence      each source it reports becomes an evidence item. The model must quote the text on the page that shows
                the phone / address / email; that quote is checked against the account with the same keys as every other
                result (search.keys_in + Known.link), so a source only counts if the quote really matches the account.
The main AI then judges these items like any other evidence.
"""
import json, os, threading

import normalize as N
import search as S
from cache import Cache
from common import txt, STRONG, MEDIUM
from evidence import strength

MAX_SEARCHES = 4
VERSION = 'v1'          # change when the prompt changes, so old cached answers are not reused

PROMPT = """Find the legal business name (and trade name / DBA, if any) of this business. Search the web using the name
and address. Only report a source if the page shows this business's phone number, street address, or email / website
domain. For each source give the URL, the business name as the page shows it, and quote the exact text on the page that
shows the matching phone, address or email (copy it as written). If a source says the business is dissolved or
inactive, say so in status. Report no sources if nothing matches.
Business: {name} | DBA: {dba} | Address: {addr} | Phone: {phone} | Emails (for matching only): {emails} | Website: {web}"""

SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['sources', 'note'], 'properties': {
    'sources': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
                'required': ['url', 'name_on_page', 'matching_text', 'status'],
                'properties': {'url': {'type': 'string'}, 'name_on_page': {'type': 'string'},
                               'matching_text': {'type': 'string'}, 'status': {'type': 'string'}}}},
    'note': {'type': 'string'}}}


def eligible(a, ev):
    name = txt(a['doing_business_as']) or txt(a['name'])
    return (not any(e['strength'] in (STRONG, MEDIUM) for e in ev)) and len(name.split()) >= 2 and bool(S.street(a))


class WebSearch:
    """Cached; new calls only when allowed and under the cap (like search.Serper)."""
    def __init__(self, max_calls=0):
        self.cache, self.max, self.used, self._lock = Cache('websearch'), max_calls, 0, threading.Lock()

    def __call__(self, a):
        k = f"{VERSION}|{a['account_id']}"
        hit = self.cache.get(k)
        if hit is not None or self.max == 0:
            return hit
        with self._lock:
            if self.used >= self.max:
                return None
            self.used += 1
        import ai
        emails = sorted({e.strip() for e in f"{txt(a['email_address'])};{txt(a.get('contact_emails'))}".replace(',', ';').split(';') if e.strip()})
        try:
            r = ai.with_retry(lambda: ai.client().responses.create(
                model=os.environ['AZURE_OPENAI_DEPLOYMENT'], tools=[{'type': 'web_search'}], max_tool_calls=MAX_SEARCHES,
                reasoning={'effort': 'medium'},
                text={'format': {'type': 'json_schema', 'name': 'sources', 'schema': SCHEMA, 'strict': True}},
                input=PROMPT.format(name=txt(a['name']), dba=txt(a['doing_business_as']) or '-', addr=S.full_address(a),
                                    phone=txt(a['phone_number']) or '-', emails=', '.join(emails) or '-',
                                    web=txt(a.get('company_website')) or '-')))
            out = json.loads(r.output_text)
            out['searches'] = sum(o.type == 'web_search_call' for o in r.output)
        except Exception as ex:          # not cached: a later run retries it
            print(f'web search failed for {a["account_id"]}: {str(ex)[:150]}', flush=True)
            return None
        self.cache.put(k, out)
        return out


def websearch_evidence(a, known, answer):
    """Evidence items from a cached answer; a source counts only if its quoted text matches the account."""
    ev = []
    for s in (answer or {}).get('sources', []):
        links = known.link(S.keys_in(s['matching_text'], s['url'], N.zip5(a['postal_code'])))
        st = strength(links)
        if st not in (STRONG, MEDIUM):
            continue
        ev.append({'source_type': 'web page (AI web search)', 'source': S.host(s['url']), 'record': s['url'],
                   'name_shown': s['name_on_page'], 'snippet': s['matching_text'][:220],
                   'status': s['status'] or None,
                   'linked_by': '; '.join(f"{t} {k} = {src}" + (' (shared by many businesses)' if sh else '') for t, k, src, sh in links),
                   'strength': st, 'registry': S.host(s['url']).endswith(S.REGISTRY_HOSTS), 'self_published': False})
    return ev

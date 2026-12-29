"""Turns raw values into search keys, using standard libraries. The same functions are applied to our accounts
and to every source, so both sides always produce the same key for the same value.

  key type  library                         example raw value                     -> key
  phone     phonenumbers (Google)           '(352) 331-4444'                      -> '3523314444'
  email     email-validator                 ' John.Doe@Acme.com '                 -> 'john.doe@acme.com'
  domain    tldextract                      'https://www.acme.com/about'          -> 'acme.com'
                                            'x@bloomington.in.gov'                -> 'in.gov|bloomington.in.gov' (main domain + full host)
  addr      usaddress-scourgify + usaddress '1975 Linden Boulevard Ste 2', 11003  -> '1975 LINDEN 11003'
                                            'P.O. Box 4671', 06907                -> 'POB 4671 06907'
  person    nameparser (+ probablepeople)   'John A. Smith Jr', TX                -> 'SMITH J TX'
                                            (company names -> no key: 'CT CORPORATION SYSTEM', 'ACME LLC')
  ein       python-stdnum                   '33-3016665'                          -> '333016665'
  name      cleanco (legal suffixes removed) 'Acme Towing, L.L.C.'                 -> 'ACME TOWING'

An address key is house number + street name + ZIP5 ('2519 County Road 27' / '2519 CR 27' -> '2519 27 72653'). Directions (N, SW),
street types (ST, AVE) and unit numbers are left out, so '123 N Main St #4' and '123 Main Street' give the same key.
A person key is last name + first initial + state; a two-word last name gives one key per word
('DIAZ RODRIGUEZ, MARIA' -> 'DIAZ M FL' and 'RODRIGUEZ M FL').
"""
import re
import warnings

warnings.filterwarnings('ignore')

import phonenumbers
import probablepeople
import tldextract
import usaddress
from cleanco import basename
from email_validator import validate_email
from nameparser import HumanName
from scourgify import normalize_address_record
from stdnum.us import ein as _ein

_tld = tldextract.TLDExtract(suffix_list_urls=())        # offline: uses the public-suffix list shipped with the library
_PARTICLES = {'DE', 'DEL', 'LA', 'LAS', 'LOS', 'DA', 'DI', 'DOS', 'VAN', 'VON', 'DER', 'Y', 'ST', 'MC'}


def zip5(z):
    d = re.sub(r'\D', '', str(z or ''))
    if len(d) in (5, 9):
        return d[:5]
    if len(d) in (4, 8):          # leading zero lost in a spreadsheet (New England ZIPs)
        return '0' + d[:4]
    return None


def phone(s, _=None):
    try:
        p = phonenumbers.parse(str(s), 'US')
        if p.country_code == 1 and phonenumbers.is_valid_number(p):
            return str(p.national_number)
    except Exception:
        pass
    return None


def email(s, _=None):
    try:
        return validate_email(str(s).strip(), check_deliverability=False).normalized.lower()
    except Exception:
        return None


def domain(s, _=None):
    s = str(s or '').strip().lower()
    if not s:
        return None
    if '@' in s:
        s = s.rsplit('@', 1)[1]
    x = _tld(s)
    d = x.top_domain_under_public_suffix
    if not d:
        return None
    # second key: the full host minus 'www.', so 'bloomington.in.gov' and 'joe.wixsite.com' keep their own key
    # where the main domain ('in.gov', 'wixsite.com') is shared by thousands and gets ignored as shared
    host = '.'.join(p for p in (x.subdomain, x.domain, x.suffix) if p)
    host = host[4:] if host.startswith('www.') else host
    return d if host == d else f'{d}|{host}'


def ein(s, _=None):
    try:
        return _ein.compact(s) if _ein.is_valid(s) else None
    except Exception:
        return None


def _addr_from_parts(parts, z):
    if 'USPSBoxID' in parts:
        box = re.sub(r'\D', '', parts['USPSBoxID'])
        return f'POB {box} {z}' if box else None
    num = re.sub(r'[^0-9A-Z]', '', parts.get('AddressNumber', '').upper().split('-')[0])
    # route type ('COUNTY RD', 'US HWY', 'FM') is left out: spelled too many ways; the route number is kept
    street = parts.get('StreetName', '').upper()
    street = re.sub(r'[^0-9A-Z ]', ' ', street).split()
    if len(street) > 1 and street[-1].isdigit() and all(len(w) <= 3 and w.isalpha() for w in street[:-1]):
        street = street[-1:]                                   # 'SR 7', 'US 1' left in the name -> '7', '1'
    if not num or not street:
        return None
    return f"{num} {' '.join(street)} {z}"


def addr(street, z):
    z = zip5(z)
    if not z or not street or not str(street).strip():
        return None
    street = re.sub(r'\b([A-Za-z]{1,2})-(\d)', r'\1 \2', str(street))     # 'US-441', 'I-30' -> 'US 441', 'I 30'
    try:   # standardise first (USPS abbreviations, unit split off), then take the parts
        line = normalize_address_record({'address_line_1': street, 'city': 'X', 'state': 'TX', 'postal_code': z})['address_line_1']
        parts = dict((label, val) for val, label in _tagged(line))
        key = _addr_from_parts(parts, z)
        if key:
            return key
        # street literally named after a direction ('6109 N ST'): number + rest of the standardised line
        m = re.match(r'^(\d+)[A-Z0-9-]*\s+(.+)$', line)
        return f'{m.group(1)} {m.group(2)} {z}' if m else None
    except Exception:
        pass
    try:   # PO boxes, rural-route boxes and other lines scourgify rejects
        parts = dict((label, val) for val, label in _tagged(street))
        return _addr_from_parts(parts, z)
    except Exception:
        return None


def _tagged(line):
    out = {}
    for val, label in usaddress.parse(line):
        out[label] = (out[label] + ' ' + val) if label in out else val
    return [(v, k) for k, v in out.items()]


def person(name, state):
    """Returns 'LAST F ST' keys joined by '|' (one per last-name word), or None for companies / unparseable."""
    st = str(state or '').strip().upper()
    if not name or not re.fullmatch(r'[A-Z]{2}', st):
        return None
    name = str(name).strip()
    # company? probablepeople's label is trusted only when it found a company word (LLC, INC, CO, ASSOCIATES ...):
    # on its own it calls many unfamiliar people's names 'Corporation'
    try:
        parts, kind = probablepeople.tag(name)
        if kind == 'Corporation' and any(p in parts for p in
                ('CorporationLegalType', 'CorporationNameOrganization', 'CorporationNameAndCompany', 'CorporationNameBranchType')):
            return None
    except Exception:
        pass
    h = HumanName(name)                      # splits 'First Middle Last' and 'Last, First Middle'
    last, first = h.last, h.first
    last = re.sub(r'[^A-Z ]', '', str(last or '').upper()).split()
    first = re.sub(r'[^A-Z]', '', str(first or '').upper())
    words = [w for w in last if w not in _PARTICLES and len(w) > 1]
    if not words or not first:
        return None
    return '|'.join(sorted({f'{w} {first[0]} {st}' for w in words}))


def name_clean(s, _=None):
    """Business name without legal suffix, punctuation or case: 'Acme Towing, L.L.C.' -> 'ACME TOWING'."""
    if s is None or (isinstance(s, float)) or not str(s).strip() or str(s).strip().lower() in ('nan', 'none', 'null'):
        return None
    s = str(s).replace('&', ' and ')
    try:
        s = basename(s)
    except Exception:
        pass
    s = re.sub(r'[^A-Z0-9 ]', ' ', s.upper().replace("'", ''))
    s = re.sub(r'^THE\s+', '', ' '.join(s.split()))
    return s or None


FUNCS = {'phone': phone, 'email': email, 'domain': domain, 'ein': ein, 'addr': addr, 'person': person, 'name': name_clean}


def run_batch(args):
    """build_store worker: (key_type, [(raw, extra), ...]) -> [key, ...]"""
    kt, rows = args
    f = FUNCS[kt]
    return [f(r, e) for r, e in rows]

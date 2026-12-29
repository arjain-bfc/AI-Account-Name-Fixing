"""Address matching checks: python pipeline/check_addresses.py

Each case is a shape of text that broke address matching once (search results, pages). The addresses are made up
(the shapes are real; no customer data). The rule being checked: a text matches our address when it shows our house
number, then our street name (both read by the same address library), with our ZIP - or, when no ZIP is written,
our city - next to it.
"""
import sys

import normalize as N
from search import keys_in

# (what it checks, page text, our street, our ZIP, our city, should match)
CASES = [
    ('county road number kept',      '4821 County Road 19, Elmdale, AR 72901. Call today', '4821 County Road 19', '72901', 'Elmdale', True),
    ('state route',                  'Headquarters. 3307 State Route 88, Millbrook, Pennsylvania, 15402', '3307 State Route 88', '15402', 'Millbrook', True),
    ('highway written two ways',     'Find us at 6120 Hwy 31 E, Dorset, KY 40121.', '6120 Highway 31 E', '40121', 'Dorset', True),
    ('US highway',                   'located at 1840 U.S. 52 East, Fairmount, TN, 38501. Open', '1840 US Highway 52 E', '38501', 'Fairmount', True),
    ('5-digit house number not a ZIP', 'Acme Septic - 12884 Cedar Trail, Ridgeway, TX, 77410 Get more information',
                                     '12884 Cedar Trl', '77410', 'Ridgeway', True),
    ('ZIP glued to the state',       '2715 OAK DR. MARLOW. SC29811. 1913 ELM DR. R-3A.', '2715 Oak Dr', '29811', 'Marlow', True),
    ('city before the street, no ZIP', 'See reviews for Acme Lawn LLC in Lakeview, FL at 655 NE 21st Avenue from members',
                                     '655 NE 21st Ave', '33090', 'Lakeview', True),
    ('city after the street, no ZIP', 'Acme Lawn Care, 908 Pine Hollow Dr, Lakeview. Free estimates', '908 Pine Hollow Dr', '33090', 'Lakeview', True),
    ('our number, other street',     'Recently sold: 2914 Butler Ct, Lakeview, KY 40218', '2906 Butler Ct', '40218', 'Lakeview', False),
    ('same street, other town and ZIP', 'ATTN: J SMITH 315 BROWNS NECK ROAD POQUOSON VA 23662. MODULES, INC.', '315 N Browns Ln', '37148', 'Portland', False),
    ('table of numbers',             'Table 4 ... 2086 44 of 62. matrix. analysis. suggested. a. positive.', '2086 State Highway 44', '35563', 'Guin', False),
    ('street word by chance, no city', '605 Agate Basin X Attica 606 Barnes/Holcombe Attica Unidentified 607', '605 S Agate St', '66071', 'Paola', False),
]


def main():
    failed = 0
    for what, text, street, z, city, expect in CASES:
        ours = N.addr(street, z)
        found = keys_in(text, None, z, {ours.split()[0]}, city)['addr'] if ours else set()
        ok = (ours in found) == expect
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {what}" + ('' if ok else f'   ours={ours} found={sorted(found)}'))
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()

"""Re-check after a rule change (finish.py, names.py, flags.py): re-apply the current rules to saved AI answers and compare with saved results.
No AI or search cost. Run it after changing finish.py, names.py or flags.py, before a real run.

  python pipeline/replay.py random300:C sample1000:B      (batch:tag pairs; default: every batch with saved results)

For each pair it reads <batch>/3_build.jsonl (evidence) and 4_ai_<tag>.jsonl (answers), runs finish.finalize again and
lists every account whose NAME or DBA would now come out differently from 5_results_<tag>.csv.
Note: 3_build.jsonl holds the latest build; if evidence was rebuilt since that tag ran, differences can come from it.
"""
import sys

import pandas as pd

import finish
import run
from common import DATA, txt


def replay(batch, tag):
    folder = DATA / 'runs' / batch
    saved = pd.read_csv(folder / f'5_results_{tag}.csv', dtype=str, keep_default_na=False).set_index('account_id')
    answers = {r['account_id']: r['answer'] for r in run.read_jsonl(folder / f'4_ai_{tag}.jsonl') if 'answer' in r}
    built = {r['account_id']: r for r in run.read_jsonl(folder / '3_build.jsonl')}
    acc = run.load_accounts(folder, None)
    diffs, n = [], 0
    for _, a in acc.iterrows():
        aid = a.account_id
        if aid not in answers or aid not in built or aid not in saved.index or a.fields == 'none':
            continue
        n += 1
        new = finish.finalize(a, built[aid]['evidence'], built[aid]['endings'], answers[aid])
        old = saved.loc[aid]
        was, now = (txt(old.new_name), txt(old.new_dba)), (txt(new['new_name']), txt(new['new_dba']))
        if was != now:
            diffs.append((a['name'], ' / '.join(was), ' / '.join(now)))
    return n, diffs


if __name__ == '__main__':
    pairs = [p.split(':') for p in sys.argv[1:]] or \
            [(f.parent.name, f.stem.split('_')[-1]) for f in sorted((DATA / 'runs').glob('*/5_results_*.csv'))]
    total = 0
    for batch, tag in pairs:
        n, diffs = replay(batch, tag)
        total += len(diffs)
        print(f'{batch}:{tag}  {n:,} accounts replayed, {len(diffs)} differ')
        for name, old, new in diffs:
            print(f'   {name}  |  was: {old}  |  now: {new}')
    print(f'{total} differences in all')

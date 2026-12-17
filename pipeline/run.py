"""Account-name cleanup, run in steps. Each step saves its output in data/runs/<batch>/ and can be re-run on its own.

  store    match accounts to FMCSA + Overture records (match.py), 10,000 at a time      -> 1_store.parquet
  fetch    Google searches (search.py) and own-website home pages (websites.py); paid, cached in data/cache.sqlite.
           Optional, off by default: --max-websearch N adds an AI web search (websearch.py) for accounts where nothing
           tied but there is a real name and street - meant as a separate pass after the main run
  build    evidence, candidate names, legal endings and the AI request per account
           (no network: everything comes from the store result and the cache)          -> 3_build.jsonl
  ai       one AI call per account (ai.py), in parallel; resumes where it stopped        -> 4_ai_<tag>.jsonl
  finish   proof check, legal endings, spelling (finish.py, code only)                   -> 5_results_<tag>.csv
           and the CRM write-back, one row per field                                       -> 6_writeback_<tag>.csv
                                                                                            + data/writeback.sqlite

Before any step, flags.py decides which fields are open for update (NAME, DBA, both or neither). Accounts with
neither (booked deals, or a person's name with no DBA) are not matched, searched or sent to the AI; finish still
lists them.

Examples
  python pipeline/run.py pilot --accounts-file data/batch_ids/pilot_ids.csv --max-credits 3000 --max-scrapes 300
  python pipeline/run.py pilot ai finish --tag B        (a second AI run on the same evidence)
  python pipeline/run.py pilot finish --tag B           (after changing a rule in finish.py: no AI cost)
"""
import argparse, hashlib, json, os, sqlite3, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from dotenv import load_dotenv

from common import connect, DATA, ROOT
load_dotenv(ROOT / '.env')
import ai
import evidence as E
import finish
import flags
import match
import names
import search
import websearch
import websites

STEPS = ['store', 'fetch', 'build', 'ai', 'finish']
CHUNK = 10_000


def log(msg, t0=[time.time()]):
    print(f'[{time.time() - t0[0]:6.0f}s] {msg}', flush=True)


def read_jsonl(path):
    return [json.loads(l) for l in open(path, encoding='utf-8')] if path.exists() else []


# ---------------------------------------------------------------- run record
def write_manifest(folder, args):
    """Append one line per run to <batch>/runs.jsonl: when, what, with which code, prompt, model and input files
    (the store's build log stands for the store), so any result can be traced to the rules in force.
    Fingerprints are short SHA-256 hashes."""
    h = lambda b: hashlib.sha256(b).hexdigest()[:12]
    code = sorted(p for p in (ROOT / 'pipeline').rglob('*') if p.suffix in ('.py', '.sql'))
    try:
        commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = bool(subprocess.run(['git', 'status', '--porcelain', 'pipeline'], cwd=ROOT, capture_output=True,
                                    text=True).stdout.strip()) if commit else None
    except OSError:
        commit, dirty = '', None
    stamp = lambda p: {'file': p.name, 'bytes': p.stat().st_size,
                       'modified': time.strftime('%Y-%m-%d %H:%M', time.localtime(p.stat().st_mtime))}
    rec = {'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'batch': folder.name, 'steps': args.steps, 'tag': args.tag,
           'settings': {k: v for k, v in vars(args).items() if k not in ('batch', 'steps', 'tag')},
           'git_commit': commit, 'uncommitted_changes': dirty,
           'code_fingerprint': h(b''.join(p.read_bytes() for p in code)),
           'prompt_fingerprint': h((ai.PROMPT + json.dumps(ai.SCHEMA, sort_keys=True)).encode()),
           'ai_model': os.environ.get('AZURE_OPENAI_DEPLOYMENT'),
           'inputs': [stamp(p) for p in [DATA / 'account_name_fixing_records.csv', DATA / 'evidence_store_build_log.txt',
                                         *sorted((DATA / 'sources').glob('*.*'))] if p.exists()]}
    with open(folder / 'runs.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec) + '\n')


# ---------------------------------------------------------------- accounts
def load_accounts(folder, accounts_file):
    """The batch's accounts, with their flags. A new batch is cut from the full extract by an ID list."""
    f = folder / 'accounts.csv'
    if not f.exists():
        if not accounts_file:
            sys.exit(f'{folder.name} is a new batch: give --accounts-file')
        ids = set(pd.read_csv(accounts_file, dtype=str).account_id.str.upper())
        acc = pd.read_csv(DATA / 'account_name_fixing_records.csv', dtype=str)
        folder.mkdir(parents=True, exist_ok=True)
        acc[acc.account_id.str.upper().isin(ids)].to_csv(f, index=False)
    acc = flags.prepare(pd.read_csv(f, dtype=str, keep_default_na=False))
    return acc.assign(industry=acc.industry_types).reset_index(drop=True)


def with_ai(acc):
    """The accounts the AI works on: at least one field is open for update."""
    return acc[acc.use_ai_name | acc.use_ai_dba].reset_index(drop=True)


def staged(folder, acc):
    """Per account: (account, store evidence with IDs, Known keys, own domains). Cheap; rebuilt by fetch and build."""
    out = pd.read_parquet(folder / '1_store.parquet')
    by_acc = dict(tuple(out.groupby('account_id')))
    rows = []
    for _, a in acc.iterrows():
        mine = by_acc.get(a.account_id, out.iloc[:0])
        crowded = E.crowded_address(mine)
        store_ev = E.store_evidence(mine, crowded)
        for n, e in enumerate(store_ev, 1):
            e['id'] = f'E{n}'
        rows.append((a, store_ev, crowded))
    rec_keys, shared_n = E.lookup_keys(connect(), acc, [ev for _, ev, _ in rows])
    staged_rows = []
    for a, store_ev, crowded in rows:
        known = E.Known(a, store_ev, rec_keys, shared_n, crowded)
        staged_rows.append((a, store_ev, known, sorted(known.own_domains())[:2]))
    return staged_rows


# ---------------------------------------------------------------- steps
def step_store(folder, acc, args):
    parts = []
    for n in range(0, len(acc), CHUNK):
        parts.append(match.run(acc.iloc[n:n + CHUNK], E.STORE_SOURCES))
        log(f'store: {min(n + CHUNK, len(acc)):,}/{len(acc):,} accounts matched')
    pd.concat(parts).reset_index(drop=True).to_parquet(folder / '1_store.parquet', index=False)


def step_fetch(folder, acc, args):
    st = staged(folder, acc)
    domains = {d for *_, ds in st for d in ds}
    pages, scrapes = websites.read_sites(domains, args.max_scrapes)
    log(f'fetch: own sites {len(pages):,}/{len(domains):,} domains read or known dead, {scrapes} Serper page fetches')
    serper = search.Serper(args.max_credits, allow_new=args.max_credits > 0)
    ws = websearch.WebSearch(args.max_websearch)

    def one(row):
        a, store_ev, known, doms = row
        web_ev, _ = search.search_evidence(a, known, serper)
        site_ev = E.site_evidence(a, known, {d: pages[d] for d in doms if d in pages})
        if websearch.eligible(a, store_ev + site_ev + web_ev):
            return ws(a) is not None
        return None

    with ThreadPoolExecutor(args.search_workers) as pool:
        res = []
        for n, r in enumerate(pool.map(one, st), 1):
            res.append(r)
            if n % 500 == 0:
                log(f'fetch: searched {n:,}/{len(st):,}, {serper.used} credits, {ws.used} AI web searches')
    log(f'fetch: searches done, {serper.used} new Serper credits; AI web search for {sum(r is not None for r in res):,} '
        f'accounts ({ws.used} new calls, {sum(r is False for r in res):,} without an answer)')
    if serper.error:              # never let the AI decide accounts on half their evidence
        sys.exit(f'STOPPED: Google searching failed ({serper.error}). Fix the cause and run the same command again: '
                 f'saved searches are reused, only the missing ones are paid for.')


def step_build(folder, acc, args):
    st = staged(folder, acc)
    pages = websites.read_sites({d for *_, ds in st for d in ds}, 0)[0]    # cache only
    serper = search.Serper()                                                 # cache only
    ws = websearch.WebSearch()                                               # cache only
    missing = 0
    with open(folder / '3_build.jsonl', 'w', encoding='utf-8') as f:
        for a, store_ev, known, doms in st:
            site_ev = E.site_evidence(a, known, {d: pages[d] for d in doms if d in pages})
            web_ev, used = search.search_evidence(a, known, serper)
            missing += any(not ok for _, _, ok in used)
            ev = store_ev + site_ev + web_ev
            if websearch.eligible(a, ev):
                ans = ws(a)
                ev += websearch.websearch_evidence(a, known, ans)
                used.append(('ai web search', '', ans is not None))
            for n, e in enumerate(ev, 1):
                e['id'] = f'E{n}'
                e.pop('_page', None)
            groups = E.group_names(ev)
            endings = names.legal_endings(a, ev, groups)
            f.write(json.dumps({'account_id': a.account_id, 'evidence': ev, 'groups': groups, 'endings': endings,
                                'searches': [s for s, _, ok in used if ok],
                                'request': ai.build_request(a, ev, groups, endings, args.effort)}, default=str) + '\n')
    log(f'build: {len(st):,} requests written' + (f'; {missing:,} accounts lack a search (run fetch)' if missing else ''))


def step_ai(folder, acc, args):
    out = folder / f'4_ai_{args.tag}.jsonl'
    done = {r['account_id'] for r in read_jsonl(out) if 'answer' in r}
    todo = [b for b in read_jsonl(folder / '3_build.jsonl') if b['account_id'] not in done]
    log(f'ai: {len(todo):,} to decide ({len(done):,} already done), {args.workers} at once')
    cl, lock, n, cost = ai.client(), threading.Lock(), [0], [0.0]

    def one(b):
        try:
            ans, c = ai.call(cl, b['request'])
            rec = {'account_id': b['account_id'], 'answer': ans, 'cost': c}
        except Exception as ex:                 # one failed call must not stop the run; re-running 'ai' retries it
            rec, c = {'account_id': b['account_id'], 'error': str(ex)[:300]}, 0.0
        with lock:
            f.write(json.dumps(rec) + '\n'); f.flush()
            n[0] += 1; cost[0] += c
            if n[0] % 25 == 0 or n[0] == len(todo):
                log(f'ai: {n[0]:,}/{len(todo):,}  ${cost[0]:.3f}')

    with open(out, 'a', encoding='utf-8') as f, ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(one, todo))
    recs = read_jsonl(out)
    failed = {r['account_id'] for r in recs if 'error' in r} - {r['account_id'] for r in recs if 'answer' in r}
    log(f'ai: done, ${cost[0]:.3f}' + (f'; {len(failed)} failed calls (re-run ai to retry them)' if failed else ''))


def step_finish(folder, acc, args):
    answers = {}
    for r in read_jsonl(folder / f'4_ai_{args.tag}.jsonl'):
        if 'answer' in r or r['account_id'] not in answers:     # a later success replaces an earlier failure
            answers[r['account_id']] = r
    builds = {b['account_id']: b for b in read_jsonl(folder / '3_build.jsonl')}
    rows = []
    for _, a in acc.iterrows():
        b, r = builds.get(a.account_id), answers.get(a.account_id)
        if a.fields == 'none':
            row = finish.skipped(a)
        elif r and 'answer' in r:
            row = finish.finalize(a, b['evidence'], b['endings'], r['answer'])
        else:
            row = finish.skipped(a, 'error' if r else 'not_decided', (r or {}).get('error'))
        row['searches'] = ', '.join(b['searches']) if b else None
        rows.append(row)
    res = pd.DataFrame(rows)
    path = folder / f'5_results_{args.tag}.csv'
    res.to_csv(path, index=False, encoding='utf-8-sig')
    wb = pd.DataFrame([w for row in rows for w in finish.writeback_rows(row)])
    wb.insert(0, 'run', f'{folder.name}/{args.tag}')
    wb['decided_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    wb.to_csv(folder / f'6_writeback_{args.tag}.csv', index=False, encoding='utf-8-sig')
    save_writeback(wb)
    log(f'finish: {len(res):,} accounts -> {path.relative_to(ROOT)}; '
        f'{int(wb.write.sum()):,} field values to write -> 6_writeback_{args.tag}.csv and writeback.sqlite')
    print(pd.crosstab(res.fields, res.name_decision).to_string(), '\n')
    print(pd.crosstab(res.fields, res.dba_decision).to_string())


def save_writeback(wb):
    """Every run's field decisions in one table (re-running a run/tag replaces its rows), so the CRM write-back can
    pick the run it uses."""
    with sqlite3.connect(DATA / 'writeback.sqlite') as db:
        db.execute("""CREATE TABLE IF NOT EXISTS field_decision (run TEXT, account_id TEXT, crm_field TEXT, crm_value TEXT,
                      new_value TEXT, write INTEGER, decision TEXT, fields TEXT, evidence TEXT, note TEXT, reason TEXT,
                      decided_at TEXT, PRIMARY KEY (run, account_id, crm_field))""")
        db.execute('DELETE FROM field_decision WHERE run = ?', (wb.run.iloc[0],))
        db.executemany(f'INSERT INTO field_decision ({",".join(wb.columns)}) VALUES ({",".join("?" * len(wb.columns))})',
                       wb.astype(object).where(wb.notna(), None).itertuples(index=False))


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('batch', help='folder name under data/runs/')
    ap.add_argument('steps', nargs='*', default=STEPS, help=f'any of {STEPS} (default: all, in order)')
    ap.add_argument('--accounts-file', help='CSV with an account_id column (new batch only)')
    ap.add_argument('--max-credits', type=int, default=0, help='new Serper searches allowed (0 = cached only)')
    ap.add_argument('--max-websearch', type=int, default=0, help='new AI web searches allowed (fallback; 0 = cached only)')
    ap.add_argument('--max-scrapes', type=int, default=0, help='Serper page fetches allowed for unreadable sites')
    ap.add_argument('--search-workers', type=int, default=8)
    ap.add_argument('--workers', type=int, default=16, help='AI calls at once')
    ap.add_argument('--effort', default='medium', choices=['low', 'medium', 'high'], help='AI reasoning effort')
    ap.add_argument('--tag', default='A', help='name of the AI run (to compare runs on the same evidence)')
    args = ap.parse_args()
    if set(args.steps) - set(STEPS):
        sys.exit(f'unknown step(s) {sorted(set(args.steps) - set(STEPS))}; steps are {STEPS}')
    folder = DATA / 'runs' / args.batch
    acc = load_accounts(folder, args.accounts_file)
    write_manifest(folder, args)
    log(f'batch {args.batch}: {len(acc):,} accounts; steps {", ".join(args.steps)}')
    log('fields open for update (accounts): ' + ', '.join(f'{k} {v:,}' for k, v in acc.fields.value_counts().items()))
    for step in STEPS:
        if step in args.steps:
            globals()[f'step_{step}'](folder, acc if step == 'finish' else with_ai(acc), args)


if __name__ == '__main__':
    main()

"""Local JUnit history, retry evidence and CI gates. Python 3.10+."""
import argparse
import collections
import datetime
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import uuid
import xml.etree.ElementTree as ET


def tag(element):
    return element.tag.rsplit('}', 1)[-1]


def parse_report(path):
    with path.open('rb') as f:
        blob = f.read(16 * 1024 * 1024 + 1)
    if len(blob) > 16 * 1024 * 1024:
        raise ValueError(f'{path.name} exceeds 16 MiB')
    text = blob.decode('utf-8-sig')
    if '\0' in text or re.search(r'<!DOCTYPE|<!ENTITY', text, re.I):
        raise ValueError('Use UTF-8 JUnit XML without a DTD or entities')
    root = ET.fromstring(text)
    if tag(root) not in ('testsuite', 'testsuites'):
        raise ValueError(f'Expected JUnit XML in {path.name}')
    todo = [(root, ())]
    while todo:
        node, suites = todo.pop()
        kind = tag(node)
        if kind in ('testsuite', 'testsuites'):
            if kind == 'testsuite':
                suites = (*suites, node.get('name', ''))
            if len(suites) > 32:
                raise ValueError('Too many nested suites')
            todo.extend((child, suites) for child in reversed(node))
            continue
        if kind != 'testcase':
            continue
        name = node.get('name', '').strip()
        if not name:
            raise ValueError('A testcase is missing its name')
        key = json.dumps([suites, node.get('classname', ''), name], ensure_ascii=False)
        if len(key) > 4096:
            raise ValueError('Test identity exceeds 4096 characters')
        tags = collections.Counter(map(tag, node))
        elapsed = float(node.get('time') or 0)
        if not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError('Test times must be finite and nonnegative')
        if tags['skipped'] or node.get('status') in ('notrun', 'disabled'):
            yield key, (0, 0, 1, 0)
            continue
        failed = bool(tags['failure'] or tags['error'])
        retries = sum(tags[t] for t in ('flakyFailure', 'flakyError', 'rerunFailure', 'rerunError'))
        yield key, (int(not failed), int(failed) + retries, 0, elapsed)


def collect(paths):
    files = set()
    for path in paths:
        if path.is_dir():
            files.update(p.resolve() for p in path.rglob('*.xml') if p.is_file())
        else:
            files.add(path.resolve())
    rows = collections.defaultdict(lambda: [0, 0, 0, 0.0])
    for path in sorted(files):
        for key, values in parse_report(path):
            for i, count in enumerate(values):
                rows[key][i] += count
    if not rows:
        raise ValueError('No JUnit test cases found. Check the report path.')
    return dict(rows)


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.executescript("""
        PRAGMA trusted_schema = OFF;
        CREATE TABLE IF NOT EXISTS runs (
          seq INTEGER PRIMARY KEY, scope TEXT, run TEXT, revision TEXT, created TEXT,
          UNIQUE(scope,run)
        );
        CREATE TABLE IF NOT EXISTS results (
          seq INTEGER, test TEXT, passed INTEGER, failed INTEGER,
          skipped INTEGER, seconds REAL, PRIMARY KEY(seq,test)
        );
        CREATE INDEX IF NOT EXISTS scope_seq ON runs(scope, seq);
    """)
    return db


def record(db, scope, run, revision, rows):
    if not run.strip() or not scope.strip():
        raise ValueError('Scope and run ID cannot be blank')
    with db:
        db.execute('BEGIN IMMEDIATE')
        prev = db.execute('SELECT seq,revision FROM runs WHERE scope=? AND run=?',
                          (scope, run)).fetchone()
        if prev:
            saved = {k: vals for k, *vals in db.execute(
                'SELECT test,passed,failed,skipped,seconds FROM results WHERE seq=?', (prev[0],))}
            if prev[1] != revision or saved != rows:
                raise ValueError('Run ID already used with different results. Choose a new run ID.')
            return False
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
        seq = db.execute('INSERT INTO runs(scope,run,revision,created) VALUES (?,?,?,?)',
                         (scope, run, revision, now)).lastrowid
        db.executemany('INSERT INTO results VALUES (?,?,?,?,?,?)',
                       ((seq, key, *counts) for key, counts in rows.items()))
    return True


def classify(observations):
    outcomes = collections.defaultdict(set)
    all_results = set()
    for seq, run, revision, passed, failed, skipped, seconds in observations:
        bucket = ('revision', revision) if revision else ('run', seq)
        if passed:
            outcomes[bucket].add('pass')
            all_results.add('pass')
        if failed:
            outcomes[bucket].add('fail')
            all_results.add('fail')
    mixed = [str(key[1]) if key[0] == 'revision' else 'within run'
             for key, values in outcomes.items() if len(values) == 2]
    if mixed:
        return 'Flaky', mixed
    if len(all_results) == 2:
        return 'Mixed', []
    if 'fail' in all_results:
        return 'Failing', []
    return ('Passing' if all_results else 'Skipped'), []


def report(db, scope, window):
    if not 1 <= window <= 1000:
        raise ValueError('Window must be 1 to 1000 runs')
    runs = db.execute('SELECT seq,run,revision,created FROM runs WHERE scope=? '
                      'ORDER BY seq DESC LIMIT ?', (scope, window + 1)).fetchall()
    if not runs:
        raise ValueError('No history for this scope. Record JUnit reports first.')
    current = runs[:window]
    series = collections.defaultdict(list)
    for seq, run, revision, _ in reversed(runs):
        for test, *counts in db.execute(
                'SELECT test,passed,failed,skipped,seconds FROM results WHERE seq=?', (seq,)):
            series[test].append((seq, run, revision, *counts))
    tests = []
    order = ['Flaky', 'Mixed', 'Failing', 'Passing', 'Skipped']
    for key, history in series.items():
        obs = [r for r in history if r[0] >= current[-1][0]]
        if not obs:
            continue
        label, evidence = classify(obs)
        before = classify([r for r in history if r[0] < current[0][0]])[0]
        passed, failed, skipped, seconds = (sum(r[i] for r in obs) for i in range(3, 7))
        suites, cls, name = json.loads(key)
        trail = ['±' if p and f else 'F' if f else 'P' if p else '–'
                 for _, _, _, p, f, _, _ in obs]
        tests.append(dict(name=name, classname=cls, suites=suites, status=label,
                          new=label == 'Flaky' and before != 'Flaky',
                          passed=passed, failed=failed, skipped=skipped,
                          rate=round(100 * failed / (passed + failed), 1) if passed + failed else None,
                          seconds=round(seconds, 3), evidence=evidence, trail=''.join(trail),
                          lastRun=obs[-1][1],
                          observations=[dict(run=r[1], revision=r[2], passed=r[3], failed=r[4],
                                             skipped=r[5], seconds=round(r[6], 3)) for r in obs]))
    tests.sort(key=lambda t: (order.index(t['status']), not t['new'], -t['failed'], t['name']))
    counts = {s: sum(t['status'] == s for t in tests) for s in order}
    return dict(scope=scope, runs=len(current), latest=current[0][1], counts=counts,
                new=sum(t['new'] for t in tests), tests=tests)


def fullname(t):
    return ' / '.join(filter(None, [*t['suites'], t['classname'], t['name']]))


def markdown(data):
    def safe(s):
        return re.sub(r'([^\w .-])', lambda m: '&#'+str(ord(m[1]))+';', s)
    lines = ['## FlakeGuard', '', f"**{data['runs']} run{'s' if data['runs'] != 1 else ''}** · {len(data['tests'])} tests · "
             f"{data['counts']['Flaky']} flaky · {data['new']} new · "
             f"{data['counts']['Mixed']} mixed · {data['counts']['Failing']} failing", '',
             '| Test | Signal | Failed / attempts | Recent |', '| --- | --- | ---: | --- |']
    for t in data['tests'][:100]:
        label = t['status'] + (' (new)' if t['new'] else '')
        lines.append(f"| {safe(fullname(t)[:140])} | {label} | {t['failed']} / "
                     f"{t['failed']+t['passed']} | {t['trail'][-15:]} |")
    lines.extend(['', 'P pass · F fail · ± both · – skipped. Showing up to 100 tests.'])
    return '\n'.join(lines)+'\n'


def dashboard(data):
    template = Path(__file__).with_name('dashboard.html').read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=True).replace('<', r'\u003c').replace('>', r'\u003e')
    return template.replace('NONCE', secrets.token_hex(20)).replace('REPORT_JSON', payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['record', 'report'])
    parser.add_argument('--db', type=Path, default=Path('.flakeguard/history.sqlite'))
    parser.add_argument('--scope', default='default')
    parser.add_argument('--run-id', default=uuid.uuid4().hex)
    parser.add_argument('--revision', default='')
    parser.add_argument('--window', type=int, default=30)
    parser.add_argument('--format', choices=['markdown', 'json', 'html'], default='markdown')
    parser.add_argument('--fail-on', choices=['none', 'new', 'any'], default='none')
    parser.add_argument('paths', type=Path, nargs='*')
    opts = parser.parse_intermixed_args(argv)
    if opts.command == 'report' and opts.paths:
        parser.error('report reads the database. Use record to import XML files.')
    if not 1 <= opts.window <= 1000:
        parser.error('--window must be between 1 and 1000')
    rows = collect(opts.paths) if opts.command == 'record' else None
    if rows is None and not opts.db.is_file():
        raise ValueError('No history yet. Record a JUnit report first.')
    db = connect(opts.db)
    try:
        if rows is not None:
            record(db, opts.scope, opts.run_id, opts.revision.strip(), rows)
        data = report(db, opts.scope, opts.window)
    finally:
        db.close()
    output = dict(markdown=markdown, json=json.dumps, html=dashboard)[opts.format]
    sys.stdout.write(output(data)+'\n')
    gate = {'new': data['new'], 'any': data['counts']['Flaky'], 'none': 0}
    return 1 if gate[opts.fail_on] else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, sqlite3.Error, ValueError, ET.ParseError, OverflowError) as error:
        print(f'FlakeGuard · {error}', file=sys.stderr)
        sys.exit(2)

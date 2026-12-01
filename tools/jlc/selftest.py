#!/usr/bin/env python3
"""Proves that the export safeguards work. Everything happens on temporary copies of the
Wi-Fi bridge board in a throw-away git repo; the real board files are never touched.

  python3 tools/jlc/selftest.py

Expected: a clean copy passes; a copy with one zone fill removed fails check b; a copy with a
changed LCSC field fails check e (and f is unaffected); a copy with an uncommitted file fails check a.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
BOARD = 'wifi-bridge'
BDIR = 'pcb/wifi-bridge'
PCB = BDIR + '/wifi-bridge.kicad_pcb'


def git(tmp, *args):
    subprocess.run(['git', '-c', 'user.name=selftest', '-c', 'user.email=selftest@example.invalid',
                    '-C', tmp] + list(args), check=True, capture_output=True)


def make_repo(tmp):
    ig = shutil.ignore_patterns('*.3dshapes', '*-backups', 'out', 'jlc', 'fab', '*.kicad_prl', '*.lck', 'tools')
    shutil.copytree(os.path.join(ROOT, BDIR), os.path.join(tmp, BDIR), ignore=ig)
    shutil.copytree(os.path.join(ROOT, 'pcb', 'libs'), os.path.join(tmp, 'pcb', 'libs'), ignore=ig)
    shutil.copytree(HERE, os.path.join(tmp, 'tools', 'jlc'), ignore=shutil.ignore_patterns('__pycache__'))
    git(tmp, 'init', '-q')
    git(tmp, 'add', '-A')
    git(tmp, 'commit', '-q', '-m', 'base')


def block_end(text, start):
    depth, i = 0, start
    while True:
        c = text[i]
        depth += (c == '(') - (c == ')')
        i += 1
        if depth == 0:
            return i


def remove_one_zone_fill(path):
    text = open(path).read()
    for m in re.finditer(r'\n\t\(zone\b', text):
        start = text.index('(', m.start())
        end = block_end(text, start)
        zone = text[start:end]
        if '(filled_polygon' not in zone:
            continue
        new, pos = zone, 0
        while True:
            k = new.find('(filled_polygon', pos)
            if k < 0:
                break
            new = new[:k] + new[block_end(new, k):]
        text = text[:start] + new + text[end:]
        open(path, 'w').write(text)
        return
    raise SystemExit('selftest: no filled zone found to modify')


def change_lcsc(path):
    text = open(path).read()
    new, n = re.subn(r'(\(property "LCSC" ")C\d+(")', r'\1C999999999\2', text, count=1)
    if n != 1:
        raise SystemExit('selftest: no LCSC property found to modify')
    open(path, 'w').write(new)


def run_export(tmp):
    r = subprocess.run([os.path.join(tmp, 'tools', 'jlc', 'jlc-export'), BOARD, '--out', os.path.join(tmp, 'fab')],
                       capture_output=True, text=True)
    return r.returncode, r.stdout


def status_of(out, cid):
    m = re.search(r'^\[(PASS|FAIL)\] %s ' % cid, out, re.M)
    return m.group(1) if m else None


def scenario(name, mutate, commit, expect):
    tmp = tempfile.mkdtemp(prefix='jlc-selftest-')
    try:
        make_repo(tmp)
        mutate(tmp)
        if commit:
            git(tmp, 'add', '-A')
            git(tmp, 'commit', '-q', '-m', 'mutation')
        code, out = run_export(tmp)
        problems = []
        for cid, want in expect.items():
            got = status_of(out, cid)
            if got != want:
                problems.append('check %s: expected %s, got %s' % (cid, want, got))
        want_code = 1 if 'FAIL' in expect.values() else 0
        if code != want_code:
            problems.append('exit code %d, expected %d' % (code, want_code))
        fab = os.path.join(tmp, 'fab', BOARD)
        if want_code == 1:
            if not os.path.exists(os.path.join(fab, 'checks-failed.txt')):
                problems.append('no checks-failed.txt written')
            leftovers = [d for d in os.listdir(fab) if d != 'checks-failed.txt'] if os.path.isdir(fab) else []
            if leftovers:
                problems.append('fab files were written despite the failure: %s' % leftovers)
        print('%-4s %s' % ('ok' if not problems else 'FAIL', name))
        for p in problems:
            print('       ' + p)
        return not problems
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dirty(tmp):
    with open(os.path.join(tmp, BDIR, 'stray-note.txt'), 'w') as f:
        f.write('uncommitted\n')


def main():
    ok = [
        scenario('clean copy passes every check', lambda t: None, False,
                 {'a': 'PASS', 'b': 'PASS', 'c': 'PASS', 'd': 'PASS', 'e': 'PASS', 'f': 'PASS', 'i': 'PASS'}),
        scenario('(i) one zone fill removed fails check b', lambda t: remove_one_zone_fill(os.path.join(t, PCB)),
                 True, {'a': 'PASS', 'b': 'FAIL'}),
        scenario('(ii) changed LCSC field fails check e', lambda t: change_lcsc(os.path.join(t, PCB)),
                 True, {'a': 'PASS', 'e': 'FAIL'}),
        scenario('(iii) dirty git state fails check a', dirty, False, {'a': 'FAIL'}),
    ]
    print('selftest %s' % ('PASSED' if all(ok) else 'FAILED'))
    return 0 if all(ok) else 1


if __name__ == '__main__':
    sys.exit(main())

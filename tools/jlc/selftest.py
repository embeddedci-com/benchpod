#!/usr/bin/env python3
"""Proves that the export safeguards work. Everything happens on temporary copies of the
Wi-Fi bridge board in a throw-away git repo; the real board files are never touched.

  python3 tools/jlc/selftest.py

Expected: a clean copy passes; a copy with one zone fill removed fails check b; a copy with a
changed LCSC field fails check e (and f is unaffected); a copy with an uncommitted file fails check a;
exported gerbers with the copper pours stripped from one layer fail the pour check, and a CPL or
drill file with another origin than the gerbers fails the origin check (both part of check i); a moved
connector fails check k, unless boards.json accepts exactly that move.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
BOARD = 'wifi-bridge'
BDIR = 'pcb/wifi-bridge'
PCB = BDIR + '/wifi-bridge.kicad_pcb'

sys.path.insert(0, HERE)
import gerber_pour  # noqa: E402

with open(os.path.join(HERE, 'boards.json')) as _f:
    PREVIOUS = json.load(_f)['boards'][BOARD]['previous']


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
    git(tmp, 'tag', PREVIOUS)      # the untouched copy is the previous version for check k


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


def move_connector(tmp, accept=None):
    """Moves J2 (Tag-Connect pads) by 0.05 mm; accept is the text to accept in boards.json."""
    path = os.path.join(tmp, PCB)
    text = open(path).read()
    ref = text.index('(property "Reference" "J2"')
    start = text.rindex('\n\t(footprint ', 0, ref)
    m = re.compile(r'\n\t\t\(at ([-0-9.]+) ').search(text, start)
    text = text[:m.start(1)] + '%g' % (float(m.group(1)) + 0.05) + text[m.end(1):]
    open(path, 'w').write(text)
    if accept:
        cfgp = os.path.join(tmp, 'tools', 'jlc', 'boards.json')
        cfg = json.load(open(cfgp))
        cfg['boards'][BOARD]['accepted']['connector_changes'] = {'J2': accept}
        json.dump(cfg, open(cfgp, 'w'))


def connector_scenario():
    """A moved connector fails check k; the printed text accepts that move and no other."""
    name = '(v) moved connector fails check k until that exact move is accepted'
    problems, line = [], None
    for step in ('moved', 'accepted', 'other move accepted'):
        accept = {'moved': None, 'accepted': line, 'other move accepted': 'moved +1.000, +0.000 mm'}[step]
        tmp = tempfile.mkdtemp(prefix='jlc-selftest-')
        try:
            make_repo(tmp)
            move_connector(tmp, accept)
            git(tmp, 'add', '-A')
            git(tmp, 'commit', '-q', '-m', 'mutation')
            _, out = run_export(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        want = 'PASS' if step == 'accepted' else 'FAIL'
        if status_of(out, 'k') != want:
            problems.append('%s: check k expected %s, got %s' % (step, want, status_of(out, 'k')))
        if step == 'moved':
            m = re.search(r'^\s+J2: (moved \+0\.050, .*)$', out, re.M)
            if not m:
                problems.append('the J2 move was not reported')
                break
            line = m.group(1)
    print('%-4s %s' % ('ok' if not problems else 'FAIL', name))
    for p in problems:
        print('       ' + p)
    return not problems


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


def pour_scenario():
    """Exports a clean copy, then checks that the pour check accepts the real gerbers and rejects
    them once the filled areas of one layer are removed or cut down."""
    name = '(iv) missing copper pour or a wrong origin in the output fails check i'
    tmp = tempfile.mkdtemp(prefix='jlc-selftest-')
    try:
        make_repo(tmp)
        code, out = run_export(tmp)
        problems = []
        zips = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(tmp, 'fab')) for f in fs
                if f.endswith('-gerbers.zip')]
        if code != 0 or not zips:
            problems.append('clean export failed (exit %d)' % code)
        else:
            if 'copper pours are in the gerbers: B.Cu' not in out:
                problems.append('the export did not report the pour check')
            text = {}
            with zipfile.ZipFile(zips[0]) as z:
                for n in z.namelist():
                    for layer in ('F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'):
                        if ('-%s.' % layer.replace('.', '_')) in n:
                            text[layer] = z.read(n).decode('latin1')
            area = {l: gerber_pour.region_area_mm2(t)[0] for l, t in text.items()}
            if len(area) != 4 or min(area.values()) < 100:
                problems.append('unexpected pour areas in the real gerbers: %s' % area)
            if gerber_pour.pour_problems(area, text)[0]:
                problems.append('real gerbers rejected: %s' % gerber_pour.pour_problems(area, text)[0])
            stripped = dict(text, **{'In1.Cu': re.sub(r'G36\*.*?G37\*', '', text.get('In1.Cu', ''), flags=re.S)})
            if not any('In1.Cu' in p for p in gerber_pour.pour_problems(area, stripped)[0]):
                problems.append('a layer with no filled areas was accepted')
            regions = re.findall(r'G36\*.*?G37\*', text.get('F.Cu', ''), flags=re.S)
            biggest = max(regions, key=len) if regions else ''
            cut = dict(text, **{'F.Cu': text.get('F.Cu', '').replace(biggest, '', 1)})
            if not any('F.Cu' in p for p in gerber_pour.pour_problems(area, cut)[0]):
                problems.append('a layer that lost its largest filled area was accepted')
            # coordinate frame: gerbers, drill files and CPL must share one origin
            with zipfile.ZipFile(zips[0]) as z:
                edge = [z.read(n).decode('latin1') for n in z.namelist() if '-Edge_Cuts.' in n][0]
                drills = {n: z.read(n).decode('latin1') for n in z.namelist() if n.endswith('.drl')}
            ext = gerber_pour.gerber_extents(edge)
            cplf = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(tmp, 'fab')) for f in fs
                    if f.endswith('-cpl-jlc.csv')][0]
            rows = [l.split(',') for l in open(cplf).read().split('\n')[1:] if l]
            cpl = [(r[0], float(r[1][:-2]), float(r[2][:-2])) for r in rows]
            if 'share one origin' not in out:
                problems.append('the export did not report the origin check')
            if gerber_pour.frame_problems(edge, drills, cpl, ext)[0]:
                problems.append('real files rejected by the origin check: %s'
                                % gerber_pour.frame_problems(edge, drills, cpl, ext)[0])
            if not sum(len(gerber_pour.drill_points(t)) for t in drills.values()):
                problems.append('no holes read from the drill files')
            shifted = (ext[0], ext[1], ext[2] + 2.2, ext[3] + 2.2)
            if not gerber_pour.frame_problems(edge, drills, cpl, shifted)[0]:
                problems.append('a CPL written 2.2 mm off the gerber origin was accepted')
            if not gerber_pour.frame_problems(edge, {'x-PTH.drl': 'X%.3fY%.3f\n' % (ext[1] + 60, ext[3])}, cpl, ext)[0]:
                problems.append('a drill file with another origin was accepted')
            far = cpl + [('X1', ext[1] + 5, ext[2])]
            if not gerber_pour.frame_problems(edge, drills, far, ext)[0]:
                problems.append('a CPL part outside the gerber outline was accepted')
            missing = {l: t for l, t in text.items() if l != 'B.Cu'}
            if not any('B.Cu' in p for p in gerber_pour.pour_problems(area, missing)[0]):
                problems.append('a missing copper gerber was accepted')
        print('%-4s %s' % ('ok' if not problems else 'FAIL', name))
        for p in problems:
            print('       ' + p)
        return not problems
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ok = [
        scenario('clean copy passes every check', lambda t: None, False,
                 {'a': 'PASS', 'b': 'PASS', 'c': 'PASS', 'd': 'PASS', 'e': 'PASS', 'f': 'PASS', 'i': 'PASS', 'k': 'PASS'}),
        scenario('(i) one zone fill removed fails check b', lambda t: remove_one_zone_fill(os.path.join(t, PCB)),
                 True, {'a': 'PASS', 'b': 'FAIL'}),
        scenario('(ii) changed LCSC field fails check e', lambda t: change_lcsc(os.path.join(t, PCB)),
                 True, {'a': 'PASS', 'e': 'FAIL'}),
        scenario('(iii) dirty git state fails check a', dirty, False, {'a': 'FAIL'}),
        pour_scenario(),
        connector_scenario(),
    ]
    print('selftest %s' % ('PASSED' if all(ok) else 'FAILED'))
    return 0 if all(ok) else 1


if __name__ == '__main__':
    sys.exit(main())

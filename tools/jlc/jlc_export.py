#!/usr/bin/env python3
"""JLCPCB manufacturing export with mandatory safety checks.

Run it with KiCad's bundled Python (it needs pcbnew); tools/jlc/jlc-export does that for you:

  tools/jlc/jlc-export --list
  tools/jlc/jlc-export analog digital
  tools/jlc/jlc-export all            # every board that is not marked optional
  tools/jlc/jlc-export pogo-fixture   # optional boards only when named

All checks run first. Any FAIL means exit code 1 and no fab files (only checks-failed.txt).
The tool never writes to the KiCad files: checks run on temporary copies.
"""
import argparse
import csv
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, OrderedDict

import gerber_pour

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'boards.json')

try:
    import pcbnew
except ImportError:
    sys.exit('pcbnew not found: run this with KiCad\'s Python, e.g. via tools/jlc/jlc-export')

NM = 1e6  # pcbnew internal units per mm


# ----------------------------------------------------------------------------- helpers

def repo_root():
    out = subprocess.run(['git', '-C', HERE, 'rev-parse', '--show-toplevel'],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def run(cmd, cwd=None, check=True):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError('%s failed (%d): %s' % (' '.join(cmd[:4]), r.returncode,
                                                  (r.stderr or r.stdout)[-600:]))
    return r


def natural_key(ref):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', ref)]


def shown(path, root):
    rel = os.path.relpath(path, root)
    return path if rel.startswith('..') else rel


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_config():
    with open(CONFIG) as f:
        cfg = json.load(f)
    return cfg


class Report:
    """Collects check results for one board."""

    def __init__(self):
        self.items = []   # (id, name, status, [detail lines])

    def add(self, cid, name, ok, details=None, info=None):
        self.items.append((cid, name, 'PASS' if ok else 'FAIL', list(details or []), list(info or [])))
        return ok

    @property
    def failed(self):
        return any(i[2] == 'FAIL' for i in self.items)

    def text(self):
        lines = []
        for cid, name, status, details, info in self.items:
            lines.append('[%s] %s %s' % (status, cid, name))
            for d in details:
                lines.append('       ' + d)
            for d in info:
                lines.append('       (info) ' + d)
        return '\n'.join(lines)

    def summary(self):
        return OrderedDict((i[0] + ' ' + i[1], i[2]) for i in self.items)


# ----------------------------------------------------------------------------- temp project copy

COPY_IGNORE = shutil.ignore_patterns('*.3dshapes', '*-backups', '.history', 'out', 'jlc', 'fab',
                                     '*.lck', '*.kicad_prl', '_autosave-*', 'tools')


def make_temp_project(root, board, tmp):
    """Mirror pcb/<board dir> and pcb/libs into tmp so ${KIPRJMOD}/../libs paths resolve."""
    bdir = board['dir']
    shutil.copytree(os.path.join(root, bdir), os.path.join(tmp, bdir), ignore=COPY_IGNORE)
    libs = os.path.join(root, 'pcb', 'libs')
    if os.path.isdir(libs):
        shutil.copytree(libs, os.path.join(tmp, 'pcb', 'libs'), ignore=COPY_IGNORE)
    return os.path.join(tmp, bdir)


# ----------------------------------------------------------------------------- check a: git

def check_git(rep, root, board, allow_dirty):
    paths = [board['dir'], 'pcb/libs']
    st = run(['git', '-C', root, 'status', '--porcelain', '--'] + paths).stdout.splitlines()
    head = run(['git', '-C', root, 'rev-parse', 'HEAD']).stdout.strip()
    dirty = bool(st)
    if dirty and allow_dirty:
        rep.add('a', 'Git clean', True, ['DIRTY allowed by --allow-dirty (%d changed paths); outputs are marked DIRTY' % len(st)])
    elif dirty:
        rep.add('a', 'Git clean', False,
                ['uncommitted or untracked changes under %s:' % ', '.join(paths)] + ['  ' + s for s in st[:20]]
                + (['  ... %d more' % (len(st) - 20)] if len(st) > 20 else [])
                + ['commit them first (or use --allow-dirty for a trial export)'])
    else:
        rep.add('a', 'Git clean', True, ['HEAD %s' % head[:12]])
    return head, dirty


# ----------------------------------------------------------------------------- check b: zone fill

def zone_snapshot(brd):
    snap = {}
    for z in brd.Zones():
        if z.GetIsRuleArea():      # rule areas and keepouts are never filled
            continue
        name = z.GetZoneName() or z.GetNetname() or '(no net)'
        for layer in z.GetLayerSet().Seq():
            filled = z.IsFilled()
            area = z.GetFilledPolysList(layer).Area() / 1e12 if filled else 0.0
            snap[(z.m_Uuid.AsString(), brd.GetLayerName(layer))] = (name, filled, area)
    return snap


def check_zones(rep, pcb_path):
    brd = pcbnew.LoadBoard(pcb_path)
    before = zone_snapshot(brd)
    if not before:
        rep.add('b', 'Zone fill is current', True, ['no zones'])
        return
    filler = pcbnew.ZONE_FILLER(brd)       # works on the in-memory board only; never saved
    filler.Fill(brd.Zones())
    after = zone_snapshot(brd)
    bad = []
    for key, (name, filled, a0) in sorted(before.items(), key=lambda kv: kv[1][0]):
        _, _, a1 = after[key]
        layer = key[1]
        if not filled:
            bad.append('%s on %s: not filled in the saved file' % (name, layer))
        elif abs(a1 - a0) > max(1.0, 0.005 * max(a1, a0)):
            bad.append('%s on %s: saved %.2f mm2, refilled %.2f mm2' % (name, layer, a0, a1))
    if bad:
        rep.add('b', 'Zone fill is current', False,
                bad[:20] + ['zones not filled/saved: refill (B) and save in KiCad'])
    else:
        rep.add('b', 'Zone fill is current', True, ['%d zone fills match a fresh refill' % len(before)])


# ----------------------------------------------------------------------------- check c: DRC

def check_drc(rep, proj, board):
    acc = board['accepted']
    out = os.path.join(proj, '_drc.json')
    run(['kicad-cli', 'pcb', 'drc', '--schematic-parity', '--refill-zones', '--severity-all',
         '--format', 'json', '-o', out, os.path.join(proj, board['pcb'])])
    with open(out) as f:
        d = json.load(f)
    fails, info = [], []
    viol = [v for v in d.get('violations', []) if not v.get('excluded')]
    excl = [v for v in d.get('violations', []) if v.get('excluded')]
    if excl:
        info.append('%d violations excluded in the KiCad DRC dialog: %s' % (
            len(excl), ', '.join('%s %s' % (v['type'], v['items'][0]['description'] if v['items'] else '')
                                  for v in excl[:6])))
    errs = [v for v in viol if v['severity'] == 'error']
    for v in errs:
        fails.append('error %s: %s' % (v['type'], '; '.join(i['description'] for i in v['items'])))
    unc = d.get('unconnected_items', [])
    for u in unc[:10]:
        fails.append('unconnected: %s' % '; '.join(i['description'] for i in u['items']))
    if len(unc) > 10:
        fails.append('... %d unconnected items in total' % len(unc))
    warns = Counter(v['type'] for v in viol if v['severity'] == 'warning')
    base = acc.get('drc_warnings', {})
    for t, n in sorted(warns.items()):
        if n > base.get(t, 0):
            fails.append('warning %s: %d (accepted %d), new items:' % (t, n, base.get(t, 0)))
            for v in [v for v in viol if v['severity'] == 'warning' and v['type'] == t][base.get(t, 0):][:8]:
                fails.append('    ' + '; '.join(i['description'] for i in v['items']))
        elif n < base.get(t, 0):
            info.append('warning %s: %d, baseline says %d (tighten boards.json)' % (t, n, base[t]))
    for t, n in base.items():
        if t not in warns:
            info.append('warning %s: 0, baseline says %d (tighten boards.json)' % (t, n))
    # schematic parity
    pinfo = set(acc.get('parity_info', []))
    pwarn = acc.get('parity_warnings', {})
    par = d.get('schematic_parity', [])
    pc = Counter()
    for p in par:
        if p['type'] in pinfo:
            pc['info:' + p['type']] += 1
            continue
        if any(s in p['description'].lower() for s in ('missing footprint', 'library', 'not found', 'no footprint')):
            fails.append('parity %s: %s (library not resolved?)' % (p['type'], p['description']))
            continue
        pc[p['type']] += 1
    for t, n in sorted(pc.items()):
        if t.startswith('info:'):
            info.append('parity %s: %d (informational)' % (t[5:], n))
            continue
        if n > pwarn.get(t, 0) or any(p['severity'] == 'error' and p['type'] == t for p in par):
            fails.append('parity %s: %d (accepted %d):' % (t, n, pwarn.get(t, 0)))
            for p in [p for p in par if p['type'] == t][:8]:
                fails.append('    %s (%s)' % (p['description'], '; '.join(i['description'] for i in p['items'])))
    ign = d.get('ignored_checks', [])
    if ign:
        info.append('checks ignored in the project: %s' % ', '.join(i['key'] for i in ign))
    summary = '%d errors, %d unconnected, warnings %s' % (len(errs), len(unc), dict(warns) or 'none')
    rep.add('c', 'DRC with schematic parity', not fails, fails or [summary], info)


# ----------------------------------------------------------------------------- check d: ERC

def check_erc(rep, proj, board):
    acc = board['accepted']
    out = os.path.join(proj, '_erc.json')
    run(['kicad-cli', 'sch', 'erc', '--severity-all', '--format', 'json', '-o', out,
         os.path.join(proj, board['schematic'])])
    with open(out) as f:
        d = json.load(f)
    accepted = {(e['type'], e['sheet'], e['item']) for e in acc.get('erc_errors', [])}
    seen = set()
    fails, info = [], []
    warns = Counter()
    wlist = {}
    nerr = 0
    for sh in d.get('sheets', []):
        for v in sh.get('violations', []):
            if v.get('excluded'):
                continue
            item = v['items'][0]['description'] if v.get('items') else ''
            if v['severity'] == 'error':
                nerr += 1
                key = (v['type'], sh['path'], item)
                if key in accepted:
                    seen.add(key)
                else:
                    fails.append('new error %s in %s: %s' % (v['type'], sh['path'], item))
            elif v['severity'] == 'warning':
                warns[v['type']] += 1
                wlist.setdefault(v['type'], []).append('%s: %s' % (sh['path'], item))
    base = acc.get('erc_warnings', {})
    for t, n in sorted(warns.items()):
        if n > base.get(t, 0):
            fails.append('warning %s: %d (accepted %d), e.g.' % (t, n, base.get(t, 0)))
            fails += ['    ' + s for s in wlist[t][base.get(t, 0):][:8]]
        elif n < base.get(t, 0):
            info.append('warning %s: %d, baseline says %d (tighten boards.json)' % (t, n, base[t]))
    for k in sorted(accepted - seen):
        info.append('accepted error no longer present: %s %s %s' % k)
    open_conf = [e for e in acc.get('erc_errors', []) if str(e.get('reason', '')).startswith('CONFIRM')]
    if open_conf:
        info.append('%d accepted ERC errors still say "CONFIRM: reviewed?" in boards.json' % len(open_conf))
    summary = '%d errors (%d accepted), warnings %s' % (nerr, len(seen), dict(warns) or 'none')
    rep.add('d', 'ERC', not fails, fails or [summary], info)


# ----------------------------------------------------------------------------- schematic + pcb fields

def schematic_parts(proj, board):
    out = os.path.join(proj, '_net.xml')
    run(['kicad-cli', 'sch', 'export', 'netlist', '--format', 'kicadxml', '-o', out,
         os.path.join(proj, board['schematic'])])
    parts = {}
    for comp in ET.parse(out).getroot().iter('comp'):
        ref = comp.get('ref')
        props = {p.get('name'): p.get('value') for p in comp.findall('property')}
        names = {p.get('name') for p in comp.findall('property')}
        fields = {f.get('name'): (f.text or '') for f in comp.find('fields')} if comp.find('fields') is not None else {}
        v = comp.find('value')
        parts[ref] = {
            'value': (v.text or '') if v is not None else '',
            'lcsc': (fields.get('LCSC') or '').strip(),
            'dnp': 'dnp' in names,
            'no_bom': 'exclude_from_bom' in names,
            'no_board': 'exclude_from_board' in names,
        }
    return parts


def pcb_parts(brd):
    parts = {}
    for fp in brd.GetFootprints():
        ref = fp.GetReference()
        parts[ref] = {
            'value': fp.GetValue(),
            'lcsc': (fp.GetFieldText('LCSC') if fp.HasField('LCSC') else '').strip(),
            'dnp': fp.IsDNP(),
            'no_bom': fp.IsExcludedFromBOM(),
            'no_pos': fp.IsExcludedFromPosFiles(),
            'board_only': fp.IsBoardOnly(),
            'bottom': fp.GetLayer() == pcbnew.B_Cu,
            'pads': len(list(fp.Pads())),
            'fpname': str(fp.GetFPID().GetLibItemName()),
            'x': fp.GetPosition().x, 'y': fp.GetPosition().y,
            'pad_x': (sum(pd.GetPosition().x for pd in fp.Pads()) / max(1, len(list(fp.Pads())))),
            'pad_y': (sum(pd.GetPosition().y for pd in fp.Pads()) / max(1, len(list(fp.Pads())))),
            'rot': fp.GetOrientationDegrees(),
        }
    return parts


def check_fields(rep, sch, pcb, manual_only=()):
    diffs = []
    for ref in manual_only:
        part = pcb.get(ref)
        if not part or not all(part[k] for k in ('dnp', 'no_bom', 'no_pos')):
            diffs.append('%s: manual-only footprint must be present, DNP and excluded from BOM and position files' % ref)
    for ref in sorted(set(sch) | set(pcb), key=natural_key):
        s, p = sch.get(ref), pcb.get(ref)
        if s is None:
            if not p['board_only']:
                diffs.append('%s: in the PCB only (not in the schematic, not marked board-only)' % ref)
            continue
        if p is None:
            if not s['no_board']:
                diffs.append('%s: in the schematic only (not on the PCB)' % ref)
            continue
        for k, label in (('lcsc', 'LCSC'), ('dnp', 'DNP'), ('value', 'value'), ('no_bom', 'exclude-from-BOM')):
            if s[k] != p[k]:
                diffs.append('%s: %s differs: schematic %r, PCB %r' % (ref, label, s[k], p[k]))
    if diffs:
        rep.add('e', 'Schematic and PCB fields agree', False,
                diffs[:30] + (['... %d more' % (len(diffs) - 30)] if len(diffs) > 30 else [])
                + ['update the PCB from the schematic in KiCad, then save'])
    else:
        rep.add('e', 'Schematic and PCB fields agree', True,
                ['%d schematic parts, %d PCB footprints' % (len(sch), len(pcb))])


def assembled(pcb):
    return {r: p for r, p in pcb.items()
            if not p['dnp'] and not p['no_bom'] and p['pads'] > 0 and not p['no_pos']}


def check_bom(rep, pcb):
    asm = assembled(pcb)
    bad = []
    for ref in sorted(asm, key=natural_key):
        if not re.match(r'^C\d+$', asm[ref]['lcsc']):
            bad.append('%s (%s, %s): LCSC %r' % (ref, asm[ref]['value'], asm[ref]['fpname'], asm[ref]['lcsc']))
    info = []
    skipped = [r for r, p in pcb.items() if not p['dnp'] and not p['no_bom'] and p['pads'] > 0 and p['no_pos']]
    if skipped:
        info.append('in the BOM but excluded from position files, left out of BOM and CPL: %s'
                    % ', '.join(sorted(skipped, key=natural_key)))
    noparts = sorted((r for r, p in pcb.items() if not p['dnp'] and p['no_bom'] and p['pads'] > 0 and not p['lcsc']),
                     key=natural_key)
    if noparts:
        info.append('left out on purpose (exclude-from-BOM, no LCSC): %s' % ', '.join(noparts))
    nolcsc = sorted((r for r, p in pcb.items() if p['pads'] > 0 and not p['dnp'] and not p['no_bom'] and not p['lcsc']),
                    key=natural_key)
    if bad:
        rep.add('f', 'BOM completeness (LCSC numbers)', False,
                ['%d of %d assembled parts have no valid LCSC number:' % (len(bad), len(asm))] + bad[:30]
                + ['add an LCSC field, or mark the footprint exclude-from-BOM / DNP in KiCad'], info)
    else:
        rep.add('f', 'BOM completeness (LCSC numbers)', True, ['%d assembled parts, all have an LCSC number' % len(asm)], info)
    return asm


def check_side(rep, board, asm):
    bottom = sorted((r for r, p in asm.items() if p['bottom']), key=natural_key)
    if board['pcba_type'] == 'economic' and bottom:
        rep.add('g', 'Assembly side', False,
                ['economic assembly is single-sided but %d assembled parts are on the bottom: %s'
                 % (len(bottom), ', '.join(bottom[:20]))])
    else:
        rep.add('g', 'Assembly side', True, ['%d of %d assembled parts on the bottom side (PCBA type: %s)'
                                              % (len(bottom), len(asm), board['pcba_type'])])
    return bottom


def check_silk(rep, brd, board):
    want = board['silk_text']
    found = []

    def texts(items):
        for d in items:
            if d.GetClass() == 'PCB_TEXT' and d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                found.append(pcbnew.Cast_to_PCB_TEXT(d).GetText())

    texts(brd.GetDrawings())
    for fp in brd.GetFootprints():
        texts(fp.GraphicalItems())
    hit = [t for t in found if want in t]
    if hit:
        rep.add('h', 'Silkscreen revision', True, ['found %r on a silkscreen layer' % hit[0]])
    else:
        rep.add('h', 'Silkscreen revision', False,
                ['expected text %r not found on F.SilkS or B.SilkS (update boards.json or the board)' % want])


# ----------------------------------------------------------------------------- check k: connectors

CONNECTOR_REF = re.compile(r'^(J|CN|USB|P)\d+$')
MOVE_TOL = 0.01    # mm
ROT_TOL = 0.01     # degrees


def connector_snapshot(brd):
    """Board outline size and every connector's place, measured from the outline's top left corner
    (so moving the whole board on the KiCad page is not a change)."""
    bb = brd.GetBoardEdgesBoundingBox()
    x0, y0 = bb.GetLeft(), bb.GetTop()

    def xy(p):
        return (p.x - x0) / NM, (p.y - y0) / NM

    conns = {}
    for fp in brd.GetFootprints():
        if CONNECTOR_REF.match(fp.GetReference()):
            conns[fp.GetReference()] = {
                'pos': xy(fp.GetPosition()), 'rot': fp.GetOrientationDegrees() % 360,
                'side': 'bottom' if fp.GetLayer() == pcbnew.B_Cu else 'top',
                'fpname': str(fp.GetFPID().GetLibItemName()),
                'pads': sorted((pd.GetNumber(),) + xy(pd.GetPosition()) for pd in fp.Pads())}
    return (bb.GetWidth() / NM, bb.GetHeight() / NM), conns


def connector_changes(old, new):
    """{ref: text} for every connector that is not in the same place in both snapshots."""
    out = {}
    for ref in sorted(set(old) | set(new), key=natural_key):
        a, b = old.get(ref), new.get(ref)
        if b is None:
            out[ref] = 'removed (was at %.3f, %.3f)' % a['pos']
            continue
        if a is None:
            out[ref] = 'new, at %.3f, %.3f' % b['pos']
            continue
        diff = []
        dx, dy = b['pos'][0] - a['pos'][0], b['pos'][1] - a['pos'][1]
        if max(abs(dx), abs(dy)) > MOVE_TOL:
            diff.append('moved %+.3f, %+.3f mm (%.3f, %.3f to %.3f, %.3f)' % ((dx, dy) + a['pos'] + b['pos']))
        if abs((b['rot'] - a['rot'] + 180) % 360 - 180) > ROT_TOL:
            diff.append('rotated %g to %g degrees' % (a['rot'], b['rot']))
        if a['side'] != b['side']:
            diff.append('side %s to %s' % (a['side'], b['side']))
        if a['fpname'] != b['fpname']:
            diff.append('footprint %s to %s' % (a['fpname'], b['fpname']))
        # same origin, but the footprint itself was edited
        if not diff and ([p[0] for p in a['pads']] != [p[0] for p in b['pads']]
                         or any(max(abs(p[1] - q[1]), abs(p[2] - q[2])) > MOVE_TOL
                                for p, q in zip(a['pads'], b['pads']))):
            diff.append('pads moved inside the footprint')
        if diff:
            out[ref] = '; '.join(diff)
    return out


def check_connectors(rep, root, board, brd, tmp):
    """k: connectors sit where they did in the previous version ('previous' in boards.json, a git
    tag), so the board still fits the case, the panels and the boards it plugs into."""
    name = 'Connectors did not move'
    if 'previous' not in board:
        rep.add('k', name, False, ['no "previous" in boards.json: set it to the git tag of the last ordered '
                                   'version, or to null for a first version'])
        return
    prev = board['previous']
    if prev is None:
        rep.add('k', name, True, ['first version, nothing to compare with'])
        return
    path = '%s/%s' % (board['dir'], board['pcb'])
    r = run(['git', '-C', root, 'show', 'refs/tags/%s:%s' % (prev, path)], check=False)
    if r.returncode != 0:
        rep.add('k', name, False, ['cannot read %s at tag %s (git fetch --tags?): %s' % (path, prev, r.stderr.strip())])
        return
    old_path = os.path.join(tmp, 'previous.kicad_pcb')
    with open(old_path, 'w') as f:
        f.write(r.stdout)
    old_size, old = connector_snapshot(pcbnew.LoadBoard(old_path))
    size, new = connector_snapshot(brd)
    accepted = board['accepted'].get('connector_changes', {})
    changes = connector_changes(old, new)
    bad = ['%s: %s' % (ref, c) for ref, c in changes.items() if accepted.get(ref) != c]
    info = ['accepted change, %s: %s' % (ref, c) for ref, c in changes.items() if accepted.get(ref) == c]
    info += ['accepted change no longer present: %s: %s' % (ref, c) for ref, c in accepted.items() if ref not in changes]
    if max(abs(size[0] - old_size[0]), abs(size[1] - old_size[1])) > MOVE_TOL:
        info.append('the board outline changed from %.2f x %.2f to %.2f x %.2f mm; positions are measured from '
                    'its top left corner' % (old_size + size))
    if bad:
        rep.add('k', name, False, ['compared with %s:' % prev] + ['  ' + b for b in bad]
                + ['move them back, or if it is on purpose (check the case and the mating boards) copy the text '
                   'to accepted.connector_changes in boards.json'], info)
    else:
        rep.add('k', name, True, ['%d connectors compared with %s' % (len(new), prev)], info)


# ----------------------------------------------------------------------------- board facts

def board_facts(brd, pcb_path, proj, asm):
    bb = brd.GetBoardEdgesBoundingBox()
    f = {'bbox': (bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()),
         'width': bb.GetWidth() / NM, 'height': bb.GetHeight() / NM,
         'copper_layers': brd.GetCopperLayerCount(),
         'thickness': brd.GetDesignSettings().GetBoardThickness() / NM}
    # One coordinate frame for gerbers, drill files and the CPL: the board's drill/place file
    # origin (0,0 = absolute page coordinates when it is not set), Y up.
    # JLC detects the size from the outline's centerline, so take the line width off the bounding box
    ew = set(d.GetWidth() for d in brd.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts)
    lw = (max(ew) if ew else 0) / NM
    f['jlc_width'], f['jlc_height'] = f['width'] - lw, f['height'] - lw
    aux = brd.GetDesignSettings().GetAuxOrigin()
    f['origin'] = (aux.x, aux.y)
    f['zone_area'] = {}                      # filled zone area per copper layer, from the saved file
    for (_, layer), (_, _, area) in zone_snapshot(brd).items():
        f['zone_area'][layer] = f['zone_area'].get(layer, 0.0) + area
    # stackup: copper thicknesses from the saved file (not exposed in the Python API)
    text = open(pcb_path).read()
    m = re.search(r'\(stackup', text)
    cu = {}
    if m:
        depth, i = 0, m.start()
        while True:
            c = text[i]
            depth += (c == '(') - (c == ')')
            i += 1
            if depth == 0:
                break
        block = text[m.start():i]
        for lm in re.finditer(r'\(layer "([^"]+\.Cu)"\s*\(type "copper"\)\s*\(thickness ([0-9.]+)\)', block):
            cu[lm.group(1)] = float(lm.group(2))
        if not cu:
            for lm in re.finditer(r'\(layer "([^"]+\.Cu)"\s*\(type "copper"\)\s*\(thickness ([0-9.]+)', block):
                cu[lm.group(1)] = float(lm.group(2))
    f['copper_thickness'] = cu
    tracks = [t for t in brd.GetTracks() if t.GetClass() == 'PCB_TRACK']
    vias = [t for t in brd.GetTracks() if t.GetClass() == 'PCB_VIA']
    f['min_track'] = min((t.GetWidth() for t in tracks), default=0) / NM
    drills = []
    for v in vias:
        drills.append(v.GetDrillValue())
    f['min_via_drill'] = min(drills, default=0) / NM
    f['min_via_dia'] = min((v.GetWidth(pcbnew.F_Cu) for v in vias), default=0) / NM
    pad_drills = []
    castellated = 0
    slots = 0
    npth = 0
    pth = 0
    for fp in brd.GetFootprints():
        for pad in fp.Pads():
            if not pad.HasHole():
                continue
            sx, sy = pad.GetDrillSizeX(), pad.GetDrillSizeY()
            pad_drills.append(min(sx, sy))
            if pad.GetDrillShape() == pcbnew.PAD_DRILL_SHAPE_OBLONG and sx != sy:
                slots += 1
            if pad.GetProperty() == pcbnew.PAD_PROP_CASTELLATED:
                castellated += 1
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                npth += 1
            else:
                pth += 1
    f['min_pad_drill'] = min(pad_drills, default=0) / NM
    f['min_drill'] = min([d for d in pad_drills + drills if d > 0], default=0) / NM
    f['castellated'] = castellated
    f['slots'] = slots
    f['npth_holes'] = npth
    f['pth_holes'] = pth + len(vias)
    # clearance from the project file
    prj = os.path.join(proj, os.path.splitext(os.path.basename(pcb_path))[0] + '.kicad_pro')
    f['clearance'] = None
    try:
        with open(prj) as fh:
            pro = json.load(fh)
        cl = [c.get('clearance') for c in pro.get('net_settings', {}).get('classes', []) if c.get('clearance') is not None]
        board_min = pro.get('board', {}).get('design_settings', {}).get('rules', {}).get('min_clearance')
        vals = cl + ([board_min] if board_min else [])
        f['clearance'] = min(vals) if vals else None
    except (OSError, ValueError):
        pass
    f['smt'] = sum(1 for p in asm.values() if p['fpname'] and not has_tht(brd, p['ref']))
    f['tht'] = len(asm) - f['smt']
    return f


_tht_cache = {}


def has_tht(brd, ref):
    fp = brd.FindFootprintByReference(ref)
    return any(p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH) for p in fp.Pads())


# ----------------------------------------------------------------------------- generation

def copper_layer_names(n):
    return ['F.Cu'] + ['In%d.Cu' % i for i in range(1, n - 1)] + ['B.Cu']


def generate(proj, board, asm, brd, facts, tmp_out, label):
    name = '%s-%s' % (board['name'], label)
    gdir = os.path.join(tmp_out, 'gerbers')
    os.makedirs(gdir)
    pcb_path = os.path.join(proj, board['pcb'])
    layers = copper_layer_names(facts['copper_layers']) + [
        'F.Paste', 'B.Paste', 'F.SilkS', 'B.SilkS', 'F.Mask', 'B.Mask', 'Edge.Cuts']
    run(['kicad-cli', 'pcb', 'export', 'gerbers', '--layers', ','.join(layers), '--subtract-soldermask',
         '--no-x2', '--use-drill-file-origin', '-o', gdir + '/', pcb_path])
    run(['kicad-cli', 'pcb', 'export', 'drill', '--format', 'excellon', '--excellon-separate-th',
         '--generate-map', '--map-format', 'gerberx2', '--drill-origin', 'plot', '-u', 'mm',
         '-o', gdir + '/', pcb_path])
    zpath = os.path.join(tmp_out, name + '-gerbers.zip')
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(gdir)):
            if fn.endswith('.gbrjob'):
                continue
            z.write(os.path.join(gdir, fn), fn)
    shutil.rmtree(gdir)

    x0, y1 = facts['origin']                 # same frame as the gerbers (--use-drill-file-origin)
    offsets = board.get('rotation_offsets', {})
    from_pads = set(board.get('position_from_pads', []))   # footprints whose origin is pin 1, not the middle
    groups = OrderedDict()
    cpl = []
    for ref in sorted(asm, key=natural_key):
        p = asm[ref]
        groups.setdefault((p['value'], p['fpname'], p['lcsc']), []).append(ref)
        # JLC reads bottom rotations mirrored on the Y axis: 180 - KiCad's orientation (the same rule as
        # kicad-jlcpcb-tools). Parts at 90/270 come out the same; at 0/180 they differ by 180, which turns
        # polarized bottom parts (SOT, diodes) around. The footprint offset applies after the mirror.
        base = (180 - p['rot']) if p['bottom'] else p['rot']
        rot = (base + offsets.get(p['fpname'], 0)) % 360
        px, py = (p['pad_x'], p['pad_y']) if p['fpname'] in from_pads else (p['x'], p['y'])
        cpl.append([ref, '%.4fmm' % ((px - x0) / NM), '%.4fmm' % ((y1 - py) / NM),
                    'B' if p['bottom'] else 'T', '%g' % rot])
    bom_names = board.get('bom_footprint_names', {})   # LCSC number -> JLC's name for the same package
    bom_path = os.path.join(tmp_out, name + '-bom-jlc.csv')
    with open(bom_path, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Comment', 'Designator', 'Footprint', 'LCSC Part #'])
        for (val, fpn, lcsc), refs in groups.items():
            w.writerow([val, ','.join(sorted(refs, key=natural_key)), bom_names.get(lcsc, fpn), lcsc])
    cpl_path = os.path.join(tmp_out, name + '-cpl-jlc.csv')
    with open(cpl_path, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
        w.writerows(cpl)
    bom_kicad = os.path.join(tmp_out, name + '-bom-kicad.csv')
    run(['kicad-cli', 'sch', 'export', 'bom', '--fields',
         'Reference,Value,Footprint,LCSC,${QUANTITY},${DNP},Manufacturer,MPN,Description',
         '--labels', 'Reference,Value,Footprint,LCSC,Qty,DNP,Manufacturer,MPN,Description',
         '--group-by', 'LCSC,Value,Footprint,${DNP}', '--ref-range-delimiter', '',
         '-o', bom_kicad, os.path.join(proj, board['schematic'])])
    return {'groups': groups, 'cpl': cpl, 'zip': zpath, 'bom': bom_path, 'cplfile': cpl_path,
            'bom_kicad': bom_kicad}


def check_outputs(rep, tmp_out, gen, facts, asm):
    problems = []
    with open(gen['bom']) as f:
        bom_rows = list(csv.reader(f))
    with open(gen['cplfile']) as f:
        cpl_rows = list(csv.reader(f))
    if bom_rows[0] != ['Comment', 'Designator', 'Footprint', 'LCSC Part #']:
        problems.append('BOM header wrong: %s' % bom_rows[0])
    if cpl_rows[0] != ['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation']:
        problems.append('CPL header wrong: %s' % cpl_rows[0])
    bom_refs = [r for row in bom_rows[1:] for r in row[1].split(',')]
    cpl_refs = [r[0] for r in cpl_rows[1:]]
    for name, refs in (('BOM', bom_refs), ('CPL', cpl_refs)):
        dup = [r for r, n in Counter(refs).items() if n > 1]
        if dup:
            problems.append('%s has duplicate designators: %s' % (name, ', '.join(dup)))
    if set(bom_refs) != set(cpl_refs):
        problems.append('BOM and CPL designators differ: only in BOM %s, only in CPL %s'
                        % (sorted(set(bom_refs) - set(cpl_refs)), sorted(set(cpl_refs) - set(bom_refs))))
    ox, oy = facts['origin']
    bl, bt, br, bb_ = facts['bbox']
    xmin, xmax, ymin, ymax = (bl - ox) / NM, (br - ox) / NM, (oy - bb_) / NM, (oy - bt) / NM
    cpl_xy = []
    for row in cpl_rows[1:]:
        x, y = float(row[1][:-2]), float(row[2][:-2])
        cpl_xy.append((row[0], x, y))
        if not (xmin - 0.01 <= x <= xmax + 0.01 and ymin - 0.01 <= y <= ymax + 0.01):
            problems.append('CPL %s at (%.2f, %.2f) is outside the board outline x %.2f..%.2f, y %.2f..%.2f'
                            % (row[0], x, y, xmin, xmax, ymin, ymax))
    with zipfile.ZipFile(gen['zip']) as z:
        names = z.namelist()
        sizes = {i.filename: i.file_size for i in z.infolist()}
    need = [('-%s.' % n.replace('.', '_')) for n in copper_layer_names(facts['copper_layers'])]
    need += ['-F_Mask.', '-B_Mask.', '-F_Silkscreen.', '-B_Silkscreen.', '-Edge_Cuts.']
    for pat in need:
        hits = [n for n in names if pat in n]
        if not hits:
            problems.append('gerber zip is missing a layer file (%s)' % pat.strip('-.'))
        elif sizes[hits[0]] == 0:
            problems.append('gerber file %s is empty' % hits[0])
    gtext = {}
    with zipfile.ZipFile(gen['zip']) as z:
        for layer in copper_layer_names(facts['copper_layers']):
            hits = [n for n in names if ('-%s.' % layer.replace('.', '_')) in n]
            if hits:
                gtext[layer] = z.read(hits[0]).decode('latin1')
        edge = [n for n in names if '-Edge_Cuts.' in n]
        edge_text = z.read(edge[0]).decode('latin1') if edge else ''
        drills = {n: z.read(n).decode('latin1') for n in names if n.endswith('.drl')}
    frame_bad, frame_info = gerber_pour.frame_problems(edge_text, drills, cpl_xy, (xmin, xmax, ymin, ymax))
    problems += frame_bad
    copper_zones = {l: a for l, a in facts['zone_area'].items() if l.endswith('.Cu')}
    pour_bad, pour_info = gerber_pour.pour_problems(copper_zones, gtext)
    problems += pour_bad
    pth = [n for n in names if n.endswith('-PTH.drl')]
    npth = [n for n in names if n.endswith('-NPTH.drl')]
    if not pth and facts['pth_holes']:
        problems.append('PTH drill file missing')
    if not npth and facts['npth_holes']:
        problems.append('NPTH drill file missing but the board has %d NPTH holes' % facts['npth_holes'])
    if npth and facts['npth_holes'] and not re.search(r'T\d+C', zipfile.ZipFile(gen['zip']).read(npth[0]).decode('latin1')):
        problems.append('NPTH drill file has no tools but the board has NPTH holes')
    if pth and facts['pth_holes'] and not re.search(r'T\d+C', zipfile.ZipFile(gen['zip']).read(pth[0]).decode('latin1')):
        problems.append('PTH drill file has no tools but the board has plated holes')
    rep.add('i', 'Output cross-check (BOM, CPL, gerbers, drills)', not problems,
            problems or ['%d BOM designators = %d CPL rows, all inside the outline; %d files in the gerber zip'
                         % (len(bom_refs), len(cpl_rows) - 1, len(names)),
                         'copper pours are in the gerbers: ' + (', '.join(pour_info) or 'no zones'),
                         frame_info])
    ok_j = check_bom_match(rep, gen, bom_rows)
    return not problems and ok_j


def check_bom_match(rep, gen, bom_rows):
    """j: the BOM built from the schematic (kicad-cli) and the JLC BOM built from the PCB list the
    same parts: every assembled designator with the same LCSC number, and the same quantity per
    LCSC number. Catches a PCB that was not updated from the schematic in a way check e cannot see
    once the files are written (grouping, exclude-from-BOM, parts missing on one side)."""
    with open(gen['bom_kicad']) as f:
        rows = list(csv.DictReader(f))
    sch = {}
    for row in rows:
        if (row.get('DNP') or '').strip():
            continue
        lcsc = (row.get('LCSC') or '').strip()
        for ref in [r.strip() for r in (row.get('Reference') or '').split(',') if r.strip()]:
            sch[ref] = lcsc
    pcb = {ref: row[3] for row in bom_rows[1:] for ref in row[1].split(',')}
    problems = []
    for ref in sorted(set(sch) | set(pcb), key=natural_key):
        s, p = sch.get(ref), pcb.get(ref)
        if p is None:
            if s:  # in the schematic BOM with an LCSC number, but not assembled from the PCB
                problems.append('%s (%s): in the schematic BOM, missing from the PCB BOM' % (ref, s))
            continue
        if s is None:
            problems.append('%s (%s): in the PCB BOM, not in the schematic BOM' % (ref, p))
        elif s != p:
            problems.append('%s: LCSC differs: schematic %s, PCB %s' % (ref, s or '(none)', p))
    qs = Counter(v for v in sch.values() if v)
    qp = Counter(pcb.values())
    for lcsc in sorted(set(qs) | set(qp)):
        if qs[lcsc] != qp[lcsc]:
            problems.append('%s: quantity per board differs: schematic %d, PCB %d' % (lcsc, qs[lcsc], qp[lcsc]))
    rep.add('j', 'Schematic BOM and PCB BOM match', not problems,
            problems[:30] + (['... %d more' % (len(problems) - 30)] if len(problems) > 30 else [])
            if problems else ['%d designators, %d LCSC numbers, same quantities' % (len(pcb), len(qp))])
    return not problems


# ----------------------------------------------------------------------------- order options

def order_sheet(board, cfg, facts, asm, gen, label):
    oo = dict(cfg['defaults']['order_options'])
    oo.update(board.get('order_options', {}))
    cu = facts['copper_thickness']
    outer = [cu[k] for k in cu if k in ('F.Cu', 'B.Cu')]
    inner = [cu[k] for k in cu if k not in ('F.Cu', 'B.Cu')]

    def oz(vals):
        if not vals:
            return 'not set in the board stackup (CONFIRM)'
        t = min(vals)
        names = {0.035: '1 oz', 0.0175: '0.5 oz', 0.07: '2 oz'}
        for k, v in names.items():
            if abs(t - k) < (0.003 if k < 0.02 else 0.002):
                return '%s (%g mm)' % (v, t)
        return '%g mm (CONFIRM)' % t

    nsmt = facts['smt']
    nbottom = sum(1 for p in asm.values() if p['bottom'])
    confirm = []
    lines = ['# Order options: %s %s' % (board['title'], label), '',
             'Derived from the board file unless marked as configured. Quantity is left blank on purpose.', '',
             '## PCB', '',
             '- Layers: %d' % facts['copper_layers'],
             '- Board size: %.2f x %.2f mm (Edge.Cuts bounding box)' % (facts['width'], facts['height']),
             '- Board thickness: %g mm (stackup)' % facts['thickness'],
             '- Outer copper: %s' % oz(outer)]
    if inner:
        lines.append('- Inner copper: %s' % oz(inner))
    lines += ['- Min track width used: %.3f mm' % facts['min_track'],
              '- Min clearance (design rules): %s' % ('%.3f mm' % facts['clearance'] if facts['clearance'] else 'not set in the project'),
              '- Min drill used: %.2f mm (pads and vias)' % facts['min_drill'],
              '- Min via: %.2f mm diameter, %.2f mm drill' % (facts['min_via_dia'], facts['min_via_drill'])]
    if facts['castellated']:
        lines.append('- Castellated pads: %d (tell JLC: castellated holes)' % facts['castellated'])
    if facts['slots']:
        lines.append('- Slotted holes: %d' % facts['slots'])
    lines += ['- Board size JLC detects (outline centerline): %.1f x %.1f mm' % (facts['jlc_width'], facts['jlc_height']), '',
              '## JLC PCB form (configured in boards.json, from the JLC order page, see _source there)', '']
    form = [(k, v) for k, v in oo.items() if not k.startswith('_') and k[:1].isupper()]
    lines += ['| Field | Value |', '|---|---|'] + ['| %s | %s |' % (k, v) for k, v in form]
    lines += ['| Layers | %d (from the board) |' % facts['copper_layers'],
              '| PCB Qty | (fill in) |', '']
    # Configured copper weights and thickness must agree with the board's stackup.
    for field, vals in (('Outer Copper Weight', outer), ('Inner Copper Weight', inner)):
        if vals and field in oo and oz(vals).split(' (')[0] != oo[field]:
            confirm.append('%s: form says %s, board stackup says %s' % (field, oo[field], oz(vals)))
    if 'PCB Thickness' in oo:
        want = float(oo['PCB Thickness'].replace('mm', ''))
        if abs(want - facts['thickness']) > 0.05:
            confirm.append('PCB Thickness: form says %s, board stackup says %g mm' % (oo['PCB Thickness'], facts['thickness']))
    lines += [
              '## Assembly', '',
              '- PCBA type: %s%s' % (board['pcba_type'], '. ' + oo['pcba_note'] if oo.get('pcba_note') else ''),
              '- Assembly side: %s%s' % (oo.get('Assembly Side', 'Top'),
                                         ' (WARNING: %d assembled parts are on the bottom)' % nbottom if nbottom else ''),
              '- Assembled parts: %d (%d SMT, %d through-hole)' % (len(asm), nsmt, facts['tht']),
              '- Unique parts (BOM lines): %d' % len(gen['groups']),
              '- PCBA quantity: same as the PCB quantity, check it in JLC', '']
    for k, v in sorted(oo.items()):
        if 'CONFIRM' in str(v) and k != 'pcba_note':
            confirm.append('%s: %s' % (k.replace('_', ' '), v))
    if oo.get('pcba_note') and 'CONFIRM' in oo['pcba_note']:
        confirm.append('PCBA type: ' + oo['pcba_note'])
    if 'CONFIRM' in oz(outer):
        confirm.append('outer copper weight: %s' % oz(outer))
    lines += ['## Confirm before ordering', '']
    lines += ['- %s' % c for c in confirm] or ['- nothing']
    lines += ['', '## Checklist', '',
              '1. Upload the gerber zip.',
              '2. Upload the BOM and CPL files (the -jlc.csv ones).',
              '3. Check every part\'s match and rotation in JLC\'s assembly preview.',
              '4. Check the PCBA quantity.',
              '5. Check the PCB form against the table above (finish, report, remove mark).', '']
    return '\n'.join(lines), confirm


# ----------------------------------------------------------------------------- per-board driver

def process(root, cfg, key, out_root, allow_dirty, now):
    board = dict(cfg['boards'][key])
    board['name'] = key
    print('\n=== %s (%s) ===' % (key, board['title']))
    rep = Report()
    head, dirty = check_git(rep, root, board, allow_dirty)
    label = board['rev'] + ('-DIRTY' if dirty else '')
    tmp = tempfile.mkdtemp(prefix='jlc-export-')
    ok_gen = False
    outdir = os.path.join(out_root, key, label)
    try:
        pcb_path = os.path.join(root, board['dir'], board['pcb'])
        check_zones(rep, pcb_path)
        proj = make_temp_project(root, board, tmp)
        check_drc(rep, proj, board)
        check_erc(rep, proj, board)
        brd = pcbnew.LoadBoard(pcb_path)
        sch = schematic_parts(proj, board)
        pcb = pcb_parts(brd)
        for r, p in pcb.items():
            p['ref'] = r
        check_fields(rep, sch, pcb, board.get('manual_only', ()))
        asm = check_bom(rep, pcb)
        bottom = check_side(rep, board, asm)
        check_silk(rep, brd, board)
        check_connectors(rep, root, board, brd, tmp)
        if not rep.failed:
            tmp_out = os.path.join(tmp, 'out')
            os.makedirs(tmp_out)
            facts = board_facts(brd, pcb_path, proj, asm)
            gen = generate(proj, board, asm, brd, facts, tmp_out, label)
            if check_outputs(rep, tmp_out, gen, facts, asm):
                name = '%s-%s' % (key, label)
                sheet, confirm = order_sheet(board, cfg, facts, asm, gen, label)
                with open(os.path.join(tmp_out, 'order-options.md'), 'w') as f:
                    f.write(sheet)
                files = sorted(os.listdir(tmp_out))
                manifest = OrderedDict([
                    ('board', key), ('rev', board['rev']), ('git_commit', head), ('dirty', dirty),
                    ('kicad_version', pcbnew.Version()),
                    ('created_utc', now),
                    ('checks', rep.summary()),
                    ('counts', OrderedDict([
                        ('placed_parts', len(asm)), ('bom_lines', len(gen['groups'])),
                        ('unique_lcsc', len({p['lcsc'] for p in asm.values()})),
                        ('bottom_parts', len(bottom))])),
                    ('files', OrderedDict((fn, sha256(os.path.join(tmp_out, fn))) for fn in files)),
                ])
                with open(os.path.join(tmp_out, 'manifest.json'), 'w') as f:
                    json.dump(manifest, f, indent=2)
                    f.write('\n')
                shutil.rmtree(outdir, ignore_errors=True)
                os.makedirs(os.path.dirname(outdir), exist_ok=True)
                shutil.move(tmp_out, outdir)
                ok_gen = True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(rep.text())
    if ok_gen:
        print('\nOutput: %s' % shown(outdir, root))
        for fn in sorted(os.listdir(outdir)):
            print('  ' + fn)
        print('Counts: %d placed parts, %d BOM lines, %d unique LCSC, %d bottom parts'
              % (len(asm), len(gen['groups']), len({p['lcsc'] for p in asm.values()}), len(bottom)))
        print('\n' + sheet)
        print('Check the rotations in JLC\'s assembly preview before ordering.')
    else:
        os.makedirs(os.path.join(out_root, key), exist_ok=True)
        rp = os.path.join(out_root, key, 'checks-failed.txt')
        with open(rp, 'w') as f:
            f.write('%s %s: checks failed at %s (commit %s%s)\n\n' % (key, label, now, head[:12], ', DIRTY' if dirty else ''))
            f.write(rep.text() + '\n')
        print('\nChecks FAILED, no fab files written. Report: %s' % shown(rp, root))
    return ok_gen


def main():
    ap = argparse.ArgumentParser(description='JLCPCB manufacturing export with safety checks')
    ap.add_argument('boards', nargs='*', help='board names, or "all" (every non-optional board)')
    ap.add_argument('--list', action='store_true', help='list boards and exit')
    ap.add_argument('--allow-dirty', action='store_true',
                    help='export with uncommitted changes; every output is marked DIRTY')
    ap.add_argument('--out', default=None, help='output directory (default: fab/ at the repo root)')
    args = ap.parse_args()
    cfg = load_config()
    root = repo_root()
    if args.list:
        for k, b in cfg['boards'].items():
            print('%-14s %-9s %-8s %s%s' % (k, b['rev'], b['pcba_type'], b['dir'],
                                           '  (optional: name it explicitly)' if b.get('optional') else ''))
        return 0
    if not args.boards:
        ap.error('name a board, "all", or use --list')
    names = []
    for b in args.boards:
        if b == 'all':
            names += [k for k, v in cfg['boards'].items() if not v.get('optional')]
        elif b in cfg['boards']:
            names.append(b)
        else:
            ap.error('unknown board %r (try --list)' % b)
    names = list(OrderedDict.fromkeys(names))
    out_root = os.path.abspath(args.out) if args.out else os.path.join(root, 'fab')
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    results = {n: process(root, cfg, n, out_root, args.allow_dirty, now) for n in names}
    print('\n=== Summary ===')
    for n, ok in results.items():
        print('%-14s %s' % (n, 'OK' if ok else 'FAILED'))
    return 0 if all(results.values()) else 1


if __name__ == '__main__':
    sys.exit(main())

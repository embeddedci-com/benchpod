#!/usr/bin/env python3
"""Pin-1 marks and terminal labels on the silkscreen of the v4 digital and analog boards.

Copies the F.SilkS graphics of four footprints from the libraries to their placed copies, and adds
the label texts below. Pads, fields, nets, 3D models, position and every other layer stay as they are.

Run it with KiCad's own Python, with KiCad closed:

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
      tools/pcb/v4_silk.py [--root DIR] [--check]

  --root DIR   the folder that holds benchpod-digital, benchpod-analog and libs (default: pcb/ of
               this repository). Point it at a copy of pcb/ for a dry run.
  --check      report only, write nothing.

Every new mark and label is checked against pads, via holes, silkscreen, component courtyards and the
board edge. If one collides on either board, neither board is written: move the label here and run again.
A second run changes nothing.
"""
import argparse
import glob
import os
import sys

import pcbnew

MM = pcbnew.FromMM
SILK = pcbnew.F_SilkS
PEN = 0.15
# minimum distance in mm of new silkscreen to each kind of object. Vias are plugged, so silkscreen may
# cross their ring, but not the hole: it dents the print and can make a '+' or a letter unreadable.
CLEAR = {'pad': 0.2, 'silk': 0.15, 'courtyard': 0.0, 'edge': 0.5, 'via hole': 0.1}

LCSC = 'libs/lcsc/footprints.pretty'
SHARED = '../libs/lcsc-lib/easyeda2kicad.pretty'
TERM_2P = (LCSC, 'C5259145_CONN-TH_2P-P3.81_DB2ERC-3.81-2P-BK')
FOOTPRINTS = [  # (library folder relative to the board, footprint)
    TERM_2P,
    (LCSC, 'C5244107_HDR-TH_DB2ERC-3.81-6P-BK'),
    (LCSC, 'C2866499_X2SON-4_L1_0-W1_0-P0_65-TL-EP'),
    (SHARED, 'SOT-23-5_L2.9-W1.6-P0.95-LS2.8-TL'),
]
# The positions below only fit while these parts stay where they are: (x, y, rotation).
ANCHORS = {
    'digital': {'J4': (102.584, 129.099, 0), 'J5': (77.571, 19.346, 180), 'J6': (65.081, 19.346, 180)},
    'analog': {'J8': (74.634, 24.181, 180), 'J9': (91.118, 24.181, 180), 'J11': (115.212, 24.181, 180)},
}
LABELS = {  # (reference, text, x, y, height), centered, not rotated
    'digital': [
        ('J4', 'EXT IN 2.7-20V', 102.58, 124.80, 0.8),
        ('J4', '+', 99.70, 126.20, 0.8),
        ('J5', 'DUT\n5V', 76.10, 22.30, 1.0),
        ('J5', '+', 80.27, 21.60, 0.8),
        ('J6', 'DUT\nEXT', 59.35, 18.70, 0.8),
        ('J6', '+', 68.98, 21.60, 0.8),
    ],
    'analog': [
        ('J8', '4-20mA\nIN', 66.80, 24.25, 1.0),
        ('J8', '+', 79.75, 24.18, 1.0),
        ('J9', '4-20mA\nOUT', 99.25, 23.40, 0.8),
        ('J9', '+', 96.15, 24.20, 0.8),
        ('J9', '-', 86.05, 22.00, 1.0),
        ('J11', '3V3', 125.05, 26.20, 0.8),
        ('J11', 'GND', 120.93, 26.20, 0.8),
        ('J11', '5V', 117.12, 29.10, 0.8),
        ('J11', 'GND', 113.31, 29.10, 0.8),
        # J11 carries DAC signals, not supplies. "+/-12V" is too wide to share a row with the GNDs.
        ('J11', '+/-12V', 109.50, 30.40, 0.8),
        ('J11', 'GND', 105.69, 29.10, 0.8),
        ('J11', 'DAC OUT', 115.60, 32.40, 0.8),
    ],
}


def silk_shapes(fp):
    return [g for g in fp.GraphicalItems() if isinstance(g, pcbnew.PCB_SHAPE) and g.GetLayer() == SILK]


def key(shape):
    b = shape.GetBoundingBox()
    # 1 um steps: the placed copies are rotated, so coordinates can be a few nm off
    return (shape.GetShape(), shape.GetWidth(),
            *(round(v / 1000) for v in (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom())))


def sync_silk(board, proj):
    """Make the F.SilkS shapes of the placed footprints match the library. Returns new marks."""
    new = []
    for folder, name in FOOTPRINTS:
        path = os.path.join(proj, folder)
        if not os.path.exists(os.path.join(path, name + '.kicad_mod')):
            continue
        for fp in board.GetFootprints():
            if fp.GetFPID().GetLibItemName().wx_str() != name:
                continue
            if fp.IsFlipped():
                sys.exit('%s is on the bottom: not handled' % fp.GetReference())
            lib = pcbnew.FootprintLoad(path, name)
            lib.SetPosition(pcbnew.VECTOR2I(0, 0))
            lib.SetOrientation(fp.GetOrientation())
            lib.SetPosition(fp.GetPosition())
            want = {key(s): s for s in silk_shapes(lib)}
            have = {key(s): s for s in silk_shapes(fp)}
            gone = [s for k, s in have.items() if k not in want]
            added = [s for k, s in want.items() if k not in have]
            for s in gone:
                fp.Remove(s)
            for s in added:
                if s.GetShape() != pcbnew.SHAPE_T_CIRCLE:
                    sys.exit('%s: the new mark is not a circle' % fp.GetReference())
                c = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_CIRCLE)
                c.SetLayer(SILK)
                c.SetCenter(s.GetCenter())
                c.SetEnd(s.GetEnd())
                c.SetWidth(s.GetWidth())
                fp.Add(c)
                new.append((fp.GetReference() + ' pin-1 mark', c))
            print('  %-4s %s: %d silk shapes removed, %d added' % (fp.GetReference(), name, len(gone), len(added)))
            if len(added) > 1 or len(gone) > 2:
                sys.exit('More than the pin-1 mark differs from the library: check this footprint first')
    return new


def add_labels(board, labels):
    new = []
    texts = [d for d in board.GetDrawings() if isinstance(d, pcbnew.PCB_TEXT) and d.GetLayer() == SILK]
    for ref, text, x, y, h in labels:
        pos = pcbnew.VECTOR2I(MM(x), MM(y))
        if any(t.GetText() == text and t.GetPosition() == pos for t in texts):
            continue
        t = pcbnew.PCB_TEXT(board)
        t.SetText(text)
        t.SetLayer(SILK)
        t.SetTextSize(pcbnew.VECTOR2I(MM(h), MM(h)))
        t.SetTextThickness(MM(PEN))
        t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_CENTER)
        t.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
        t.SetPosition(pos)
        board.Add(t)
        new.append(('%s "%s"' % (ref, text.replace('\n', ' ')), t))
    return new


def obstacles(board):
    out = []
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        for p in fp.Pads():
            if p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask):
                out.append(('pad', ref, None, p.GetEffectiveShape(pcbnew.F_Cu)))
        for g in list(fp.GraphicalItems()) + [f for f in fp.GetFields() if f.IsVisible()]:
            if g.GetLayer() == SILK:
                out.append(('silk', ref, g, g.GetEffectiveShape(SILK)))
        court = fp.GetCourtyard(pcbnew.F_CrtYd)
        if court.OutlineCount():
            out.append(('courtyard', ref, None, court))
    for v in board.GetTracks():
        if v.Type() == pcbnew.PCB_VIA_T:
            out.append(('via hole', v.GetNetname(), None,
                        pcbnew.SHAPE_CIRCLE(v.GetPosition(), v.GetDrillValue() // 2)))
    for d in board.GetDrawings():
        if d.GetLayer() == SILK:
            out.append(('silk', 'board', d, d.GetEffectiveShape(SILK)))
        elif d.GetLayer() == pcbnew.Edge_Cuts:
            out.append(('edge', 'board', None, d.GetEffectiveShape()))
    return out


def collisions(new, obst):
    bad = []
    for name, item in new:
        # labels use their bounding box (the real strokes for via holes), marks their real shape
        box = pcbnew.SHAPE_POLY_SET()
        strokes = pcbnew.SHAPE_POLY_SET()
        if isinstance(item, pcbnew.PCB_TEXT):
            # TransformShapeToPolygon would give the outline box of a text, not its strokes
            item.TransformTextToPolySet(strokes, 0, MM(0.005), pcbnew.ERROR_OUTSIDE)
            b = item.GetEffectiveShape(SILK).BBox()
            box.NewOutline()
            for x, y in ((b.GetLeft(), b.GetTop()), (b.GetRight(), b.GetTop()),
                         (b.GetRight(), b.GetBottom()), (b.GetLeft(), b.GetBottom())):
                box.Append(x, y)
        else:
            item.TransformShapeToPolygon(strokes, SILK, 0, MM(0.005), pcbnew.ERROR_OUTSIDE)
            box = strokes
        for kind, ref, owner, shape in obst:
            if owner is not None and owner.m_Uuid.AsString() == item.m_Uuid.AsString():
                continue
            gap = MM(CLEAR[kind])
            a, b = box.BBox(), shape.BBox()
            if (a.GetLeft() - gap > b.GetRight() or a.GetRight() + gap < b.GetLeft()
                    or a.GetTop() - gap > b.GetBottom() or a.GetBottom() + gap < b.GetTop()):
                continue
            if kind == 'via hole':
                hit = strokes.Collide(shape, gap)
            elif isinstance(shape, pcbnew.SHAPE_POLY_SET):
                both = pcbnew.SHAPE_POLY_SET(box)
                both.BooleanIntersection(shape)
                hit = both.OutlineCount() > 0
            else:
                hit = box.Collide(shape, gap)
            if hit:
                bad.append('%s is too close to %s of %s' % (name, kind, ref))
    return bad


def check_anchors(board, anchors):
    bad = []
    for ref, (x, y, rot) in anchors.items():
        fp = board.FindFootprintByReference(ref)
        if fp is None:
            bad.append('%s is missing' % ref)
            continue
        p = fp.GetPosition()
        if (abs(pcbnew.ToMM(p.x) - x) > 0.05 or abs(pcbnew.ToMM(p.y) - y) > 0.05
                or abs((fp.GetOrientationDegrees() - rot + 180) % 360 - 180) > 0.1):
            bad.append('%s moved: its labels need new positions' % ref)
    return bad


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default=os.path.join(here, '..', '..', 'pcb'))
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()

    bad, todo = [], []
    for name in ('digital', 'analog'):
        proj = os.path.abspath(os.path.join(args.root, 'benchpod-' + name))
        locks = glob.glob(os.path.join(proj, '~*.lck'))
        if locks and not args.check:
            sys.exit('%s is open in KiCad (%s): close it first' % (name, os.path.basename(locks[0])))
        pcb = os.path.join(proj, 'vbench-pod.kicad_pcb')
        print(name)
        board = pcbnew.LoadBoard(pcb)
        bad += ['%s: %s' % (name, m) for m in check_anchors(board, ANCHORS[name])]
        new = sync_silk(board, proj) + add_labels(board, LABELS[name])
        bad += ['%s: %s' % (name, m) for m in collisions(new, obstacles(board))]
        for label, _ in new:
            print('  new: ' + label)
        todo.append((name, pcb, board, new))

    if bad:
        print('\nNothing written:\n  ' + '\n  '.join(bad))
        return 1
    for name, pcb, board, new in todo:
        if new and not args.check:
            # True: leave the .kicad_pro alone
            pcbnew.SaveBoard(pcb, board, True)
        print('%s: %d new items%s' % (name, len(new), ' (check only)' if args.check else ', saved' if new else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Export JLCPCB fabrication + assembly files into jlc/.

Run with KiCad's bundled Python (pcbnew) after routing:
  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/3.9/bin/python3 tools/export_jlc.py

Writes jlc/gerbers/*.g* + drill files, jlc/wifi-bridge-gerbers.zip, jlc/bom.csv (Comment, Designator,
Footprint, LCSC Part #) and jlc/cpl.csv (Designator, Mid X, Mid Y, Layer, Rotation). Parts marked DNP or
without an LCSC number are left out of both. Check the rotations in JLC's assembly preview before ordering.
"""
import csv, os, shutil, subprocess, zipfile
from collections import OrderedDict
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
PRJ = os.path.abspath(os.path.join(HERE, '..'))
PCB = os.path.join(PRJ, 'wifi-bridge.kicad_pcb')
OUT = os.path.join(PRJ, 'jlc')
GERB = os.path.join(OUT, 'gerbers')
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(GERB)

layers = 'F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts'
subprocess.run(['kicad-cli', 'pcb', 'export', 'gerbers', '--layers', layers, '--subtract-soldermask',
                '--no-x2', '--use-drill-file-origin', '-o', GERB + '/', PCB], check=True, capture_output=True)
subprocess.run(['kicad-cli', 'pcb', 'export', 'drill', '--format', 'excellon', '--excellon-separate-th',
                '--generate-map', '--map-format', 'gerberx2', '--drill-origin', 'absolute', '-u', 'mm',
                '-o', GERB + '/', PCB], check=True, capture_output=True)
with zipfile.ZipFile(os.path.join(OUT, 'wifi-bridge-gerbers.zip'), 'w', zipfile.ZIP_DEFLATED) as z:
    for f in sorted(os.listdir(GERB)):
        z.write(os.path.join(GERB, f), f)

board = pcbnew.LoadBoard(PCB)
# JLC measures positions from the board's lower-left corner with Y up.
bb = board.GetBoardEdgesBoundingBox()
x0, y1 = bb.GetLeft(), bb.GetBottom()
bom = OrderedDict()
cpl = []
for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
    ref = fp.GetReference()
    lcsc = fp.GetFieldText('LCSC') if fp.HasField('LCSC') else ''
    if fp.IsDNP() or fp.IsExcludedFromBOM() or not lcsc:
        continue
    fpname = str(fp.GetFPID().GetLibItemName())
    key = (fp.GetValue(), fpname, lcsc)
    bom.setdefault(key, []).append(ref)
    pos = fp.GetPosition()
    side = 'Top' if fp.GetLayer() == pcbnew.F_Cu else 'Bottom'
    cpl.append([ref, '%.4fmm' % ((pos.x - x0) / 1e6), '%.4fmm' % ((y1 - pos.y) / 1e6), side,
                '%g' % (fp.GetOrientationDegrees() % 360)])

with open(os.path.join(OUT, 'bom.csv'), 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['Comment', 'Designator', 'Footprint', 'LCSC Part #'])
    for (val, fpname, lcsc), refs in bom.items():
        w.writerow([val, ','.join(refs), fpname, lcsc])
with open(os.path.join(OUT, 'cpl.csv'), 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
    w.writerows(cpl)
print(f'{len(cpl)} placed parts, {len(bom)} BOM lines ->', OUT)

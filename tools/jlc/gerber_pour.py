"""Copper pour check on the plotted gerbers (part of check i).

The zone-fill check (b) proves the saved board file has current fills. This proves the fills also
reached the gerber files: for every copper layer, the area of the filled regions (G36/G37) in the
gerber must be at least the filled zone area of that layer in the board file.

Also the coordinate-frame check: gerbers, drill files and the CPL must share one origin, or JLC
shows the holes or the parts shifted against the copper.

No KiCad imports here, so the self-test can use it too.
"""
import re

TOLERANCE = 0.02      # the gerber may hold up to 2% less area than the board file reports


def region_area_mm2(text):
    """Total area in mm2 of all G36/G37 regions in a gerber file, and the number of regions."""
    m = re.search(r'%FSLAX(\d)(\d)Y(\d)(\d)\*%', text)
    if not m:
        raise ValueError('no format statement (%FSLA...) in the gerber file')
    scale = 10.0 ** int(m.group(2))
    unit = 25.4 if '%MOIN*%' in text else 1.0
    total, count = 0.0, 0
    for region in re.findall(r'G36\*(.*?)G37\*', text, re.S):
        count += 1
        x = y = 0.0
        contour = []

        def close(c):
            if len(c) < 3:
                return 0.0
            s = 0.0
            for i in range(len(c)):
                x0, y0 = c[i]
                x1, y1 = c[(i + 1) % len(c)]
                s += x0 * y1 - x1 * y0
            return abs(s) / 2.0

        for cmd in region.split('*'):
            cmd = cmd.strip()
            mm = re.match(r'^(?:G0?[123])?(?:X(-?\d+))?(?:Y(-?\d+))?(?:I-?\d+)?(?:J-?\d+)?D0?([12])$', cmd)
            if not mm or (mm.group(1) is None and mm.group(2) is None):
                continue
            if mm.group(1) is not None:
                x = int(mm.group(1)) / scale * unit
            if mm.group(2) is not None:
                y = int(mm.group(2)) / scale * unit
            if mm.group(3) == '2':               # move: a new contour starts
                total += close(contour)
                contour = [(x, y)]
            else:
                contour.append((x, y))
        total += close(contour)
    return total, count


def pour_problems(zone_area, gerber_text):
    """zone_area: {'F.Cu': mm2, ...} from the board file. gerber_text: {'F.Cu': file content}.
    Returns (problems, info lines)."""
    problems, info = [], []
    for layer in sorted(zone_area):
        want = zone_area[layer]
        if want <= 0:
            continue
        if layer not in gerber_text:
            problems.append('%s: zones fill %.0f mm2 in the board file but there is no gerber for it' % (layer, want))
            continue
        try:
            got, n = region_area_mm2(gerber_text[layer])
        except ValueError as e:
            problems.append('%s: %s' % (layer, e))
            continue
        if n == 0:
            problems.append('%s: zones fill %.0f mm2 in the board file but the gerber has no filled copper areas'
                            % (layer, want))
        elif got < want * (1 - TOLERANCE):
            problems.append('%s: zones fill %.0f mm2 in the board file but the gerber only has %.0f mm2 of '
                            'filled copper areas' % (layer, want, got))
        else:
            info.append('%s %.0f mm2' % (layer, want))
    return problems, info


def gerber_extents(text):
    """(xmin, xmax, ymin, ymax) in mm of all coordinates in a gerber file, or None."""
    m = re.search(r'%FSLAX(\d)(\d)Y(\d)(\d)\*%', text)
    if not m:
        return None
    scale = 10.0 ** int(m.group(2))
    unit = 25.4 if '%MOIN*%' in text else 1.0
    pts = [(int(x) / scale * unit, int(y) / scale * unit) for x, y in re.findall(r'X(-?\d+)Y(-?\d+)D0?[12]\*', text)]
    if not pts:
        return None
    return (min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts))


def drill_points(text):
    """Hole positions in mm from an Excellon file written with decimal coordinates."""
    unit = 25.4 if re.search(r'^INCH', text, re.M) else 1.0
    return [(float(x) * unit, float(y) * unit) for x, y in re.findall(r'X(-?\d+\.\d+)Y(-?\d+\.\d+)', text)]


def frame_problems(edge_text, drill_texts, cpl_xy, expected, tol=0.2):
    """edge_text: the Edge.Cuts gerber. drill_texts: {file name: content}. cpl_xy: [(ref, x, y)].
    expected: (xmin, xmax, ymin, ymax) of the board outline in the frame the CPL was written in.
    Returns (problems, info line)."""
    problems = []
    ext = gerber_extents(edge_text)
    if ext is None:
        return ['Edge.Cuts gerber has no coordinates, cannot check the origin'], ''
    for label, got, want in zip(('left', 'right', 'bottom', 'top'), ext, expected):
        if abs(got - want) > tol:
            problems.append('origin mismatch: board %s edge is at %.3f mm in the gerbers but at %.3f mm in the '
                            'frame of the CPL' % (label, got, want))
    xmin, xmax, ymin, ymax = ext
    for name, text in sorted(drill_texts.items()):
        out = [p for p in drill_points(text) if not (xmin - tol <= p[0] <= xmax + tol and ymin - tol <= p[1] <= ymax + tol)]
        if out:
            problems.append('%s: %d holes lie outside the board outline of the gerbers (first at %.3f, %.3f): '
                            'the drill file uses another origin' % (name, len(out), out[0][0], out[0][1]))
    out = [c for c in cpl_xy if not (xmin - tol <= c[1] <= xmax + tol and ymin - tol <= c[2] <= ymax + tol)]
    if out:
        problems.append('CPL: %d parts lie outside the board outline of the gerbers (first %s at %.3f, %.3f)'
                        % (len(out), out[0][0], out[0][1], out[0][2]))
    return problems, ('gerbers, drill files and CPL share one origin: outline x %.3f..%.3f, y %.3f..%.3f mm'
                      % ext)

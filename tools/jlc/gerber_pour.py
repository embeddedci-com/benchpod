"""Copper pour check on the plotted gerbers (part of check i).

The zone-fill check (b) proves the saved board file has current fills. This proves the fills also
reached the gerber files: for every copper layer, the area of the filled regions (G36/G37) in the
gerber must be at least the filled zone area of that layer in the board file.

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

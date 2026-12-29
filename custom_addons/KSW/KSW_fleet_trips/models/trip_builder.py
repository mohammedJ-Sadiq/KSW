"""From GPS points and delivery notes to water trips. Plain functions, no database.

Measured on T147, 14 to 27 Dec 2026: 62 of 63 delivery notes matched a run (the
63rd was under way), and at every client whose location is approved the truck
had stopped within 200 m of it.
"""
import re
from datetime import timedelta
from statistics import median

from odoo.addons.KSW_eagle_iot.models.eagle_external import haversine_km
from odoo.addons.KSW_eagle_iot.models.eagle_live import MOVING_KMH, _iso_to_dt

from . import fuel_analysis

SITE_VISIT_MIN = 4       # shorter than this at the filling site is driving past it
SILENT_GAP = timedelta(minutes=30)
STOP_KM = 0.25           # positions this close together are one stop
STOP_MIN = 6             # a shorter stop is traffic
SAME_PLACE_KM = 0.5      # queueing, then dispensing a few metres on, is one stop
NEAR_CLIENT_KM = 1.0     # stopped at the client (camps and rigs are large)
PUMP_KM = 0.15           # stopped at the pumps: every refill of T147 was within 50 m of the others there
YARD_KM = 5.0            # a run that stays nearer than this is a yard errand unless a client is there
NOTE_EARLY = timedelta(hours=10)     # the note is issued up to this long before the truck leaves ...
NOTE_LATE = timedelta(hours=4)       # ... or typed up to this long after it left
SKIP_NOTE, SKIP_RUN = 2.5, 0.4       # cost of leaving a note / a run without its pair
IMPOSSIBLE = 1e6
STATION_NAMES = re.compile(r'\b(sasco|al ?drees|petromin|naft|tas-?helat|petrol|fuel|gas station)\b|ساسكو|الدريس|بترومين|نفط|تسهيلات|محطة', re.I)


def find_runs(points, sites):
    """Runs away from the filling sites: ``sites`` is [(lat, lng, radius_km)].

    A run starts when the truck leaves a site and ends when it is back at one
    for SITE_VISIT_MIN; it needs at least one stop. ``back`` is False while the
    truck is still out; ``fill_from`` is False when the points start mid-visit.
    """
    pts = [(_iso_to_dt(p['t']), p['lat'], p['lng'], p.get('km') or 0.0,
            bool(p.get('ign')) and (p.get('spd') or 0) < MOVING_KMH) for p in points]

    def site_of(p):
        for i, (lat, lng, radius) in enumerate(sites):
            if haversine_km(lat, lng, p[1], p[2]) <= radius:
                return i
        return None

    # Alternate blocks [site index or None, first, last]; short site blocks are driving past.
    blocks = []
    for i, p in enumerate(pts):
        site = site_of(p)
        if blocks and blocks[-1][0] == site:
            blocks[-1][2] = i
        else:
            blocks.append([site, i, i])
    merged = []
    for n, (site, first, last) in enumerate(blocks):
        until = pts[blocks[n + 1][1]][0] if n + 1 < len(blocks) else pts[last][0]
        if site is not None and n + 1 < len(blocks) and until - pts[first][0] < timedelta(minutes=SITE_VISIT_MIN):
            site = None
        if merged and merged[-1][0] == site:
            merged[-1][2] = last
        else:
            merged.append([site, first, last])

    runs = []
    for n, (site, first, last) in enumerate(merged):
        if site is not None:
            continue
        before = merged[n - 1] if n else None
        after = merged[n + 1] if n + 1 < len(merged) else None
        stops = find_stops(pts[first:last + 1])
        if not stops or not before:
            continue        # no stop: nothing delivered; no departure: the run began before the points do
        lat, lng, _r = sites[before[0]]
        runs.append({
            'site': before[0],
            'fill_from': pts[before[1]][0] if n > 1 else False,
            'out': pts[first][0],
            'back': pts[after[1]][0] if after else False,
            'stops': stops,
            'far_km': max(haversine_km(lat, lng, p[1], p[2]) for p in pts[first:last + 1]),
            'km': sum(p[3] for p in pts[first:(after[1] if after else last) + 1]),
            'idle': _idle_minutes(pts[first:(after[1] if after else last) + 1]),
            'track': [(p[0], p[3]) for p in pts[first:(after[1] if after else last) + 1]],
        })
    return runs


def _idle_minutes(pts):
    """Engine on, standing: pumping at the client and waiting. Silence counts nowhere."""
    gaps = (b[0] - a[0] for a, b in zip(pts, pts[1:]) if a[4])
    return sum(g.total_seconds() / 60 for g in gaps if g <= SILENT_GAP)


def find_stops(pts):
    stops, i = [], 0
    while i < len(pts):
        j = i
        while j + 1 < len(pts) and haversine_km(pts[i][1], pts[i][2], pts[j + 1][1], pts[j + 1][2]) <= STOP_KM:
            j += 1
        if pts[j][0] - pts[i][0] >= timedelta(minutes=STOP_MIN):
            mid = pts[(i + j) // 2]
            last = stops[-1] if stops else None
            if last and haversine_km(last['lat'], last['lng'], mid[1], mid[2]) <= SAME_PLACE_KM:
                last['end'] = pts[j][0]
            else:
                stops.append({'start': pts[i][0], 'end': pts[j][0], 'lat': mid[1], 'lng': mid[2]})
            i = j + 1
        else:
            i += 1
    return stops


def nearest_stop(run, places):
    """(stop, km) of the run's stop nearest to any of ``places``."""
    return min(((s, haversine_km(s['lat'], s['lng'], lat, lng)) for s in run['stops'] for lat, lng in places),
               key=lambda x: x[1])


def longest_stop(run):
    """Where it delivered, when nobody located the client: never the fuel station, if it stopped elsewhere."""
    return max([s for s in run['stops'] if not s.get('refill')] or run['stops'], key=lambda s: s['end'] - s['start'])


def event_place(points, event):
    """{'lat', 'lng', 'start', 'end', 'address'}: where the truck stood when the tank level jumped, or {}.

    The readings on both sides can be minutes apart; the GPS points between
    them show the stop itself.
    """
    margin = timedelta(minutes=20)
    pts = [(_iso_to_dt(p['t']), p['lat'], p['lng'], p.get('addr') or '') for p in points]
    pts = [p for p in pts if event['start'] - margin <= p[0] <= event['end'] + margin]
    stops = [s for s in find_stops(pts) if s['start'] <= event['end'] and s['end'] >= event['start']]
    if not stops:
        return {}
    stop = max(stops, key=lambda s: min(s['end'], event['end']) - max(s['start'], event['start']))
    there = [p[3] for p in pts if stop['start'] <= p[0] <= stop['end'] and p[3]]
    # The address changes with every few metres; the one that names the station says most.
    named = [a for a in there if STATION_NAMES.search(a)] if event['kind'] == 'refill' else []
    return dict(stop, address=(named or there[len(there) // 2:] or [''])[0], named=bool(named))


def pump_stops(points, pumps):
    """The finished stops at known fuel pumps, ``pumps`` being [(lat, lng)]: like ``event_place``."""
    if not points or not pumps:
        return []
    pts = [(_iso_to_dt(p['t']), p['lat'], p['lng'], p.get('addr') or '') for p in points]
    found = []
    for stop in find_stops(pts):
        if stop['end'] >= pts[-1][0]:
            continue        # still there
        if min(haversine_km(stop['lat'], stop['lng'], lat, lng) for lat, lng in pumps) > PUMP_KM:
            continue
        there = [p[3] for p in pts if stop['start'] <= p[0] <= stop['end'] and p[3]]
        named = [a for a in there if STATION_NAMES.search(a)]
        found.append(dict(stop, address=(named or there or [''])[0], named=bool(named)))
    return found


def pair_cost(note, run, located, learned):
    wait = run['out'] - note['time']
    if wait > NOTE_EARLY or -wait > NOTE_LATE:
        return IMPOSSIBLE
    minutes = wait.total_seconds() / 60
    cost = minutes / 300 if minutes >= 0 else -minutes / 150
    place, seen = located.get(note['client']), learned.get(note['client'])
    if place:
        near = nearest_stop(run, [place])[1] <= NEAR_CLIENT_KM
        if not near and run['far_km'] < YARD_KM:
            return IMPOSSIBLE
        return cost + (0 if near else 4)
    if run['far_km'] < YARD_KM:
        return IMPOSSIBLE
    if seen:
        return cost + (0 if nearest_stop(run, seen)[1] <= NEAR_CLIENT_KM * 1.5 else 1.2)
    return cost


def match(notes, runs, located, learned=None):
    """Pair notes with runs, both in time order: [(note or None, run or None)].

    ``located``: {client: (lat, lng)} approved locations; ``learned``:
    {client: [(lat, lng)]} where the truck stopped for that client before.
    Two notes issued a minute apart are two runs in a row, which only an
    alignment of the whole sequence gets right (not nearest note first).
    """
    notes, runs = sorted(notes, key=lambda n: n['time']), sorted(runs, key=lambda r: r['out'])
    learned = {k: list(v) for k, v in (learned or {}).items()}
    pairs = []
    for _round in range(3):         # places learned in one round settle doubtful pairs in the next
        pairs = _align(notes, runs, located, learned)
        for note, run in pairs:
            if note and run and note['client'] not in located:
                stop = longest_stop(run)
                learned.setdefault(note['client'], []).append((stop['lat'], stop['lng']))
    return pairs


def _align(notes, runs, located, learned):
    # The middle of the places seen, so one wrong pair does not teach a wrong place.
    learned = {k: [(median(p[0] for p in v), median(p[1] for p in v))] for k, v in learned.items() if v}
    A, B = len(notes), len(runs)
    best = [[0.0] * (B + 1) for _ in range(A + 1)]
    step = {}
    for a in range(A + 1):
        for b in range(B + 1):
            options = []
            if a and b:
                options.append((best[a - 1][b - 1] + pair_cost(notes[a - 1], runs[b - 1], located, learned), 'pair'))
            if a:
                options.append((best[a - 1][b] + SKIP_NOTE, 'note'))
            if b:
                options.append((best[a][b - 1] + SKIP_RUN, 'run'))
            if options:
                best[a][b], step[a, b] = min(options)
    pairs, a, b = [], A, B
    while a or b:
        kind = step[a, b]
        pairs.append((notes[a - 1] if kind != 'run' else None, runs[b - 1] if kind != 'note' else None))
        a, b = a - (kind != 'run'), b - (kind != 'note')
    return pairs[::-1]


def client_stop(note, run, located, learned=None):
    """(stop, metres to the approved location or None) where the water was dispensed."""
    place = note and located.get(note['client'])
    if place:
        stop, km = nearest_stop(run, [place])
        return (stop, round(km * 1000)) if km <= NEAR_CLIENT_KM else (longest_stop(run), round(km * 1000))
    return longest_stop(run), None


def diesel(readings, run, next_out=None, events=()):
    """Diesel of a run: {'start', 'end', 'used', 'refilled', 'lost'} or {}.

    ``readings`` is [(time, level %)] in order. Fuel moves in the tank while
    driving (T147 read 80 then 82 within five minutes), so each end is the
    median of up to five readings taken at the filling site. While the truck is
    still out, the end is its latest readings: what the trip used so far.

    ``events`` are the refills and losses found in the same readings. They are
    taken out first, so used = start + refilled - lost - end.
    """
    quarter = timedelta(minutes=20)
    burned = burned_levels(readings, events)
    fill_from = run['fill_from'] or run['out'] - quarter
    before = [v for t, v in burned if max(fill_from, run['out'] - 3 * quarter) <= t <= run['out']][-5:] \
        or [v for t, v in burned if run['out'] <= t <= run['out'] + quarter / 2][:1]
    if run['back']:
        until = min(run['back'] + 2 * quarter, next_out or run['back'] + 2 * quarter)
        after = [v for t, v in burned if run['back'] <= t <= until][:5] \
            or [v for t, v in burned if run['back'] - quarter / 2 <= t <= run['back']][-1:]
    else:
        after = [v for t, v in burned if t > run['out']][-3:]
    if not before or not after:
        return {}
    during = [e for e in events if e['end'] > run['out'] and (not run['back'] or e['end'] <= run['back'] + quarter / 4)]
    refilled = sum(e['change'] for e in during if e['kind'] == 'refill')
    lost = -sum(e['change'] for e in during if e['kind'] == 'drop')
    start = median(before) + fuel_analysis.change_until(events, run['out'])
    return {'start': start, 'end': median(after) + start - median(before) + refilled - lost, 'refilled': refilled, 'lost': lost,
            'used': max(median(before) - median(after), 0.0)}


def burned_levels(readings, events):
    """[(time, level)] with refills and losses taken out."""
    return [(r['time'], r['level']) for r in fuel_analysis.corrected([{'time': t, 'level': v} for t, v in readings], events)]

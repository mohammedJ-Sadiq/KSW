"""Diesel events and expected use from tank-level readings. Plain functions, no database.

The method is the one fuel-monitoring systems share: smooth the readings,
judge a drop only while the vehicle stands (fuel moves in the tank on the
road), ask for a minimum size, and check that the level did not come back.
A trip is compared with the same truck's own trips to the same client.

``readings`` are dicts in time order: time, level (%), odo (km), ignition.
"""
from datetime import timedelta
from statistics import median

STAND_KM = 0.3               # the odometer moved less than this: the truck stands
MIN_DROP = 5                 # points of the tank; smaller is the sensor and the slope of the parking place
MIN_REFILL = 10
BURN_PER_HOUR = 1.5          # points an hour the engine may use standing: idling and the water pump
SETTLE = 3                   # readings whose median is a settled level
SILENCE = timedelta(minutes=20)     # no reading for this long: the levels on both sides are compared
BURN_PER_KM = 0.12           # points a km no truck of ours exceeds (72 L per 100 km on a 600 L tank)
MIN_SILENT_DROP = 5.5        # beyond the distance and the hours; read on the road, so a little more is asked
CONFIRM_KM = 3.0             # readings this soon after leaving still move too much to confirm anything
SENSOR_KM = 150              # driven this far without any change: the level is not being measured
MIN_SAME_CLIENT, MIN_SAME_TRUCK = 4, 6       # trips needed before anything is called unusual
TOLERANCE_POINTS, TOLERANCE_SHARE = 3.0, 0.3


def smooth(levels):
    """Median of three neighbours: one odd reading never makes an event."""
    if len(levels) < 3:
        return list(levels)
    inner = [median(levels[i - 1:i + 2]) for i in range(1, len(levels) - 1)]
    return [levels[0]] + inner + [levels[-1]]


def standing_blocks(readings):
    """[(first, last)] index ranges where the truck stood still, single readings included."""
    blocks, start = [], 0
    for i in range(1, len(readings) + 1):
        if i == len(readings) or abs(readings[i]['odo'] - readings[start]['odo']) > STAND_KM:
            blocks.append((start, i - 1))
            start = i
    return blocks


def _burned(readings, first, last):
    """Points the engine may have used between two readings of a standing truck."""
    hours = sum((b['time'] - a['time']).total_seconds() / 3600
                for a, b in zip(readings[first:last], readings[first + 1:last + 1]) if a['ignition'])
    return hours * BURN_PER_HOUR


def find_level_events(readings):
    """Drops and refills while standing: [{'kind', 'start', 'end', 'before', 'after', 'change', 'engine_off'}]."""
    events = []
    for first, last in standing_blocks(readings):
        if last == first:
            continue
        levels = smooth([r['level'] for r in readings[first:last + 1]])
        # Cut the stop at every refill, then judge each part on its own: a tank
        # emptied and filled again in one night is two events, not none.
        parts, begin = [], 0
        for i in range(1, len(levels)):
            if i <= begin:
                continue        # still inside the refill just found
            low = min(levels[begin:i])
            if levels[i] - low >= MIN_REFILL and median(levels[i:i + SETTLE]) - low >= MIN_REFILL:
                bottom = begin + levels[begin:i].index(low)
                top = i
                while top + 1 < len(levels) and levels[top + 1] > levels[top]:
                    top += 1
                parts.append((begin, bottom))
                events.append(_event('refill', readings, first + bottom, first + top, low, levels[top]))
                begin = top
        parts.append((begin, len(levels) - 1))
        for a, b in parts:
            event = _drop(readings, levels, first, a, b, confirm=(first + b == last))
            if event:
                events.append(event)
    events += _silent_drops(readings)
    return sorted(events, key=lambda e: e['start'])


def _silent_drops(readings):
    """Diesel gone while the tracker sent nothing and the truck moved: more than the distance explains."""
    events = []
    for i in range(1, len(readings)):
        a, b = readings[i - 1], readings[i]
        km = b['odo'] - a['odo']
        if b['time'] - a['time'] < SILENCE or not STAND_KM < km < 2000:
            continue        # a standing truck is judged above; a jump of the odometer is not a distance
        before = median(r['level'] for r in readings[max(0, i - SETTLE):i])
        after = median(r['level'] for r in readings[i:i + SETTLE])
        if len(readings) - i < SETTLE:
            continue        # wait for a settled level
        hours = (b['time'] - a['time']).total_seconds() / 3600
        if before - after - km * BURN_PER_KM - hours * BURN_PER_HOUR >= MIN_SILENT_DROP:
            events.append(dict(_event('drop', readings, i - 1, i, before, after), engine_off=False, silent=True))
    return events


def _event(kind, readings, a, b, before, after):
    return {'kind': kind, 'start': readings[a]['time'], 'end': readings[b]['time'], 'before': before, 'after': after,
            'change': after - before, 'engine_off': not any(r['ignition'] for r in readings[a:b + 1])}


def _drop(readings, levels, first, a, b, confirm):
    if b <= a:
        return None
    before = median(levels[a:min(a + SETTLE, b)])
    after = median(levels[max(b - SETTLE + 1, a + 1):b + 1])
    # The steepest place says when it happened.
    at = max(range(a + 1, b + 1), key=lambda i: levels[i - 1] - levels[i])
    if before - after - _burned(readings, first + a, first + b) < MIN_DROP:
        # Short stops have too few readings for medians on both sides; look across the step itself.
        before, after = median(levels[max(a, at - SETTLE):at]), median(levels[at:min(at + SETTLE, b + 1)])
        if before - after - _burned(readings, first + at - 1, first + min(at + SETTLE - 1, b)) < MIN_DROP:
            return None
    if confirm:
        # The truck drove on: the lower level must still be there, or it was only the slope it stood on.
        left = readings[first + b]['odo']
        later = [r['level'] for r in readings[first + b + 1:] if r['odo'] - left > CONFIRM_KM][:5]
        if later and median(later) > before - MIN_DROP + 1:
            return None
        if not later and b - at < 1:
            return None         # a single low reading, nothing after it yet: wait for the next one
    return _event('drop', readings, first + at - 1, first + at, before, after)


def find_dead_sensor(readings):
    """The last stretch without any change over SENSOR_KM, or None."""
    if not readings:
        return None
    first = len(readings) - 1
    while first and readings[first - 1]['level'] == readings[-1]['level']:
        first -= 1
    if readings[-1]['odo'] - readings[first]['odo'] < SENSOR_KM:
        return None
    level = readings[-1]['level']
    return {'kind': 'sensor', 'start': readings[first]['time'], 'end': readings[-1]['time'], 'before': level,
            'after': level, 'change': 0, 'engine_off': False}


def split_trip(readings, start, end, arrive, leave):
    """Points used loaded, at the client and empty: (out, client, back) or None.

    ``readings`` is [(time, level)]; ``start`` / ``end`` are the levels at the
    filling site. Each part is within a point or two: meant for averages.
    """
    arrived = [v for t, v in readings if arrive - timedelta(minutes=3) <= t <= min(arrive + timedelta(minutes=15), leave)][:SETTLE]
    left = [v for t, v in readings if arrive <= t <= leave][-SETTLE:]
    if not arrived or not left:
        return None
    a, b = min(median(arrived), start), median(left)
    b = max(min(a, b), end)
    a = max(a, b)
    return start - a, a - b, b - end


def expected_use(km, same_client, same_truck):
    """What this trip should have used: {'expected', 'limit', 'basis', 'count'} or None.

    ``same_client``: points used by this truck's earlier trips to this client;
    ``same_truck``: [(points, km)] of its earlier trips anywhere, judged by distance.
    """
    if len(same_client) >= MIN_SAME_CLIENT:
        values, basis = same_client, 'client'
    elif len(same_truck) >= MIN_SAME_TRUCK and km:
        values, basis = [used / dist * km for used, dist in same_truck if dist], 'truck'
    else:
        return None
    middle = median(values)
    spread = 1.4826 * median(abs(v - middle) for v in values)     # the usual spread, blind to a few odd trips
    return {'expected': middle, 'basis': basis, 'count': len(values),
            'limit': middle + max(TOLERANCE_POINTS, TOLERANCE_SHARE * middle, 3 * spread)}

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
NEAR_FULL = 95               # a brimmed tank holds more than the gauge shows: from here up it hardly moves (T147: 4 points in 187 km)
NEAR_FULL_SHARE = 0.25       # more of the distance than this at such a level: the use is not known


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


def find_refills(readings):
    """Refills, standing or not: nothing else raises the settled level by MIN_REFILL.

    The truck may have left the station before the next reading (T147, 27 Dec: 76
    at the pump, 100 seven hundred metres on), so standing still is not asked.
    """
    levels = [r['level'] for r in readings]
    events, begin, i = [], 0, 1
    while i < len(readings) - 1:        # one high reading with nothing after it: wait for the next one
        top = i
        while (top + 1 < len(readings) and levels[top + 1] > levels[top]
               and readings[top + 1]['odo'] - readings[i]['odo'] <= STAND_KM):
            top += 1                    # still filling
        # A fill read half way: go back to where it began, at the same stop.
        bottom = i - 1
        while bottom > begin and levels[bottom - 1] < levels[bottom] and (
                readings[i - 1]['odo'] - readings[bottom - 1]['odo'] <= STAND_KM):
            bottom -= 1
        before = median(levels[max(begin, bottom - SETTLE + 1):bottom + 1])
        after = median(levels[top:top + SETTLE])
        if levels[i] > levels[i - 1] and min(levels[top], after) - before >= MIN_REFILL and top + 1 < len(readings):
            events.append(_event('refill', readings, bottom, top, before, after))
            begin, i = top, top + 1
        else:
            i += 1
    return events


def corrected(readings, events):
    """The same readings as if nothing had been filled or lost: only what the truck burned.

    Readings taken during an event are left out.
    """
    kept = []
    for r in readings:
        if any(e['start'] < r['time'] < e['end'] for e in events):
            continue
        kept.append(dict(r, level=r['level'] - change_until(events, r['time'])))
    return kept


def change_until(events, time):
    return sum(e['change'] for e in events if e['end'] <= time)


def find_level_events(readings):
    """Drops and refills: [{'kind', 'start', 'end', 'before', 'after', 'change', 'engine_off'}]."""
    refills = find_refills(readings)
    burned = corrected(readings, refills)
    drops = []
    for first, last in standing_blocks(burned):
        # Each part between two refills is judged on its own: a tank emptied
        # and filled again in one night is two events, not none.
        cuts = [i for i in range(first + 1, last + 1)
                if any(burned[i - 1]['time'] < e['end'] <= burned[i]['time'] for e in refills)]
        for a, b in zip([first] + cuts, [c - 1 for c in cuts] + [last]):
            confirm = b == last
            if confirm and last + 1 < len(burned) and burned[last + 1]['odo'] - burned[last]['odo'] <= STAND_KM and not any(
                    burned[last]['time'] < e['end'] <= burned[last + 1]['time'] for e in refills):
                b += 1          # just rolling off: this reading still tells how the stop ended
            levels = smooth([r['level'] for r in burned[a:b + 1]])
            event = _drop(burned, levels, a, 0, b - a, confirm)
            if event:
                drops.append(event)
    # With the standing drops out as well, or one just after a silence is found twice.
    drops += [dict(e, before=e['before'] + change_until(drops, e['start'])) for e in _silent_drops(corrected(burned, drops))]
    for event in drops:         # back to the levels the gauge showed
        event['before'] += change_until(refills, event['start'])
        event['after'] = event['before'] + event['change']
    return sorted(refills + drops, key=lambda e: e['start'])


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
    # The steepest place says when it happened, and the fall is followed to both its
    # ends: read half way (97, 82, 52 in eight minutes) it is still one loss.
    at = max(range(a + 1, b + 1), key=lambda i: levels[i - 1] - levels[i])
    top, bottom = at - 1, at
    while top > a and levels[top - 1] - levels[top] > 1:
        top -= 1
    while bottom < b and levels[bottom] - levels[bottom + 1] > 1:
        bottom += 1
    before = median(levels[a:min(a + SETTLE, top + 1)])
    after = median(levels[max(b - SETTLE + 1, bottom):b + 1])
    if before - after - _burned(readings, first + a, first + b) < MIN_DROP:
        # Over a long stop the engine explains it; look across the fall itself.
        before = median(levels[max(a, top - SETTLE + 1):top + 1])
        after = median(levels[bottom:min(bottom + SETTLE, b + 1)])
        if before - after - _burned(readings, first + top, first + min(bottom + SETTLE - 1, b)) < MIN_DROP:
            return None
    if confirm:
        # The truck drove on: the lower level must still be there, or it was only the slope it stood on.
        left = readings[first + b]['odo']
        later = [r['level'] for r in readings[first + b + 1:] if r['odo'] - left > CONFIRM_KM][:5]
        if later and median(later) > before - MIN_DROP + 1:
            return None
        if not later and b == bottom:
            return None         # a single low reading, nothing after it yet: wait for the next one
    return _event('drop', readings, first + top, first + bottom, before, after)


def near_full(readings):
    """Was too much of the distance driven while the gauge stood at NEAR_FULL or above?"""
    legs = [(b['odo'] - a['odo'], min(a['level'], b['level']) >= NEAR_FULL) for a, b in zip(readings, readings[1:])
            if 0 < b['odo'] - a['odo'] < 2000]
    return sum(km for km, near in legs if near) > NEAR_FULL_SHARE * sum(km for km, _near in legs)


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

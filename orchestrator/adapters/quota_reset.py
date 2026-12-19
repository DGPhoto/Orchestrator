"""Conservative quota reset parsing, independent of unrelated timestamps."""
import datetime as dt
import math
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_RESET_DELAY = 8 * 86400
RESET_PARSER_VERSION = 6
# Providers print clock times rounded to the minute or hour ("try again at 3:00 PM",
# "resets 5pm"). A time that has just passed means the reset is imminent or due, not
# the same time tomorrow or next year (C50): retry shortly instead.
ROUNDED_RESET_GRACE = 30 * 60
ROUNDED_RESET_RETRY = 60
_ISO = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})'
_PREFIX = r'(?<![\w-])(?:try again|retry|available again|resets?)'
_KEY = r'(?<![\w-])(?:"(?:reset|resets_at|resetsAt|reset_at)"|(?:reset|resets_at|resetsAt|reset_at))\s*[:=]\s*'
_MONTHS = {name.lower(): i for i, name in enumerate(('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'), 1)}
_MONTHS.update({name[:3]: i for name, i in tuple(_MONTHS.items())})
_MONTH = r'(?:' + '|'.join(sorted(_MONTHS, key=len, reverse=True)) + r')'
# No bare integers: a time needs minutes or AM/PM. A date needs an actual time.
_TIME = r'(?P<h>\d{1,2})(?:(?::(?P<m>\d{2}))[ \t]*(?P<ampm>am|pm)?|[ \t]*(?P<ampm_only>am|pm))'
_TAIL = r'(?![\w:/\d-])(?:[ \t]*\((?P<zone>[^)\r\n]+)\))?(?![ \t]*\()'


def finite_time(value):
    return type(value) in (int, float) and math.isfinite(value)


def valid_reset(value, now):
    return finite_time(value) and now < value <= now + MAX_RESET_DELAY


def plausible_reset(value, now):
    # The scheduler can receive a previously valid provider time after it passed.
    return finite_time(value) and now - MAX_RESET_DELAY <= value <= now + MAX_RESET_DELAY


def _wall_time(m, now, date=None, *, exact=False):
    hour, minute = int(m['h']), int(m['m'] or 0)
    meridiem = (m['ampm'] or m['ampm_only'] or '').lower()
    if hour > 23 or minute > 59 or (meridiem and not 1 <= hour <= 12):
        raise ValueError('invalid clock time')
    if meridiem:
        hour = hour % 12 + (12 if meridiem == 'pm' else 0)
    zone = m['zone']
    tz = ZoneInfo(zone.strip()) if zone else None
    local = dt.datetime.fromtimestamp(now, tz)
    if date:
        month, day, year = date
        years = [year] if year else [local.year - 1, local.year, local.year + 1]
        dates = []
        for y in years:
            try:
                dates.append(dt.datetime(y, month, day, hour, minute, tzinfo=tz))
            except ValueError:
                continue
    else:
        today = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        dates = [today - dt.timedelta(days=1), today, today + dt.timedelta(days=1)]
    # The preceding day/year may contain a recently elapsed rounded reset.
    # Dates outside the small grace and future windows are ignored.
    for cand in dates:
        a, b = cand.replace(fold=0).timestamp(), cand.replace(fold=1).timestamp()
        if a != b:
            # DST overlap/gap: do not guess an offset.
            if max(a, b) >= now - ROUNDED_RESET_GRACE and min(a, b) <= now + MAX_RESET_DELAY:
                raise ValueError('ambiguous wall time')
            continue
        if now - ROUNDED_RESET_GRACE <= a <= now:
            if exact:
                raise ValueError('elapsed reset')
            return now + ROUNDED_RESET_RETRY
        if valid_reset(a, now):
            return a
    raise ValueError('no plausible future reset')


def parse_reset(text, now, *, scheduling=False, exact=False):
    """Only explicit reset fields or phrases; uncertain evidence uses backoff."""
    if not text:
        return None
    candidates = []
    for m in re.finditer(_KEY + r'"?(\d{10})(?:\.\d+)?"?(?![\d.])', text, re.I):
        candidates.append(float(m.group(1)))
    for pattern in (_KEY + r'"?(' + _ISO + r')"?', _PREFIX + r'\s+(?:at\s+|until\s+)?(' + _ISO + r')'):
        for m in re.finditer(pattern, text, re.I):
            try:
                candidates.append(dt.datetime.fromisoformat(m.group(1).replace('Z', '+00:00')).timestamp())
            except (ValueError, OverflowError, OSError):
                return None
    for m in re.finditer(_PREFIX + r'\s+in\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b(?:\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?|m)\b)?', text, re.I):
        unit = m.group(2).lower()
        mult = 3600 if unit.startswith('h') else 60 if unit.startswith('m') else 1
        if m.group(3) and mult != 3600:
            return None
        candidates.append(now + float(m.group(1)) * mult + int(m.group(3) or 0) * 60)
    prefix = _PREFIX + r'[ \t]+(?:at[ \t]+)?'
    date_patterns = [r'(?P<month>' + _MONTH + r')[ \t]+(?P<day>\d{1,2})',
                     r'(?P<day>\d{1,2})[ \t]+(?P<month>' + _MONTH + r')']
    try:
        for p in date_patterns:
            pattern = prefix + p + r'(?:,?[ \t]+(?P<year>\d{4}))?,?[ \t]+(?:at[ \t]+)?' + _TIME + _TAIL
            for m in re.finditer(pattern, text, re.I):
                candidates.append(_wall_time(m, now, (_MONTHS[m['month'].lower()], int(m['day']), int(m['year']) if m['year'] else None), exact=exact))
        for m in re.finditer(prefix + _TIME + _TAIL, text, re.I):
            reset = _wall_time(m, now, exact=exact)
            # A bare clock cannot justify a nearly day-long wait for a 5h window.
            if scheduling and reset > now + 5 * 3600:
                return None
            candidates.append(reset)
    except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
        return None
    if not candidates or not all(valid_reset(v, now) for v in candidates):
        return None
    if max(candidates) - min(candidates) > 60:
        return None
    return max(candidates)

"""Conservative quota reset parsing; unrelated timestamps are not reset evidence."""
import datetime as dt
import math
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_RESET_DELAY = 8 * 86400  # daily/weekly subscription limits; longer waits use backoff
_ISO = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})'
_PREFIX = r'(?<![\w-])(?:try again|retry|available again|resets?)'
_KEY = r'(?<![\w-])(?:"(?:reset|resets_at|resetsAt|reset_at)"|(?:reset|resets_at|resetsAt|reset_at))\s*[:=]\s*'


def finite_time(value):
    return type(value) in (int, float) and math.isfinite(value)


def valid_reset(value, now):
    return finite_time(value) and now < value <= now + MAX_RESET_DELAY


def parse_reset(text, now):
    """Only explicit reset fields or reset phrases, never an arbitrary ISO date.

    Conflicting, expired, implausible and unknown-zone times use bounded backoff.
    Explicit IANA zones require system zoneinfo or the optional tzdata package.
    """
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
    pattern = (_PREFIX + r'\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?'
               r'(?![\w:\d-])(?:\s*\(([^)]+)\))?(?!\s*\()')
    for m in re.finditer(pattern, text, re.I):
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        ampm, zone = (m.group(3) or '').lower(), m.group(4)
        if hour > 23 or minute > 59 or (ampm and not 1 <= hour <= 12):
            return None
        if ampm:
            hour = hour % 12 + (12 if ampm == 'pm' else 0)
        try:
            tz = ZoneInfo(zone.strip()) if zone else None
        except (ValueError, ZoneInfoNotFoundError):
            return None
        local = dt.datetime.fromtimestamp(now, tz)
        cand = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand.timestamp() <= now:
            cand += dt.timedelta(days=1)
        if tz and cand.replace(fold=0).utcoffset() != cand.replace(fold=1).utcoffset():
            return None
        candidates.append(cand.timestamp())
    if not candidates or not all(valid_reset(v, now) for v in candidates):
        return None
    if max(candidates) - min(candidates) > 60:
        return None
    return max(candidates)

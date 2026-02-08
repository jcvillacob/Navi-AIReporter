import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Optional

_DEFAULT_LOCAL_TZ = timezone(timedelta(hours=-5))

_ISO_CANDIDATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+\-]\d{2}:\d{2})?\b",
    re.IGNORECASE,
)

_YMD_RE = re.compile(
    r"\b(?P<y>\d{4})[-/](?P<m>\d{1,2})[-/](?P<d>\d{1,2})"
    r"(?:[T\s,]+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?\s*m\.?)?))?"
    r"(?:\s*(?P<tz>Z|[+\-]\d{2}:?\d{2}))?\b",
    re.IGNORECASE,
)

_DMY_RE = re.compile(
    r"\b(?P<d>\d{1,2})[-/](?P<m>\d{1,2})[-/](?P<y>\d{2,4})"
    r"(?:[T\s,]+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?\s*m\.?)?))?"
    r"(?:\s*(?P<tz>Z|[+\-]\d{2}:?\d{2}))?\b",
    re.IGNORECASE,
)

_TIME_RE = re.compile(
    r"\b(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ampm>[ap]\.?\s*m\.?)?\b",
    re.IGNORECASE,
)

_NATURAL_TIME_RE = re.compile(
    r"\b(?:a\s+las\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*"
    r"(?:(?P<ampm>[ap]\.?\s*m\.?)|(?P<periodo>de\s+la\s+manana|de\s+la\s+tarde|de\s+la\s+noche))?\b",
    re.IGNORECASE,
)

_TIME_ONLY_RE = re.compile(
    r"^\s*(?:a\s+las\s+)?\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?\s*m\.?)?\s*$",
    re.IGNORECASE,
)


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _to_utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_tz(tz_value: Optional[str]) -> timezone:
    if not tz_value:
        return _DEFAULT_LOCAL_TZ
    if tz_value.upper() == "Z":
        return timezone.utc

    cleaned = tz_value.replace(":", "")
    sign = 1 if cleaned.startswith("+") else -1
    hours = int(cleaned[1:3])
    minutes = int(cleaned[3:5])
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _parse_time_fragment(fragment: Optional[str]) -> tuple[int, int, int]:
    if not fragment:
        return (0, 0, 0)

    match = _TIME_RE.search(fragment.strip())
    if not match:
        raise ValueError("Invalid time fragment")

    hour = int(match.group("h"))
    minute = int(match.group("m"))
    second = int(match.group("s") or 0)
    ampm = (match.group("ampm") or "").replace(" ", "").replace(".", "").lower()

    if ampm:
        if hour < 1 or hour > 12:
            raise ValueError("Invalid 12-hour time")
        if ampm == "pm" and hour != 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
    elif hour > 23:
        raise ValueError("Invalid 24-hour time")

    if minute > 59 or second > 59:
        raise ValueError("Invalid minute/second")

    return (hour, minute, second)


def _parse_natural_time(raw: str) -> Optional[tuple[int, int, int]]:
    match = _NATURAL_TIME_RE.search(_strip_accents(raw).lower())
    if not match:
        return None
    hour = int(match.group("h"))
    minute = int(match.group("m") or 0)
    second = 0
    ampm = (match.group("ampm") or "").replace(" ", "").replace(".", "").lower()
    period = (match.group("periodo") or "").strip()

    if ampm:
        return _parse_time_fragment(f"{hour}:{minute:02d} {ampm}")

    if hour > 23 or minute > 59:
        return None

    if period == "de la tarde" and 1 <= hour <= 11:
        hour += 12
    elif period == "de la noche":
        if 1 <= hour <= 11:
            hour += 12
        elif hour == 12:
            hour = 0
    elif period == "de la manana" and hour == 12:
        hour = 0

    return (hour, minute, second)


def _parse_explicit_date(raw: str) -> Optional[datetime]:
    for pattern in (_YMD_RE, _DMY_RE):
        match = pattern.search(raw)
        if not match:
            continue
        year = int(match.group("y"))
        if year < 100:
            year += 2000
        month = int(match.group("m"))
        day = int(match.group("d"))
        hour, minute, second = _parse_time_fragment(match.group("time"))
        tzinfo = _parse_tz(match.group("tz"))
        return datetime(year, month, day, hour, minute, second, tzinfo=tzinfo)
    return None


def normalize_reported_at(value: Optional[str], now: Optional[datetime] = None) -> Optional[str]:
    if value is None:
        return None

    raw = value.strip()
    if not raw:
        return None

    current = now or datetime.now(_DEFAULT_LOCAL_TZ)

    iso_match = _ISO_CANDIDATE_RE.search(raw)
    if iso_match:
        parsed = datetime.fromisoformat(iso_match.group(0).replace("Z", "+00:00"))
        return _to_utc_iso(parsed)

    explicit_date = _parse_explicit_date(raw)
    if explicit_date:
        return _to_utc_iso(explicit_date)

    normalized_text = _strip_accents(raw).lower()
    if "ahora" in normalized_text:
        return _to_utc_iso(current)

    base_date = None
    if "ayer" in normalized_text:
        base_date = (current - timedelta(days=1)).date()
    elif "manana" in normalized_text:
        base_date = (current + timedelta(days=1)).date()
    elif "hoy" in normalized_text:
        base_date = current.date()

    time_match = _TIME_RE.search(raw)
    if time_match and (base_date is not None or _TIME_ONLY_RE.match(raw)):
        hour, minute, second = _parse_time_fragment(time_match.group(0))
        if base_date is None:
            base_date = current.date()
        parsed = datetime(
            year=base_date.year,
            month=base_date.month,
            day=base_date.day,
            hour=hour,
            minute=minute,
            second=second,
            tzinfo=_DEFAULT_LOCAL_TZ,
        )
        return _to_utc_iso(parsed)

    if base_date is not None:
        natural_time = _parse_natural_time(raw)
        if natural_time is not None:
            hour, minute, second = natural_time
            parsed = datetime(
                year=base_date.year,
                month=base_date.month,
                day=base_date.day,
                hour=hour,
                minute=minute,
                second=second,
                tzinfo=_DEFAULT_LOCAL_TZ,
            )
            return _to_utc_iso(parsed)
        parsed = datetime(
            year=base_date.year,
            month=base_date.month,
            day=base_date.day,
            hour=current.hour,
            minute=current.minute,
            second=current.second,
            tzinfo=_DEFAULT_LOCAL_TZ,
        )
        return _to_utc_iso(parsed)

    return None

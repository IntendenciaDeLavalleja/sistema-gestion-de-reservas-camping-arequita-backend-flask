from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo


CAMPING_TIME_ZONE = ZoneInfo('America/Montevideo')


def utc_now() -> datetime:
    """Las columnas DATETIME de MariaDB almacenan UTC sin información de zona."""
    return datetime.now(UTC).replace(tzinfo=None)


def parse_calendar_date(value: str) -> date:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('Usá el formato AAAA-MM-DD.')
    return parsed


def camping_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC).astimezone(CAMPING_TIME_ZONE)

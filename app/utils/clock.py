from datetime import UTC, datetime


def utc_now() -> datetime:
    """Las columnas DATETIME de MariaDB almacenan UTC sin información de zona."""
    return datetime.now(UTC).replace(tzinfo=None)

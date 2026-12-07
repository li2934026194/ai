from datetime import datetime, timezone


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)

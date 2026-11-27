"""Times are stored as epoch seconds and shown as ISO 8601 text in UTC."""

from datetime import datetime, timezone


def parse_time(text: str) -> int:
    """ISO 8601 to epoch seconds. A time without an offset is taken as UTC."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def to_iso(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

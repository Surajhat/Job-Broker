"""Logging: one JSON object per line, so a log system can search the fields."""

import json
import logging
import sys

log = logging.getLogger("broker")


def log_event(name: str, level: int = logging.INFO, **details) -> None:
    """Log one state change, e.g. log_event("job_started", job_id=3, team="nlp")."""
    log.log(level, name, extra={"details": details})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "event": record.getMessage(),
            **getattr(record, "details", {}),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)

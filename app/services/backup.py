"""Back up both databases while the service runs.

    python -m app.services.backup backups/2026-11-27
"""

import argparse
import sqlite3
from pathlib import Path

from app.config import Settings, load_dotenv


def backup(settings: Settings, target_dir: str) -> list[Path]:
    """Copy both databases with SQLite's backup API, which is safe while writing.

    The two copies are taken one after the other. If they disagree after a
    restore, the broker's first tick reconciles it with the provider.
    """
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for source_path in (settings.db_path, settings.provider_db_path):
        if not Path(source_path).exists():
            raise SystemExit(f"no database at {source_path}")
        destination = target / Path(source_path).name
        source, copy = sqlite3.connect(source_path), sqlite3.connect(destination)
        with copy:
            source.backup(copy)
        source.close()
        copy.close()
        written.append(destination)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the broker's databases")
    parser.add_argument("target_dir")
    args = parser.parse_args()
    load_dotenv()
    for path in backup(Settings.from_env(), args.target_dir):
        print("wrote", path)


if __name__ == "__main__":
    main()

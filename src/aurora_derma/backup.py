"""Consistent local SQLite snapshot. The target file must not already exist."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from . import config


def snapshot(source, target):
    src, dest = Path(source), Path(target)
    if not src.is_file():
        raise FileNotFoundError(src)
    dest.touch(mode=0o600, exist_ok=False)
    try:
        with closing(sqlite3.connect(str(src))) as old, closing(sqlite3.connect(str(dest))) as new:
            old.backup(new)
            if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Snapshot integrity check failed")
    except Exception:
        dest.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target")
    snapshot(config.DB_PATH, parser.parse_args().target)
    print("Snapshot checked. Keep this private.")

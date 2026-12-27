"""Read the bookings in a human-friendly way (the .db file itself is not meant to be opened in a text editor).

uv run python -m aurora_derma.export                      upcoming bookings, as a table
uv run python -m aurora_derma.export --date 2026-11-04    one day
uv run python -m aurora_derma.export --date 2026-11-01 --to 2026-11-30
uv run python -m aurora_derma.export --all                everything ever booked
uv run python -m aurora_derma.export --active             hide cancelled bookings
uv run python -m aurora_derma.export --csv bookings.csv   save a spreadsheet file (opens in Excel)
"""

import argparse
import csv
import io
import os
import sys
from contextlib import closing
from datetime import date

from . import config
from .clinic import DOCTORS, now_ist, parse_date
from .db import get_conn

COLUMNS = [
    "id",
    "date",
    "weekday",
    "start_time",
    "end_time",
    "doctor",
    "patient_name",
    "phone",
    "visit_type",
    "reason_brief",
    "status",
    "created_at",
]


def fetch_appointments(start=None, end=None, include_cancelled=True, db_path=None):
    """Appointments as readable dicts, oldest first. start/end are dates (inclusive); None means no limit."""
    query, params = "SELECT * FROM appointments WHERE 1=1", []
    if start is not None:
        query += " AND date >= ?"
        params.append(start.isoformat())
    if end is not None:
        query += " AND date <= ?"
        params.append(end.isoformat())
    if not include_cancelled:
        query += " AND status = 'booked'"
    query += " ORDER BY date, start_time, id"

    with closing(get_conn(db_path)) as conn:
        rows = conn.execute(query, params).fetchall()

    result = []
    for r in rows:
        doctor = DOCTORS.get(r["doctor_id"], {}).get("name", r["doctor_id"])
        result.append(
            {
                "id": r["id"],
                "date": r["date"],
                "weekday": date.fromisoformat(r["date"]).strftime("%a"),
                "start_time": r["start_time"],
                "end_time": r["end_time"],
                "doctor": doctor,
                "patient_name": r["patient_name"],
                "phone": r["phone"],
                "visit_type": r["visit_type"],
                "reason_brief": r["reason_brief"],
                "status": r["status"],
                "created_at": r["created_at"],
            }
        )
    return result


def to_table(rows):
    if not rows:
        return "No bookings found."
    shown = [
        "id",
        "date",
        "weekday",
        "start_time",
        "doctor",
        "patient_name",
        "phone",
        "visit_type",
        "reason_brief",
        "status",
    ]
    widths = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in shown}
    line = "  ".join(c.upper().ljust(widths[c]) for c in shown)
    out = [line, "  ".join("-" * widths[c] for c in shown)]
    for r in rows:
        out.append("  ".join(str(r[c]).ljust(widths[c]) for c in shown))
    booked = sum(1 for r in rows if r["status"] == "booked")
    out.append(f"\n{len(rows)} bookings ({booked} booked, {len(rows) - booked} cancelled)")
    return "\n".join(out)


def to_csv(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
                for k, v in row.items()
            }
        )
    return buffer.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="aurora_derma.export", description="Show or export clinic bookings."
    )
    parser.add_argument("--date", help="Show this day (YYYY-MM-DD). Without --to, only this day.")
    parser.add_argument("--to", help="Last day of a range (YYYY-MM-DD), used with --date.")
    parser.add_argument("--all", action="store_true", help="Every booking, past and future.")
    parser.add_argument("--active", action="store_true", help="Hide cancelled bookings.")
    parser.add_argument("--csv", metavar="FILE", help="Save to a CSV file instead of printing a table.")
    parser.add_argument("--db", help="Path to the database file (default: data/aurora.db).")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Hindi names on Windows consoles

    db_path = args.db or config.DB_PATH
    if not os.path.exists(db_path):
        print(f"No database found at {db_path}. Start the server and make a booking first.")
        return 1

    try:
        if args.all:
            start = end = None
        elif args.date:
            start = parse_date(args.date)
            end = parse_date(args.to) if args.to else start
        else:
            start, end = now_ist().date(), None  # today and later
    except ValueError as e:
        print(e)
        return 2

    rows = fetch_appointments(start, end, include_cancelled=not args.active, db_path=db_path)
    if args.csv:
        with open(
            args.csv, "w", encoding="utf-8-sig", newline=""
        ) as f:  # utf-8-sig so Excel reads it correctly
            f.write(to_csv(rows))
        print(f"Saved {len(rows)} bookings to {os.path.abspath(args.csv)}")
    else:
        print(to_table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())

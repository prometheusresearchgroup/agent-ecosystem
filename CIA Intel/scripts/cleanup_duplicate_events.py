#!/usr/bin/env python3
"""One-time cleanup: remove duplicate 'X Signal:' events from cia_intel.db.

For each group of events with identical summary text starting with 'X Signal:',
keeps the oldest event (MIN(id)) and dismisses the rest.

Run from the CIA Intel root:
    cd "/root/rhetroiluso/Wiggle Worm Media/DengJen/CIA Intel"
    python3 scripts/cleanup_duplicate_events.py
"""
import sys
import os

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.session import get_db
from sqlalchemy import text


def main():
    engine = get_db()

    with engine.connect() as conn:
        # 1. Count total X Signal events
        total_x = conn.execute(
            text("SELECT COUNT(*) FROM events WHERE summary LIKE 'X Signal:%'")
        ).scalar()
        print(f"Total 'X Signal:' events: {total_x}")

        # 2. Find duplicate groups
        groups = conn.execute(text("""
            SELECT summary, COUNT(*) as cnt
            FROM events
            WHERE summary LIKE 'X Signal:%'
            GROUP BY summary
            HAVING COUNT(*) > 1
            ORDER BY cnt DESC
        """)).fetchall()
        print(f"Duplicate groups found: {len(groups)}")
        for g in groups:
            print(f"  {g[1]:3d}x  {g[0][:100]}")

        # 3. Count duplicates to remove (all except MIN(id) per group)
        dup_count = conn.execute(text("""
            SELECT COUNT(*) FROM events
            WHERE summary LIKE 'X Signal:%'
            AND id NOT IN (
                SELECT MIN(id) FROM events
                WHERE summary LIKE 'X Signal:%'
                GROUP BY summary
            )
        """)).scalar()
        print(f"\nDuplicates to dismiss: {dup_count}")

        if dup_count == 0:
            print("Nothing to clean up.")
            return

    # 4. Dismiss duplicates (keep oldest per group)
    with engine.begin() as conn:
        result = conn.execute(text("""
            UPDATE events
            SET dismissed = 1,
                dismiss_reason = 'duplicate_x_signal_cleanup'
            WHERE summary LIKE 'X Signal:%'
            AND dismissed = 0
            AND id NOT IN (
                SELECT MIN(id) FROM events
                WHERE summary LIKE 'X Signal:%'
                GROUP BY summary
            )
        """))
        dismissed = result.rowcount
        print(f"\nDismissed {dismissed} duplicate events.")

    # 5. Verify
    with engine.connect() as conn:
        remaining = conn.execute(text("""
            SELECT COUNT(*) FROM events
            WHERE summary LIKE 'X Signal:%'
            AND dismissed = 0
        """)).scalar()
        total_dismissed = conn.execute(text("""
            SELECT COUNT(*) FROM events
            WHERE dismiss_reason = 'duplicate_x_signal_cleanup'
        """)).scalar()
        print(f"Remaining active 'X Signal:' events: {remaining}")
        print(f"Total dismissed by this cleanup: {total_dismissed}")


if __name__ == "__main__":
    main()

"""Billing operator commands. Report only suppressed, complete UTC windows."""

import argparse
from datetime import date, datetime, timedelta, timezone

from config.play_billing import restore_hint_enabled
from database.play_restore_counts import fortnight, increment

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--assisted', action='store_true')
    mode.add_argument('--first-full-day', type=date.fromisoformat)
    args = parser.parse_args()
    if args.assisted:
        if not restore_hint_enabled():
            parser.error('Collection is disabled')
        increment('support_assisted_resolution')
    else:
        day = args.first_full_day
        if day + timedelta(days=14) > datetime.now(timezone.utc).date():
            parser.error('Post-release window incomplete')
        for start in (day - timedelta(days=14), day):
            print(start.isoformat(), fortnight(start))

"""Only the documented directed, same-ET-date difference is admissible."""
from datetime import timedelta

from app.services.wager_games import eastern_day


def compatible(tip, odds):
    return (tip is not None and odds is not None and eastern_day(tip) == eastern_day(odds)
            and odds - tip in (timedelta(0), timedelta(minutes=10)))

"""Timing of the weekly vote.

The single source of truth for both the bot and its schedules.
"""

from datetime import date, timedelta

# Until the schedules are built from this module, also update them by hand.
VOTE_DURATION = timedelta(days=2)

# The group's breaks, from the first to the last day (both included);
# start_vote leaves these days out of the candidates.
BREAK_PERIODS: list[tuple[date, date]] = [(date(2026, 12, 21), date(2027, 1, 5))]

"""Read the private usage ledger without exposing billing details in public logs."""
import math
import os
from datetime import datetime, timedelta, timezone

PATH = 'data/actions_budget.json'
OWNER = 'private-tiered-v1'


def enabled():
    return os.getenv('GUARDIAN_BASIC_OWNER') == OWNER


def tier(record, now):
    # Missing telemetry stops background work but keeps required checks.
    try:
        bill = record['billing']
        checked = datetime.fromisoformat(bill['checkedAt'].replace('Z', '+00:00'))
        used = bill['usedLinuxEquivalentMinutes']
        if (bill['status'] != 'verified' or bill['month'] != now.strftime('%Y-%m')
                or not timedelta() <= now - checked <= timedelta(hours=30)
                or not math.isfinite(used) or used < 0):
            return 1900
        if used >= min(2000, bill['includedMinutes']) or bill['remainingLinuxEquivalentMinutes'] <= 0:
            return 2000
        projected = record['projectedMonthEnd']
        if not math.isfinite(projected) or projected < used:
            return 1900
        if used >= 1900:
            return 1900
        if max(used, projected) >= 1700:
            return 1700
        return 1500 if max(used, projected) >= 1500 else 0
    except (KeyError, TypeError, ValueError, AttributeError):
        return 1900


def current(read, now=None):
    try:
        return tier(read(), now or datetime.now(timezone.utc))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return 1900


def allow(reason, level):
    if reason in ('required_window', 'initial_safety'):
        return True
    if reason in ('morning_health', 'pending_private_work'):
        return level < 1900
    return level < 1500

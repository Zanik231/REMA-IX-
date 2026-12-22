"""Условия повторного перехода в Chromium для Авито и Циана."""
from email.utils import parsedate_to_datetime
from math import ceil
import time


TEMPORARY_HTTP = (500, 502, 503, 504)


def transient_navigation_error(error):
    from playwright.sync_api import TimeoutError

    return isinstance(error, TimeoutError) or any(code in str(error) for code in (
        "net::ERR_TIMED_OUT", "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED",
        "net::ERR_NETWORK_CHANGED", "net::ERR_CONNECTION_TIMED_OUT",
    ))


def retry_after_seconds(headers):
    raw = headers.get("retry-after", headers.get("Retry-After", ""))
    if not isinstance(raw, str):
        return 0
    raw = raw.strip()
    if raw.isascii() and raw.isdecimal() and len(raw) <= 9:
        return int(raw)
    if raw and len(raw) < 100:
        try:
            stamp = parsedate_to_datetime(raw)
            if stamp.tzinfo is not None:
                return max(0, ceil(stamp.timestamp() - time.time()))
        except (ValueError, TypeError, OSError, OverflowError):
            pass
    return 0

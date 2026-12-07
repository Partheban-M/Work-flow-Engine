"""Deterministic time abstraction for the INIHOME Workflow Engine core.

Core modules never call ``datetime.now()`` directly. They receive a :class:`Clock`, so that
SLA breaches, due dates, and elapsed / remaining day calculations are reproducible in tests
(:class:`FixedClock`) and correct in production (:class:`SystemClock`).

All datetimes produced by a clock are timezone-aware and normalised to UTC. Conversion to
local time (e.g. IST for Tamil Nadu users) is a presentation concern of the API / UI layer.

Stdlib-only; no imports from other ``core`` modules.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

__all__ = ["Clock", "SystemClock", "FixedClock", "ensure_utc"]


def ensure_utc(dt: datetime) -> datetime:
    """Return ``dt`` converted to UTC.

    Raises:
        TypeError: if ``dt`` is not a ``datetime``.
        ValueError: if ``dt`` is naive (has no timezone); naive datetimes are ambiguous and
            are rejected rather than silently assumed to be UTC.
    """
    if not isinstance(dt, datetime):
        raise TypeError(f"Expected datetime, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"Naive datetime not allowed (timezone required): {dt.isoformat()}")
    return dt.astimezone(UTC)


@runtime_checkable
class Clock(Protocol):
    """Source of the current time. Implementations must return timezone-aware UTC datetimes."""

    def now(self) -> datetime:
        """Return the current instant as a timezone-aware UTC ``datetime``."""
        ...


class SystemClock:
    """Production clock backed by the system wall clock."""

    __slots__ = ()

    def now(self) -> datetime:
        return datetime.now(UTC)

    def __repr__(self) -> str:
        return "SystemClock()"


class FixedClock:
    """Controllable clock for deterministic tests.

    Time only moves when :meth:`advance` or :meth:`set` is called.

    Example:
        >>> clock = FixedClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
        >>> clock.advance(days=3).now()
        datetime.datetime(2026, 1, 4, 0, 0, tzinfo=datetime.timezone.utc)
    """

    __slots__ = ("_now",)

    def __init__(self, start: datetime) -> None:
        self._now: datetime = ensure_utc(start)

    def now(self) -> datetime:
        return self._now

    def set(self, dt: datetime) -> FixedClock:
        """Jump to an absolute instant (may move backwards). Returns ``self`` for chaining."""
        self._now = ensure_utc(dt)
        return self

    def advance(
        self,
        days: float = 0,
        hours: float = 0,
        minutes: float = 0,
        seconds: float = 0,
    ) -> FixedClock:
        """Move time forward by the given amount. Returns ``self`` for chaining.

        Raises:
            ValueError: if the total delta is negative (use :meth:`set` to go back in time).
        """
        delta = timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
        if delta < timedelta(0):
            raise ValueError(f"advance() requires a non-negative delta, got {delta}")
        self._now = self._now + delta
        return self

    def __repr__(self) -> str:
        return f"FixedClock({self._now.isoformat()})"

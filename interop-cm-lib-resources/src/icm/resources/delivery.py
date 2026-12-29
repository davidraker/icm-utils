"""Running an :class:`~icm.resources.assembler.Assembler` for a consumer: arrivals in, emits out, the clock and the
seeding in between.

The assembler is pure: it says what to emit and when it next needs the clock, nothing more. An
:class:`AssembledDelivery` is what a consumer puts around it. Arrivals go to :meth:`AssembledDelivery.offer`; every
emit, from an arrival or from the clock (a ``complete`` policy's ``max_wait`` running out, an ``interval`` elapsing),
goes to the consumer's ``deliver``; fields the assembler still lacks are asked of a
:class:`~icm.resources.resource.DriverSeeder` when one is given.

The clock is a single one-shot timer at the assembler's next deadline, cancelled and set again after every arrival and
every emit, so a deadline that moves (a new window's ``max_wait``, the next ``interval``) is always the one armed. The
timer comes from ``later``: a callable ``later(seconds, function)`` returning a handle with ``kill()`` or ``cancel()``.
The default is ``gevent.spawn_later``, which the agents run on whichever platform hosts them, and a daemon
``threading.Timer`` where gevent is absent.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable

_log = logging.getLogger(__name__)


def _default_later() -> Callable[[float, Callable], Any]:
    try:
        import gevent
        return gevent.spawn_later
    except ImportError:                                             # pragma: no cover - the agents always have gevent
        import threading

        def later(seconds: float, function: Callable):
            timer = threading.Timer(seconds, function)
            timer.daemon = True
            timer.start()
            return timer
        return later


def _cancel(handle) -> None:
    kill = getattr(handle, 'kill', None)
    if callable(kill):
        kill(block=False)
        return
    cancel = getattr(handle, 'cancel', None)
    if callable(cancel):
        cancel()


class AssembledDelivery:
    """An :class:`~icm.resources.assembler.Assembler` driven for one consumer.

    ``deliver(emit, **context)`` receives every emit. For an emit caused by an arrival, ``context`` is what that
    :meth:`offer` was given; for one caused by the clock, it is the context of the latest arrival (empty before the
    first). ``seeder`` (a :class:`~icm.resources.resource.DriverSeeder`) is asked for the assembler's missing fields
    after every arrival and every emit; it rate-limits the asks itself. ``lock``, when given, is held while the clock
    runs the assembler and delivers, the same lock the caller holds around :meth:`offer`, so emits from arrivals and
    from the clock never interleave. ``label`` names the consumer in log messages.
    """
    #: Seconds to wait before looking again when the clock fired at a deadline and nothing was due, so a deadline that
    #: stays in the past without producing an emit cannot spin.
    IDLE_RETRY = 0.05

    def __init__(self, assembler, deliver: Callable[..., Any], *, seeder=None, lock=None,
                 later: Callable[[float, Callable], Any] | None = None, label: str = ''):
        self.assembler = assembler
        self.deliver = deliver
        self.seeder = seeder
        self.lock = lock
        self.later = later or _default_later()
        self.label = label
        self.stopped = False
        self._handle = None
        self._context: dict = {}

    # ---- arrivals ---------------------------------------------------------------------------------------------------
    def offer(self, values: dict, *, when: float | None = None, **context) -> Any:
        """Give the assembler an arrival. Returns what ``deliver`` returned when the arrival made an emit, else None.
        The caller holds ``lock`` (when there is one) around this call."""
        if self.stopped:
            return None
        self._context = context
        emit = self.assembler.offer(values, when)
        result = self.deliver(emit, **context) if emit is not None else None
        self._seed()
        self._arm()
        return result

    def widen(self, required: Iterable[str] = (), context: Iterable[str] = ()) -> None:
        """Add fields to what the policy waits for (``required``) and to those taken from earlier arrivals or seeds
        but not waited for (``context``): a consumer that learns which fields it reads only after it has chosen a
        chain."""
        required, context = frozenset(required), frozenset(context)
        if required - self.assembler.required:
            self.assembler.required = self.assembler.required | required
        if context - self.assembler.context:
            self.assembler.context = self.assembler.context | context

    def missing(self) -> frozenset[str]:
        return frozenset(self.assembler.missing())

    def seed(self) -> None:
        """Ask the seeder for the fields still missing now (a new subscription, a reload)."""
        self._seed()

    # ---- the clock --------------------------------------------------------------------------------------------------
    def start(self) -> None:
        """Arm the clock without waiting for an arrival (an ``interval`` policy emits from the start)."""
        self._arm()

    def stop(self) -> None:
        """Cancel the clock; later arrivals and timers are ignored."""
        self.stopped = True
        self._cancel()

    @property
    def armed(self) -> bool:
        """Whether a timer is set."""
        return self._handle is not None

    def _cancel(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            _cancel(handle)

    def _arm(self, at_least: float = 0.0) -> None:
        self._cancel()
        if self.stopped:
            return
        due = self.assembler.next_due()
        if due is None:
            return
        delay = max(due - self.assembler.clock(), at_least, 0.0)
        self._handle = self.later(delay, self._fire)

    def _fire(self) -> None:
        self._handle = None
        if self.stopped:
            return
        if self.lock is not None:
            with self.lock:
                self._run_due()
        else:
            self._run_due()

    def _run_due(self) -> None:
        if self.stopped:
            return
        emit = self.assembler.due()
        if emit is not None:
            try:
                self.deliver(emit, **self._context)
            except Exception as e:                                  # a consumer's failure must not stop the clock
                _log.warning(f'{self.label or "assembled delivery"}: delivery on the clock failed: {e!r}')
        self._seed()
        self._arm(0.0 if emit is not None else self.IDLE_RETRY)

    # ---- seeding ----------------------------------------------------------------------------------------------------
    def _seed(self) -> None:
        if self.seeder is None:
            return
        missing = self.assembler.missing()
        if missing:
            self.seeder.request(missing)

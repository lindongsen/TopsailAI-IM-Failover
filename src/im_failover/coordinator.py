"""Secondary decision logic: who owns the bot, and when to hand it over.

Author: DawsonLin
Purpose: Decide the secondary's state from heartbeat arrival times alone, with
the bridge controlled through an injected interface so the decision is testable
without systemd.

The state machine also owns the connect marker the bridge reads at startup: the
marker is present while this host is not serving and absent while it is. The
marker is opened only immediately before the listener starts, because the
listener reads it once at startup and a marker removed afterwards would leave a
listener that never connects.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Protocol

from .protocol import (
    STATE_ACTIVE,
    STATE_STANDBY,
    STATE_STOPPING,
    CoordinatorResponse,
    may_run,
)

LOGGER = logging.getLogger(__name__)

# A failed start is retried, but not on every tick. A missing or broken bridge
# unit would otherwise be retried once per second, which floods the journal and
# the service manager without ever succeeding.
DEFAULT_START_RETRY_INTERVAL_S = 30.0


def _default_provider() -> object:
    """Return the default IM provider.

    Imported lazily because the provider package imports this module's
    collaborators; a module-level import would make the state machine depend on
    the whole runtime.

    Returns:
        object: The default provider instance.
    """
    from .providers import get_provider

    return get_provider()

class ListenerController(Protocol):
    """The only listener operations the state machine may perform.

    The connect marker is part of this seam rather than a separate collaborator,
    because the marker and the service must change together: the listener reads
    the marker once at startup, so a marker changed at any other moment has no
    effect on the running listener.
    """

    def start(self) -> bool:
        """Open the connect marker and start the listener.

        Returns:
            bool: True when the service was observed active.
        """
        ...

    def stop(self) -> bool:
        """Close the connect marker and stop the listener.

        Returns:
            bool: True when the service was observed inactive.
        """
        ...

    def is_active(self) -> bool:
        """Report whether the listener may still be polling the bot.

        Returns:
            bool: True when the service is running.
        """
        ...

    def ensure_blocked(self) -> bool:
        """Close the connect marker without touching the service.

        Returns:
            bool: True when the marker is present.
        """
        ...


class Coordinator:
    """Own the secondary's state and the listener it controls.

    The failure window is measured from the last accepted heartbeat, or from
    process start when no heartbeat has arrived yet. Measuring from process start
    matters: a freshly booted secondary must not take over before the primary has
    had a chance to prove it is alive.

    The connect marker is part of the same invariant: while this host is not
    serving the marker is present, so a listener started by systemd or an operator
    cannot log in and poll the bot account the other host owns.
    """

    def __init__(
        self,
        bridge: ListenerController,
        failure_window_s: float,
        takeover_delay_s: float,
        clock: Callable[[], int],
        retry_interval_s: float = DEFAULT_START_RETRY_INTERVAL_S,
        provider: object | None = None,
    ) -> None:
        """Create a coordinator in `standby`.

        Args:
            bridge: Listener controller used to start and stop the service and
                to open and close the connect marker.
            failure_window_s: Seconds without a heartbeat before the primary is
                considered absent.
            takeover_delay_s: Extra seconds to wait after the failure window, so
                a brief outage does not trigger a takeover.
            clock: Callable returning the current time in milliseconds.
            retry_interval_s: Seconds between start attempts after a failed one.
                Without it a missing or broken bridge unit would be retried on
                every tick, which floods the journal and the service manager.
            provider: IM provider that owns the failover and failback rules.
                Defaults to the configured default provider, so a caller that
                does not pass one keeps the behaviour it had before the seam.
        """
        self._bridge = bridge
        self._provider = provider if provider is not None else _default_provider()
        self._failure_window_ms = int(failure_window_s * 1000)
        self._takeover_delay_ms = int(takeover_delay_s * 1000)
        self._retry_interval_ms = int(retry_interval_s * 1000)
        self._clock = clock
        self._last_heartbeat_ms = clock()
        self._next_start_attempt_ms = 0
        # Time of the last logged stop failure, or None before the first one. A
        # unit that cannot stop would otherwise write one error per tick forever.
        self._last_stop_error_log_ms: int | None = None
        self._state = STATE_STANDBY
        # The HTTP handler thread records heartbeats while the main loop ticks,
        # so every state transition and every bridge call must hold this lock.
        # Without it two threads can both observe `active` and both release the
        # bot, which stops the service twice and logs the handover twice.
        self._lock = threading.RLock()
        # A fresh coordinator holds nothing, so the gate starts closed. Closing it
        # here rather than only on a transition covers a host that never took
        # over: an operator or a boot-time start would otherwise connect to
        # WeChat on a host that owns nothing.
        self._bridge.ensure_blocked()

    @property
    def state(self) -> str:
        """Return the current state.

        Returns:
            str: One of `active`, `stopping`, `standby`.
        """
        with self._lock:
            return self._state

    @property
    def last_heartbeat_ms(self) -> int:
        """Return the time of the last accepted heartbeat.

        Returns:
            int: Milliseconds since the epoch, or the process start time when no
            heartbeat has been accepted yet.
        """
        with self._lock:
            return self._last_heartbeat_ms

    def response(self) -> CoordinatorResponse:
        """Return the answer the primary receives.

        The state and the heartbeat time are read under one lock, so the answer
        can never pair a fresh state with a stale heartbeat time.

        Returns:
            CoordinatorResponse: Current state, last heartbeat time, and whether
            the primary may run.
        """
        with self._lock:
            return CoordinatorResponse(
                state=self._state,
                last_heartbeat_ms=self._last_heartbeat_ms,
                may_run=may_run(self._state),
            )

    def record_heartbeat(self, now_ms: int | None = None) -> None:
        """Accept a heartbeat and yield the bot back to a live primary.

        A heartbeat proves the primary is alive, and a live primary is the
        serving host. The secondary therefore yields: the state becomes
        `stopping` immediately and the bridge is released, so the primary is
        never told it may run while the secondary still holds the bot.

        Yielding is the secondary's obligation, not a courtesy. The primary may
        keep serving on its own evidence even while this host claims to be
        serving, so a secondary that refused to yield would leave two pollers on
        one bot account indefinitely.

        Args:
            now_ms: Current time in milliseconds; defaults to the injected clock.
        """
        now = self._clock() if now_ms is None else now_ms
        with self._lock:
            self._last_heartbeat_ms = now
            if self._provider.failback(self._state):
                LOGGER.warning(
                    "primary is alive again (heartbeat at %d ms); yielding the bot "
                    "back to it",
                    now,
                )
                self._state = STATE_STOPPING
                self._attempt_stop(now)

    def tick(self, now_ms: int | None = None) -> None:
        """Advance the state machine.

        Args:
            now_ms: Current time in milliseconds; defaults to the injected clock.
        """
        now = self._clock() if now_ms is None else now_ms
        with self._lock:
            if self._state == STATE_STANDBY:
                self._maybe_take_over(now)
            elif self._state == STATE_STOPPING:
                self._attempt_stop(now)

    def _maybe_take_over(self, now_ms: int) -> None:
        """Start the bridge when the primary has been absent long enough.

        Args:
            now_ms: Current time in milliseconds.
        """
        silent_ms = now_ms - self._last_heartbeat_ms
        threshold_ms = self._failure_window_ms + self._takeover_delay_ms
        if not self._provider.failover(
            silent_ms, self._failure_window_ms, self._takeover_delay_ms
        ):
            return
        if now_ms < self._next_start_attempt_ms:
            # A previous attempt failed and its retry interval has not elapsed.
            # Retrying on every tick would flood the journal and the service
            # manager while the bridge unit stays broken.
            return
        LOGGER.warning(
            "no heartbeat for %d ms (threshold %d ms); taking over",
            silent_ms,
            threshold_ms,
        )
        if self._bridge.start():
            self._state = STATE_ACTIVE
            LOGGER.warning(
                "took over the bot; last heartbeat was %d ms ago", silent_ms
            )
            return
        # A failed start must never look like ownership. Staying in standby keeps
        # the primary authorised, and the attempt is retried after the interval.
        self._next_start_attempt_ms = now_ms + self._retry_interval_ms
        LOGGER.error(
            "bridge start failed; staying in standby and retrying in %d ms",
            self._retry_interval_ms,
        )

    def _attempt_stop(self, now_ms: int) -> None:
        """Release the bot so a healthy primary can serve again.

        This is the secondary's half of the handover. A heartbeat proves the
        primary is alive, and a live primary is the serving host, so the
        secondary must give the bot back rather than keep it. The state becomes
        `standby` only after the service is observed inactive, because reporting
        `standby` while the bridge still polls would authorise the primary to
        start and produce two pollers.

        A stop that keeps failing is retried on every tick, but the error is
        logged at most once per retry interval. A unit that cannot stop would
        otherwise write one error per second forever and bury the reason.

        Args:
            now_ms: Current time in milliseconds, used to throttle the error log.
        """
        if self._bridge.is_active():
            if not self._bridge.stop():
                self._log_stop_failure(
                    now_ms,
                    "bridge stop failed; staying in stopping until it is inactive",
                )
                return
        if self._bridge.is_active():
            self._log_stop_failure(
                now_ms, "bridge still active after stop; staying in stopping"
            )
            return
        self._state = STATE_STANDBY
        self._last_stop_error_log_ms = None
        # The gate is closed again before the state is reported, so a listener
        # started by systemd or an operator while this host holds nothing cannot
        # connect to WeChat. A stop already closed it; this covers a host that
        # reached standby without ever starting the listener.
        self._bridge.ensure_blocked()
        LOGGER.info("released the bot; reporting standby")

    def _log_stop_failure(self, now_ms: int, message: str) -> None:
        """Log a stop failure, at most once per retry interval.

        Args:
            now_ms: Current time in milliseconds.
            message: Failure description.
        """
        last = self._last_stop_error_log_ms
        if last is not None and now_ms - last < self._retry_interval_ms:
            return
        self._last_stop_error_log_ms = now_ms
        LOGGER.error("%s", message)

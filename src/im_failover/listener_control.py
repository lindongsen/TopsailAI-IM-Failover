"""Start and stop the listener with the connect marker in the right order.

Author: DawsonLin
Purpose: Keep the connect marker and the bridge service consistent in one place,
so every caller that starts or stops the listener uses the same ordering.

The bridge reads the connect marker once at startup, so the ordering is not a
detail:

- Before a start the marker must be absent, otherwise the listener starts and
  never connects to WeChat. A start whose marker cannot be removed is refused,
  because a listener that reports active while it never connects would make this
  host claim the bot and serve nothing.
- A start that fails restores the marker, because this host is not serving and a
  later start must not connect.
- Before a stop the marker must be present, so a listener that systemd or an
  operator starts later does not connect. A stop whose marker cannot be written
  still stops the service: releasing the bot is the safety-critical half, and a
  listener left polling is the double-poll this component exists to prevent.
- A host that is not serving keeps the marker present even when it never started
  the listener, because an operator or a boot-time start would otherwise connect
  to WeChat on a host that holds nothing.
"""

from __future__ import annotations

import logging

from .bridge_control import BridgeControl
from .connect_marker import ConnectGate

LOGGER = logging.getLogger(__name__)


class ListenerControl:
    """Drive the bridge service and the connect marker as one operation."""

    def __init__(self, bridge: BridgeControl, marker: ConnectGate) -> None:
        """Create a controller for one host.

        Args:
            bridge: Controller for the bridge service unit.
            marker: Gate for the connect marker the bridge reads at startup.
        """
        self._bridge = bridge
        self._marker = marker

    def start(self) -> bool:
        """Open the marker and start the bridge service.

        The marker is removed first, because the listener reads it once at
        startup. A marker that cannot be removed refuses the start: the listener
        would come up disconnected while this host reports that it serves. A
        start that does not reach `active` closes the marker again, because this
        host is not serving.

        A service that is already active while the marker was present is
        restarted rather than started: the running listener read the marker at
        its own startup and never connected, and a start on an active unit is a
        no-op, so it would keep serving nothing while this host reports that it
        serves.

        Returns:
            bool: True only when the service was observed active.
        """
        was_blocked = self._marker.is_blocked()
        if not self._marker.allow():
            LOGGER.error(
                "not starting %s: the connect marker could not be removed, so the "
                "listener would start without connecting to WeChat",
                self._bridge.unit,
            )
            return False
        if was_blocked and self._bridge.is_active():
            LOGGER.warning(
                "%s is already active but the connect marker was present; "
                "restarting it so the listener re-reads the marker",
                self._bridge.unit,
            )
            started = self._bridge.restart()
        else:
            started = self._bridge.start()
        if started:
            return True
        LOGGER.error(
            "%s did not start; closing the connect marker again so a later start "
            "does not connect to WeChat",
            self._bridge.unit,
        )
        self._marker.block()
        return False

    def stop(self) -> bool:
        """Close the marker and stop the bridge service.

        The marker is written first so a listener started later does not connect.
        A marker that cannot be written is reported but does not block the stop:
        releasing the bot matters more than the next start's gate.

        Returns:
            bool: True only when the service was observed inactive.
        """
        if not self._marker.block():
            LOGGER.error(
                "connect marker could not be written before stopping %s; a listener "
                "started later would connect to WeChat",
                self._bridge.unit,
            )
        return self._bridge.stop()

    def ensure_blocked(self) -> bool:
        """Close the marker without touching the service.

        A host that is not serving must keep the gate closed even when it never
        started the listener, because an operator or a boot-time start would
        otherwise connect to WeChat on a host that holds nothing.

        Returns:
            bool: True when the marker is present.
        """
        return self._marker.block()

    def is_active(self) -> bool:
        """Report whether the bridge service may still be polling the bot.

        Returns:
            bool: True when the service is active or in a transitional state.
        """
        return self._bridge.is_active()

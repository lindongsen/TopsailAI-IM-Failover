"""The IM provider seam: the one interface a new IM implements.

Author: DawsonLin
Purpose: Keep every IM-specific part behind one interface, so the coordinator
and the primary loop never name a specific IM. A provider owns the listener
(service control plus the connect gate), the reachability probe, and the two
decisions that differ per IM: when to fail over and when to fail back.

The coordinator and the primary loop own the state machine and the logging; the
provider owns only the rules and the wiring. That split is what lets a second IM
arrive without touching either loop.

A provider is stateless: the configuration is passed to the builders, so one
instance serves any number of hosts and the decision rules can be exercised
without a configuration at all.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from ..reachability import ProbeResult

if TYPE_CHECKING:
    from ..config import Config
    from ..coordinator import ListenerController


class Probe(Protocol):
    """The reachability check the primary consults before standing down."""

    @property
    def target(self) -> str:
        """Return the probe target as `host:port`, safe to log.

        Returns:
            str: Configured target.
        """
        ...

    def check(self) -> ProbeResult:
        """Report whether this host can still reach the IM service.

        Returns:
            ProbeResult: Whether the service is reachable, why, and when it was
            checked.
        """
        ...


class ImProvider(Protocol):
    """One IM's failover behaviour.

    Every member is IM-specific by construction. A provider that needs a
    different lease mechanism, a different service manager, or a different
    failover rule implements this interface and registers itself; neither the
    coordinator nor the primary loop changes.
    """

    name: str

    def listener(self, config: "Config") -> ListenerController:
        """Build the listener controller for this IM.

        The listener controller is the whole "who may serve" gate: the service
        that runs the IM client, the connect gate that stops a host that is not
        serving from connecting, and the observation of whether the service is
        still active.

        Args:
            config: Validated configuration.

        Returns:
            ListenerController: Controller for this IM's listener.
        """
        ...

    def probe(self, config: "Config") -> Probe:
        """Build the reachability probe for this IM.

        Args:
            config: Validated configuration.

        Returns:
            Probe: Probe that answers whether this host can still serve.
        """
        ...

    def failover(
        self, silent_ms: int, failure_window_ms: int, takeover_delay_ms: int
    ) -> bool:
        """Decide whether the secondary takes over after this much silence.

        Args:
            silent_ms: Milliseconds since the last accepted heartbeat.
            failure_window_ms: Configured failure window in milliseconds.
            takeover_delay_ms: Configured takeover delay in milliseconds.

        Returns:
            bool: True when the secondary should take over.
        """
        ...

    def failback(self, state: str) -> bool:
        """Decide whether the secondary hands the bot back in this state.

        Args:
            state: The secondary's current state.

        Returns:
            bool: True when the secondary should yield the bot.
        """
        ...

    def stand_down(self, permitted: bool, reachable: bool) -> bool:
        """Decide whether the primary stands down.

        Args:
            permitted: Whether the secondary permits the primary to run.
            reachable: Whether this host can still reach the IM service.

        Returns:
            bool: True when the primary should release the listener.
        """
        ...

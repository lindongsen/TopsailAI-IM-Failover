"""The WeChat provider: the behaviour this component shipped with.

Author: DawsonLin
Purpose: Keep the WeChat failover rules in one place, so the coordinator and the
primary loop hold no WeChat-specific branch. The rules are the ones the
component already had, moved behind the provider seam unchanged:

- The listener is `topsailai-weixin.service` gated by the connect marker the
  bridge reads at startup.
- Reachability is one TCP connection plus a TLS handshake to the WeChat API host.
- Failover happens after the failure window plus the takeover delay.
- Failback happens as soon as a heartbeat proves the primary is alive, which is
  the `active` state.
- The primary stands down only when the secondary denies permission **and** this
  host cannot reach the WeChat API.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..bridge_control import BridgeControl
from ..connect_marker import ConnectMarker
from ..listener_control import ListenerControl
from ..protocol import STATE_ACTIVE
from ..reachability import ReachabilityProbe
from .base import Probe
from .registry import register

if TYPE_CHECKING:
    from ..config import Config
    from ..coordinator import ListenerController


class WeixinProvider:
    """The WeChat implementation of the IM provider seam."""

    name = "weixin"

    def listener(self, config: "Config") -> "ListenerController":
        """Build the WeChat listener controller.

        Args:
            config: Validated configuration.

        Returns:
            ListenerController: Service control plus the connect marker gate.
        """
        return ListenerControl(
            bridge=BridgeControl(unit=config.bridge_unit),
            marker=ConnectMarker(config.connect_marker_path),
        )

    def probe(self, config: "Config") -> Probe:
        """Build the WeChat reachability probe.

        Args:
            config: Validated configuration.

        Returns:
            Probe: TCP plus TLS probe against the configured WeChat API host.
        """
        return ReachabilityProbe(
            host=config.wechat_probe_host,
            port=config.wechat_probe_port,
            timeout_s=config.wechat_probe_timeout_s,
            min_interval_s=config.wechat_probe_min_interval_s,
        )

    def failover(
        self, silent_ms: int, failure_window_ms: int, takeover_delay_ms: int
    ) -> bool:
        """Take over after the failure window plus the takeover delay.

        Args:
            silent_ms: Milliseconds since the last accepted heartbeat.
            failure_window_ms: Configured failure window in milliseconds.
            takeover_delay_ms: Configured takeover delay in milliseconds.

        Returns:
            bool: True when the silence has lasted long enough to take over.
        """
        return silent_ms >= failure_window_ms + takeover_delay_ms

    def failback(self, state: str) -> bool:
        """Yield the bot as soon as a heartbeat proves the primary is alive.

        Args:
            state: The secondary's current state.

        Returns:
            bool: True when the secondary is serving and must yield.
        """
        return state == STATE_ACTIVE

    def stand_down(self, permitted: bool, reachable: bool) -> bool:
        """Stand down only when denied permission and unable to reach WeChat.

        Args:
            permitted: Whether the secondary permits the primary to run.
            reachable: Whether this host can still reach the WeChat API.

        Returns:
            bool: True when the primary should release the listener.
        """
        return not permitted and not reachable


register(WeixinProvider())

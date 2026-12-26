"""Step definitions for the connect marker across a failover.

Author: DawsonLin
Purpose: Prove the user-visible ordering rule: the marker is removed before the
listener starts and written before it stops, so a host that is not serving never
logs in to WeChat.

The marker is the real file gate on a temporary path, and the listener is a fake
that records the order of its calls. The coordinator is the real state machine,
so the scenario exercises the same code the secondary runs.
"""

from __future__ import annotations

import os

import pytest
from pytest_bdd import given, scenarios, then, when

from weixin_failover.connect_marker import ConnectMarker
from weixin_failover.coordinator import Coordinator
from weixin_failover.listener_control import ListenerControl
from weixin_failover.protocol import STATE_STANDBY

scenarios("connect_marker.feature")

# The failure window plus the takeover delay the scenarios use, in milliseconds.
# A short window keeps the scenario fast; the production default stays 30 s.
TAKEOVER_MS = 30_000


class RecordingBridge:
    """Bridge controller that records the order of its calls."""

    def __init__(self, start_ok: bool = True) -> None:
        """Configure the fake.

        Args:
            start_ok: Whether `start` reports success.
        """
        self.start_ok = start_ok
        self.active = False
        self.calls: list[str] = []

    def start(self) -> bool:
        """Record a start attempt.

        Returns:
            bool: Configured result.
        """
        self.calls.append("start")
        if self.start_ok:
            self.active = True
        return self.start_ok

    def restart(self) -> bool:
        """Record a restart attempt.

        Returns:
            bool: Configured result.
        """
        self.calls.append("restart")
        if self.start_ok:
            self.active = True
        return self.start_ok

    def stop(self) -> bool:
        """Record a stop attempt.

        Returns:
            bool: Always True.
        """
        self.calls.append("stop")
        self.active = False
        return True

    def is_active(self) -> bool:
        """Report the simulated service state.

        Returns:
            bool: Whether the fake service is active.
        """
        return self.active

    @property
    def unit(self) -> str:
        """Return the unit name this controller drives.

        Returns:
            str: systemd unit name.
        """
        return "topsailai-weixin.service"


class RecordingMarker:
    """Connect gate that records its calls beside the bridge's."""

    def __init__(self, path: str, calls: list[str]) -> None:
        """Wrap the real marker and share the call log.

        Args:
            path: Absolute marker path.
            calls: Shared call log the bridge also appends to.
        """
        self._marker = ConnectMarker(path)
        self._calls = calls

    @property
    def path(self) -> str:
        """Return the marker path.

        Returns:
            str: Absolute marker path.
        """
        return self._marker.path

    def block(self) -> bool:
        """Write the marker and record the call.

        Returns:
            bool: True when the marker is present.
        """
        self._calls.append("block")
        return self._marker.block()

    def allow(self) -> bool:
        """Remove the marker and record the call.

        Returns:
            bool: True when the marker is absent.
        """
        self._calls.append("allow")
        return self._marker.allow()

    def is_blocked(self) -> bool:
        """Report whether the marker is present.

        Returns:
            bool: True when the marker file exists.
        """
        return self._marker.is_blocked()



@pytest.fixture()
def flow(tmp_path) -> dict[str, object]:
    """Build one coordinator with a real marker and a recording bridge.

    Args:
        tmp_path: Pytest temporary directory.

    Returns:
        dict: The collaborators and the shared call log.
    """
    bridge = RecordingBridge()
    marker = RecordingMarker(str(tmp_path / "connect.enabled"), bridge.calls)
    control = ListenerControl(bridge=bridge, marker=marker)
    coordinator = Coordinator(
        bridge=control,
        failure_window_s=20.0,
        takeover_delay_s=10.0,
        clock=lambda: 0,
    )
    return {
        "bridge": bridge,
        "marker": marker,
        "control": control,
        "coordinator": coordinator,
    }


@given("a secondary coordinator with a connect marker")
def secondary_with_marker(flow: dict[str, object]) -> None:
    """The fixture already built the coordinator; nothing else is needed.

    Args:
        flow: Scenario collaborators.
    """


@given("the primary has been silent for longer than the failure window")
def primary_is_silent(flow: dict[str, object]) -> None:
    """Record a heartbeat at time zero so the window is measured from it.

    Args:
        flow: Scenario collaborators.
    """
    flow["coordinator"].record_heartbeat(0)


@given("the coordinator has taken over")
def coordinator_took_over(flow: dict[str, object]) -> None:
    """Advance the state machine past the takeover threshold.

    Args:
        flow: Scenario collaborators.
    """
    flow["coordinator"].tick(TAKEOVER_MS)


@given("the listener cannot start")
def listener_cannot_start(flow: dict[str, object]) -> None:
    """Make the fake bridge refuse to start.

    Args:
        flow: Scenario collaborators.
    """
    flow["bridge"].start_ok = False


@given("the listener is already running with the gate closed")
def listener_running_blocked(flow: dict[str, object]) -> None:
    """Simulate a listener that started while the marker was present.

    The listener read the marker at its own startup and never connected, and a
    plain start on an active unit is a no-op, so only a restart can make it
    re-read the marker.

    Args:
        flow: Scenario collaborators.
    """
    flow["bridge"].active = True
    flow["marker"].block()


@when("the coordinator takes over")
def coordinator_takes_over(flow: dict[str, object]) -> None:
    """Advance the state machine past the takeover threshold.

    Args:
        flow: Scenario collaborators.
    """
    flow["coordinator"].tick(TAKEOVER_MS)


@when("a heartbeat arrives")
def heartbeat_arrives(flow: dict[str, object]) -> None:
    """Record a heartbeat, which makes the secondary yield the bot.

    Args:
        flow: Scenario collaborators.
    """
    flow["coordinator"].record_heartbeat(TAKEOVER_MS + 1_000)


@then("the connect marker is present")
def marker_is_present(flow: dict[str, object]) -> None:
    """Assert the gate is closed.

    Args:
        flow: Scenario collaborators.
    """
    assert os.path.exists(flow["marker"].path) is True


@then("the connect marker is absent")
def marker_is_absent(flow: dict[str, object]) -> None:
    """Assert the gate is open.

    Args:
        flow: Scenario collaborators.
    """
    assert os.path.exists(flow["marker"].path) is False


@then("the listener was started after the marker was removed")
def start_followed_allow(flow: dict[str, object]) -> None:
    """Assert the marker was removed before the service was started.

    Args:
        flow: Scenario collaborators.
    """
    calls = flow["bridge"].calls
    assert calls.index("allow") < calls.index("start")


@then("the listener was stopped after the marker was written")
def stop_followed_block(flow: dict[str, object]) -> None:
    """Assert the marker was written before the service was stopped.

    Args:
        flow: Scenario collaborators.
    """
    calls = flow["bridge"].calls
    assert calls.index("block") < calls.index("stop")


@then("the listener was restarted after the marker was removed")
def restart_followed_allow(flow: dict[str, object]) -> None:
    """Assert the marker was removed before the service was restarted.

    Args:
        flow: Scenario collaborators.
    """
    calls = flow["bridge"].calls
    assert calls.index("allow") < calls.index("restart")


@then("the coordinator reports standby")
def coordinator_reports_standby(flow: dict[str, object]) -> None:
    """Assert a failed start never claims ownership.

    Args:
        flow: Scenario collaborators.
    """
    assert flow["coordinator"].state == STATE_STANDBY

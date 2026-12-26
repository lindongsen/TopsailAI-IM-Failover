"""Unit tests for the listener controller that owns the marker ordering.

Author: DawsonLin
"""

from __future__ import annotations

import logging

import pytest

from weixin_failover.listener_control import ListenerControl


class FakeBridge:
    """Bridge controller whose behaviour each test controls."""

    def __init__(self, start_ok: bool = True, stop_ok: bool = True) -> None:
        """Configure the fake.

        Args:
            start_ok: Whether `start` reports success.
            stop_ok: Whether `stop` reports success.
        """
        self.start_ok = start_ok
        self.stop_ok = stop_ok
        self.active = False
        self.start_calls = 0
        self.stop_calls = 0
        self.restart_calls = 0
        self.unit = "topsailai-weixin.service"

    def start(self) -> bool:
        """Record a start attempt.

        Returns:
            bool: Configured result.
        """
        self.start_calls += 1
        if self.start_ok:
            self.active = True
        return self.start_ok

    def restart(self) -> bool:
        """Record a restart attempt.

        Returns:
            bool: Configured result.
        """
        self.restart_calls += 1
        if self.start_ok:
            self.active = True
        return self.start_ok

    def stop(self) -> bool:
        """Record a stop attempt.

        Returns:
            bool: Configured result.
        """
        self.stop_calls += 1
        if self.stop_ok:
            self.active = False
        return self.stop_ok

    def is_active(self) -> bool:
        """Report the simulated service state.

        Returns:
            bool: Whether the fake service is active.
        """
        return self.active


class FakeMarker:
    """Connect gate that records the order of its calls."""

    def __init__(self, block_ok: bool = True, allow_ok: bool = True) -> None:
        """Configure the fake.

        Args:
            block_ok: Whether `block` reports success.
            allow_ok: Whether `allow` reports success.
        """
        self.block_ok = block_ok
        self.allow_ok = allow_ok
        self.blocked = False
        self.calls: list[str] = []

    def block(self) -> bool:
        """Record a block call.

        Returns:
            bool: Configured result.
        """
        self.calls.append("block")
        if self.block_ok:
            self.blocked = True
        return self.block_ok

    def allow(self) -> bool:
        """Record an allow call.

        Returns:
            bool: Configured result.
        """
        self.calls.append("allow")
        if self.allow_ok:
            self.blocked = False
        return self.allow_ok

    def is_blocked(self) -> bool:
        """Report whether the marker is present.

        Returns:
            bool: Whether the fake marker is present.
        """
        return self.blocked


def test_start_removes_the_marker_before_starting_the_service() -> None:
    """The listener reads the marker once at startup, so it must be gone first."""
    bridge = FakeBridge()
    marker = FakeMarker()
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.start() is True
    assert marker.calls == ["allow"]
    assert bridge.start_calls == 1
    assert marker.blocked is False


def test_start_is_refused_when_the_marker_cannot_be_removed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A listener that would never connect must not be reported as serving."""
    bridge = FakeBridge()
    marker = FakeMarker(allow_ok=False)
    control = ListenerControl(bridge=bridge, marker=marker)
    with caplog.at_level(logging.ERROR, logger="weixin_failover"):
        assert control.start() is False
    assert bridge.start_calls == 0
    assert "connect marker could not be removed" in caplog.text


def test_failed_start_closes_the_marker_again() -> None:
    """A host that did not start must not leave the gate open."""
    bridge = FakeBridge(start_ok=False)
    marker = FakeMarker()
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.start() is False
    assert marker.calls == ["allow", "block"]
    assert marker.blocked is True


def test_stop_writes_the_marker_before_stopping_the_service() -> None:
    """A listener started later must not connect, so the gate closes first."""
    bridge = FakeBridge()
    marker = FakeMarker()
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.stop() is True
    assert marker.calls == ["block"]
    assert bridge.stop_calls == 1
    assert marker.blocked is True


def test_stop_still_stops_when_the_marker_cannot_be_written(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Releasing the bot matters more than the next start's gate."""
    bridge = FakeBridge()
    marker = FakeMarker(block_ok=False)
    control = ListenerControl(bridge=bridge, marker=marker)
    with caplog.at_level(logging.ERROR, logger="weixin_failover"):
        assert control.stop() is True
    assert bridge.stop_calls == 1
    assert "connect marker could not be written" in caplog.text


def test_ensure_blocked_closes_the_gate_without_touching_the_service() -> None:
    """A host that never started the listener still keeps the gate closed."""
    bridge = FakeBridge()
    marker = FakeMarker()
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.ensure_blocked() is True
    assert marker.calls == ["block"]
    assert bridge.start_calls == 0
    assert bridge.stop_calls == 0


def test_is_active_reports_the_service_state() -> None:
    """The controller forwards the service observation unchanged."""
    bridge = FakeBridge()
    control = ListenerControl(bridge=bridge, marker=FakeMarker())
    assert control.is_active() is False
    bridge.active = True
    assert control.is_active() is True


def test_start_restarts_a_running_listener_that_started_blocked() -> None:
    """A start on an active unit is a no-op, so the listener must be restarted."""
    bridge = FakeBridge()
    bridge.active = True
    marker = FakeMarker()
    marker.blocked = True
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.start() is True
    assert bridge.restart_calls == 1
    assert bridge.start_calls == 0
    assert marker.blocked is False


def test_start_does_not_restart_a_running_listener_that_was_already_allowed() -> None:
    """An active listener that already read an absent marker needs no restart."""
    bridge = FakeBridge()
    bridge.active = True
    marker = FakeMarker()
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.start() is True
    assert bridge.restart_calls == 0
    assert bridge.start_calls == 1


def test_failed_restart_closes_the_marker_again() -> None:
    """A restart that does not settle active must not leave the gate open."""
    bridge = FakeBridge(start_ok=False)
    bridge.active = True
    marker = FakeMarker()
    marker.blocked = True
    control = ListenerControl(bridge=bridge, marker=marker)
    assert control.start() is False
    assert bridge.restart_calls == 1
    assert marker.blocked is True

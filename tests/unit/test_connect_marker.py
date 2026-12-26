"""Unit tests for the connect marker file.

Author: DawsonLin
"""

from __future__ import annotations

import logging
import os

import pytest

from weixin_failover.connect_marker import ConnectMarker


def _marker(tmp_path: pytest.TempPathFactory) -> ConnectMarker:
    """Build a marker gate for a path inside the temporary directory.

    Args:
        tmp_path: Pytest temporary directory.

    Returns:
        ConnectMarker: Gate for a not-yet-existing marker.
    """
    return ConnectMarker(str(tmp_path / "connect.enabled"))


def test_block_creates_the_marker(tmp_path) -> None:
    """Blocking writes the file the listener reads at startup."""
    marker = _marker(tmp_path)
    assert marker.block() is True
    assert os.path.exists(marker.path) is True


def test_block_is_idempotent(tmp_path) -> None:
    """A second block reports success without touching the existing marker."""
    marker = _marker(tmp_path)
    assert marker.block() is True
    assert marker.block() is True
    assert os.path.exists(marker.path) is True


def test_allow_removes_the_marker(tmp_path) -> None:
    """Allowing deletes the marker so the listener may connect."""
    marker = _marker(tmp_path)
    marker.block()
    assert marker.allow() is True
    assert os.path.exists(marker.path) is False


def test_allow_is_idempotent(tmp_path) -> None:
    """An absent marker is the desired state, not a failure."""
    marker = _marker(tmp_path)
    assert marker.allow() is True
    assert os.path.exists(marker.path) is False


def test_block_reports_a_failure_when_the_directory_is_missing(tmp_path) -> None:
    """A marker that cannot be written is reported, not raised."""
    marker = ConnectMarker(str(tmp_path / "missing" / "connect.enabled"))
    assert marker.block() is False


def test_allow_reports_a_failure_when_the_path_is_a_directory(tmp_path) -> None:
    """A path that cannot be removed is reported, not raised."""
    directory = tmp_path / "connect.enabled"
    directory.mkdir()
    marker = ConnectMarker(str(directory))
    assert marker.allow() is False


def test_block_logs_the_failure(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    """A failed write names the path and the error."""
    marker = ConnectMarker(str(tmp_path / "missing" / "connect.enabled"))
    with caplog.at_level(logging.ERROR, logger="weixin_failover"):
        marker.block()
    assert "could not write connect marker" in caplog.text
    assert "connect.enabled" in caplog.text


def test_marker_has_no_content(tmp_path) -> None:
    """The marker is a file-existence gate, so it carries no bytes."""
    marker = _marker(tmp_path)
    marker.block()
    assert os.path.getsize(marker.path) == 0


def test_marker_is_owner_only(tmp_path) -> None:
    """The marker is created with mode 600."""
    marker = _marker(tmp_path)
    marker.block()
    assert os.stat(marker.path).st_mode & 0o777 == 0o600


def test_is_blocked_reports_the_marker_presence(tmp_path) -> None:
    """The gate reports whether the marker exists before a start."""
    marker = _marker(tmp_path)
    assert marker.is_blocked() is False
    marker.block()
    assert marker.is_blocked() is True
    marker.allow()
    assert marker.is_blocked() is False


def test_is_blocked_reports_an_unreadable_path_as_absent(tmp_path) -> None:
    """A path that cannot be inspected is reported as absent, not raised."""
    marker = ConnectMarker(str(tmp_path / "missing" / "connect.enabled"))
    assert marker.is_blocked() is False

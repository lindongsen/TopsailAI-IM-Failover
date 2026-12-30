"""Unit tests for the IM provider seam.

Author: DawsonLin
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from weixin_failover.listener_control import ListenerControl
from weixin_failover.protocol import STATE_ACTIVE, STATE_STANDBY, STATE_STOPPING
from weixin_failover.providers import (
    DEFAULT_PROVIDER,
    ProviderError,
    available,
    get_provider,
    register,
)
from weixin_failover.providers.weixin import WeixinProvider
from weixin_failover.reachability import ReachabilityProbe


def test_the_default_provider_is_weixin() -> None:
    """A deployment that names no provider keeps the WeChat behaviour."""
    assert DEFAULT_PROVIDER == "weixin"
    assert get_provider().name == "weixin"
    assert get_provider("").name == "weixin"
    assert get_provider(None).name == "weixin"


def test_weixin_is_registered() -> None:
    """The WeChat provider registers itself at import time."""
    assert "weixin" in available()
    assert isinstance(get_provider("weixin"), WeixinProvider)


def test_an_unknown_provider_is_rejected() -> None:
    """A typo must fail loudly instead of silently falling back to WeChat."""
    with pytest.raises(ProviderError, match="unknown provider"):
        get_provider("no-such-im")


def test_a_new_provider_can_register_itself() -> None:
    """Adding an IM means registering one implementation under its own name."""

    class _FakeProvider:
        """Minimal provider used to prove the registry accepts a new IM."""

        name = "fake-im"

    provider = _FakeProvider()
    try:
        assert register(provider) is provider
        assert "fake-im" in available()
        assert get_provider("fake-im") is provider
    finally:
        from weixin_failover.providers import registry

        registry._REGISTRY.pop("fake-im", None)  # noqa: SLF001 - test cleanup


def test_weixin_failover_waits_for_window_plus_delay() -> None:
    """The WeChat failover rule is the one the component shipped with."""
    provider = WeixinProvider()
    assert provider.failover(29_999, 20_000, 10_000) is False
    assert provider.failover(30_000, 20_000, 10_000) is True


@pytest.mark.parametrize(
    "state,expected",
    [
        (STATE_ACTIVE, True),
        (STATE_STANDBY, False),
        (STATE_STOPPING, False),
    ],
)
def test_weixin_fails_back_only_while_serving(state: str, expected: bool) -> None:
    """A heartbeat yields the bot only when this host is the one serving."""
    assert WeixinProvider().failback(state) is expected


@pytest.mark.parametrize(
    "permitted,reachable,expected",
    [
        (False, False, True),
        (False, True, False),
        (True, False, False),
        (True, True, False),
    ],
)
def test_weixin_stands_down_only_when_denied_and_unreachable(
    permitted: bool, reachable: bool, expected: bool
) -> None:
    """A host that can still serve keeps serving, whatever the secondary says."""
    assert WeixinProvider().stand_down(permitted, reachable) is expected


def test_weixin_builds_a_listener_and_a_probe() -> None:
    """The provider wires the WeChat listener and probe from configuration."""
    config = SimpleNamespace(
        bridge_unit="topsailai-weixin.service",
        connect_marker_path="/srv/example/connect.enabled",
        wechat_probe_host="ilinkai.weixin.qq.com",
        wechat_probe_port=443,
        wechat_probe_timeout_s=3.0,
        wechat_probe_min_interval_s=30.0,
    )
    provider = WeixinProvider()
    assert isinstance(provider.listener(config), ListenerControl)
    probe = provider.probe(config)
    assert isinstance(probe, ReachabilityProbe)
    assert probe.target == "ilinkai.weixin.qq.com:443"

"""Provider registry: one name per IM, and one default.

Author: DawsonLin
Purpose: Let configuration select an IM provider by name, and let a new IM
register itself without editing the coordinator or the primary loop.

The registry is a plain mapping filled at import time. A provider module
registers its instance when it is imported, so adding an IM means adding one
module and one import line in `providers/__init__.py`.
"""

from __future__ import annotations

from .base import ImProvider

# The provider used when configuration names none. WeChat is the only IM this
# component supports today, so an existing deployment keeps working unchanged.
DEFAULT_PROVIDER = "weixin"

_REGISTRY: dict[str, ImProvider] = {}


class ProviderError(ValueError):
    """Raised when a provider name does not resolve to an implementation."""


def register(provider: ImProvider) -> ImProvider:
    """Register one provider under its own name.

    Args:
        provider: Provider instance to register.

    Returns:
        ImProvider: The same instance, so the call can be used as a decorator.
    """
    _REGISTRY[provider.name] = provider
    return provider


def available() -> tuple[str, ...]:
    """Return the registered provider names.

    Returns:
        tuple: Sorted provider names.
    """
    return tuple(sorted(_REGISTRY))


def get_provider(name: str | None = None) -> ImProvider:
    """Resolve a provider by name.

    An empty or missing name resolves to the default provider, so a deployment
    that never set the provider key keeps the behaviour it had before the seam
    existed.

    Args:
        name: Provider name, or None for the default.

    Returns:
        ImProvider: The registered provider.

    Raises:
        ProviderError: If the name is not registered.
    """
    key = (name or "").strip() or DEFAULT_PROVIDER
    try:
        return _REGISTRY[key]
    except KeyError as error:
        raise ProviderError(
            f"unknown provider {key!r}; available: {', '.join(available())}"
        ) from error

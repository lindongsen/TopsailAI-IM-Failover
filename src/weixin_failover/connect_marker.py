"""Connect marker file: the gate that decides whether the listener talks to WeChat.

Author: DawsonLin
Purpose: Write and remove the marker file the WeChat bridge reads at startup, so
a host that is not serving never logs in and polls the same bot account.

The bridge owns reading the marker (its contract S-10); this component owns
writing it, because this component is the one that knows which host is serving.
The bridge treats the file's existence as "do not connect to WeChat" and its
absence as "connect", and it reads the file once at startup, so every caller
here changes the marker immediately before starting or stopping the listener.

The marker carries no content, so creating the directory entry is the whole
write: there is no partial content a reader could observe, and no temporary file
plus rename is needed. Creating an existing marker and removing an absent one are
both no-ops, so every operation is idempotent.
"""

from __future__ import annotations

import logging
import os
from typing import Protocol

LOGGER = logging.getLogger(__name__)


class ConnectGate(Protocol):
    """The only connect-marker operations the state machine may perform."""

    def allow(self) -> bool:
        """Remove the marker so the listener may connect to WeChat.

        Returns:
            bool: True when the marker is absent.
        """
        ...

    def block(self) -> bool:
        """Write the marker so the listener does not connect to WeChat.

        Returns:
            bool: True when the marker is present.
        """
        ...

    def is_blocked(self) -> bool:
        """Report whether the marker is present.

        The listener reads the marker once at startup, so a marker present while
        the service is already active means the running listener never connected.
        Callers use this to decide whether the service must be restarted rather
        than started, because a start on an active unit is a no-op.

        Returns:
            bool: True when the marker file exists.
        """
        ...


class ConnectMarker:
    """Own the connect marker file the bridge reads at startup."""

    def __init__(self, path: str) -> None:
        """Create a marker gate for one path.

        Args:
            path: Absolute path of the marker file the bridge reads.
        """
        self._path = path

    @property
    def path(self) -> str:
        """Return the marker path this gate owns.

        Returns:
            str: Configured marker path.
        """
        return self._path

    def is_blocked(self) -> bool:
        """Report whether the marker is present.

        A marker that cannot be inspected is reported as absent, because the
        caller's next step is a plain start and a start is the safe default: the
        listener reads the marker itself and stays disconnected when it is there.
        `os.path.exists` already reports an unreadable path as absent.

        Returns:
            bool: True when the marker file exists.
        """
        return os.path.exists(self._path)

    def block(self) -> bool:
        """Create the marker so the listener does not connect to WeChat.

        The entry is created with `O_EXCL`, so the check and the create are one
        atomic step: an existing marker is reported as success without being
        touched, and two concurrent callers cannot both believe they created it.

        Returns:
            bool: True when the marker is present.
        """
        try:
            descriptor = os.open(
                self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
        except FileExistsError:
            return True
        except OSError as error:
            LOGGER.error(
                "could not write connect marker %s: %s: %s",
                self._path,
                type(error).__name__,
                error,
            )
            return False
        os.close(descriptor)
        LOGGER.info(
            "wrote connect marker %s; the listener will not connect to WeChat",
            self._path,
        )
        return True

    def allow(self) -> bool:
        """Remove the marker so the listener may connect to WeChat.

        An absent marker is the desired state, not a failure.

        Returns:
            bool: True when the marker is absent.
        """
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            return True
        except OSError as error:
            LOGGER.error(
                "could not remove connect marker %s: %s: %s",
                self._path,
                type(error).__name__,
                error,
            )
            return False
        LOGGER.info(
            "removed connect marker %s; the listener may connect to WeChat",
            self._path,
        )
        return True

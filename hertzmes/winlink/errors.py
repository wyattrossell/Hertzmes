"""The one exception type raised by the Winlink modules."""

from __future__ import annotations


class WinlinkError(Exception):
    """Bad message data, protocol violation, or a failed link."""


class LinkLost(WinlinkError):
    """The connection dropped or went silent (as opposed to the remote misbehaving)."""

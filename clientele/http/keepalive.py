"""When to send a WebSocket ping, and when to give up."""

from __future__ import annotations


class Keepalive:
    """Counts how long a WebSocket has waited for data.

    Only time spent waiting counts. So a program that was busy for a minute doesn't take a pong
    that has arrived, but isn't read yet, for a lost connection.
    """

    def __init__(self, interval: float | None) -> None:
        self._interval = interval
        self._waited = 0.0
        self._pinged = False

    @property
    def remaining(self) -> float | None:
        """How long to wait for data now. None means no limit."""
        return None if self._interval is None else max(self._interval - self._waited, 0.0)

    def add_wait(self, seconds: float) -> None:
        self._waited += seconds

    def data_received(self) -> None:
        """Any data shows that the server is there, not only a pong."""
        self._waited = 0.0
        self._pinged = False

    def ping_due(self) -> bool:
        """True if a ping must be sent now. Call it once before each wait.

        Raises:
            ConnectionError: If nothing arrived after the last ping.
        """
        if self._interval is None or self._waited < self._interval:
            return False
        if self._pinged:
            raise ConnectionError(f"The server did not answer a ping within {self._interval} seconds")
        self._waited = 0.0
        self._pinged = True
        return True

"""The two questions a view asks about work it runs in the background: is this result
still the one wanted, and is a load already running."""

from __future__ import annotations

from collections.abc import Callable


class Latest:
    """Only the newest request's result counts.

    ``start()`` marks a new request and ``watch()`` follows the one already current (a
    second page of it, say). Both return a check that turns False once a newer request
    has started.
    """

    def __init__(self) -> None:
        self._number = 0

    def start(self) -> Callable[[], bool]:
        self._number += 1
        return self.watch()

    def watch(self) -> Callable[[], bool]:
        number = self._number
        return lambda: number == self._number


class SingleLoad:
    """One load at a time.

        if not load.start(again=self.reload):
            return
        ...
        def done(result):
            if load.finish():      # asked for again meanwhile: reloading, drop this result
                return

    Without ``again``, a request made during a load is simply dropped.
    """

    def __init__(self) -> None:
        self.running = False
        self._again: Callable[[], None] | None = None

    def start(self, again: Callable[[], None] | None = None) -> bool:
        """True if the caller should load now."""
        if self.running:
            self._again = again
            return False
        self.running = True
        return True

    def finish(self) -> bool:
        """The load ended. True if it was asked for again, which has now been done."""
        self.running = False
        again, self._again = self._again, None
        if again is None:
            return False
        again()
        return True

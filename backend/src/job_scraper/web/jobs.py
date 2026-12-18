import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)


class JobAlreadyRunningError(Exception):
    def __init__(self, name: str, started_at: datetime) -> None:
        super().__init__(
            f"A {name} is already running (started {started_at.isoformat(timespec='seconds')})"
        )
        self.started_at = started_at


class ExclusiveJob[T]:
    """Runs at most one instance of a background job at a time.

    `start()` checks and claims the slot without awaiting in between, so on a
    single event loop two requests can't both start the job. The job runs as its
    own task rather than inside the request: a client disconnecting doesn't
    cancel it, and the slot is freed when the task ends, however it ends.

    Only guards within one process. Running several uvicorn workers would need a
    database-backed lock instead.
    """

    def __init__(
        self, name: str, factory: Callable[..., Coroutine[Any, Any, T]]
    ) -> None:
        self.name = name
        self._factory = factory
        self._task: asyncio.Task[T] | None = None
        self.started_at: datetime | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, *args: Any) -> asyncio.Task[T]:
        """Start the job, calling its factory with `args`."""
        if self.running:
            assert self.started_at is not None
            raise JobAlreadyRunningError(self.name, self.started_at)

        self.started_at = datetime.now(UTC)
        self._task = asyncio.create_task(self._factory(*args), name=self.name)
        self._task.add_done_callback(self._log_outcome)

        return self._task

    async def cancel(self) -> None:
        """Cancel the running job, if any, and wait for it to clean up."""
        if self._task is None or self._task.done():
            return

        self._task.cancel()

        try:
            await self._task
        except asyncio.CancelledError:
            pass

    def _log_outcome(self, task: asyncio.Task[T]) -> None:
        # Retrieve the exception so asyncio doesn't warn "never retrieved", and
        # so a failed background run shows up in the log.
        if task.cancelled():
            logger.warning("%s cancelled", self.name)
        elif exc := task.exception():
            logger.error("%s failed", self.name, exc_info=exc)

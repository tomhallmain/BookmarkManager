"""An asyncio event loop running on its own daemon thread."""
import asyncio
import concurrent.futures
import threading
from typing import Coroutine

from utils.logger import logger
from utils.translations import _


class LoopThread:
    """Runs an event loop until `stop()`. Other threads hand it coroutines
    with `submit()`. On stop, tasks still pending are cancelled and awaited
    before the loop closes, so none is destroyed while pending."""

    def __init__(self, name: str):
        self.name = name
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> "LoopThread":
        self._thread.start()
        return self

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.close()

    def submit(self, coro: Coroutine) -> concurrent.futures.Future:
        """Schedule `coro` on the loop; the returned future is thread-safe."""
        if self.loop.is_closed():
            coro.close()  # avoids "coroutine was never awaited"
            raise RuntimeError(_("The network thread has stopped"))
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def run(self, coro: Coroutine, timeout: float = 5):
        """Submit `coro` and wait for its result."""
        return self.submit(coro).result(timeout=timeout)

    def stop(self, timeout: float = 5) -> None:
        """Stop the loop and wait for the thread. Safe to call more than once."""
        if self.loop.is_closed():
            return
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
        except RuntimeError:
            return  # closed in the meantime
        if self._thread.is_alive():
            self._thread.join(timeout)
        if self._thread.is_alive():
            logger.warning(_("Network thread {0} did not stop in time").format(self.name))

    def is_alive(self) -> bool:
        return self._thread.is_alive()

import asyncio
import logging
import signal
import sys
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from ipaddress import ip_address
from threading import Lock, current_thread, main_thread
from types import FrameType
from typing import TextIO
from unicodedata import east_asian_width


TERMINAL_PEER_PORT_HEADER = "x-t2tp-terminal-peer-port"
STATUS_HEADER = "x-t2tp-status"
TERMINAL_UNAVAILABLE_STATUS = "terminal-unavailable"
TERMINAL_UNAVAILABLE_REASON = "terminal unavailable"
EXIT_SHORTCUT_HINT = "按 Ctrl+C 或 Ctrl+Z 退出" if hasattr(signal, "SIGTSTP") else "按 Ctrl+C 退出"


@contextmanager
def exit_on_ctrl_z() -> Iterator[None]:
    suspend = getattr(signal, "SIGTSTP", None)
    if suspend is None or current_thread() is not main_thread():
        yield
        return

    def exit_instead_of_suspending(_: int, frame: FrameType | None) -> None:
        # During asyncio.run(), its SIGINT handler cancels the main task and closes the listeners.
        interrupt = signal.getsignal(signal.SIGINT)
        if callable(interrupt):
            interrupt(signal.SIGINT, frame)
        else:
            raise KeyboardInterrupt

    previous = signal.signal(suspend, exit_instead_of_suspending)
    try:
        yield
    finally:
        signal.signal(suspend, previous)


def loopback_peer_port(address: object) -> int | None:
    if isinstance(address, tuple) and len(address) >= 2:
        host, port = address[:2]
        if isinstance(host, str) and type(port) is int and 1 <= port <= 65535:
            try:
                if ip_address(host).is_loopback:
                    return port
            except ValueError:
                return None
    return None


class ConnectionStatus:
    def __init__(self, stream: TextIO | None = None):
        self._stream = stream if stream is not None else sys.stderr
        self._interactive = self._stream.isatty()
        self._prompts: tuple[str, ...] = ()
        self._dots = 1
        self._width = 0
        self._lock = Lock()

    def set_waiting(self, *prompts: str) -> None:
        with self._lock:
            if prompts == self._prompts:
                return
            self._clear_line()
            self._prompts = prompts
            self._dots = 1
            if prompts:
                if self._interactive:
                    self._draw_line()
                else:
                    print(self._text(3), file=self._stream, flush=True)

    def message(self, text: str) -> None:
        with self._lock:
            self._clear_line()
            print(text, file=self._stream, flush=True)
            if self._interactive and self._prompts:
                self._draw_line()

    def _text(self, dots: int) -> str:
        return " · ".join(prompt + "." * dots for prompt in self._prompts)

    def _clear_line(self) -> None:
        if self._width:
            self._stream.write("\r" + " " * self._width + "\r")
            self._stream.flush()
            self._width = 0

    def _draw_line(self) -> None:
        text = self._text(self._dots)
        width = sum(2 if east_asian_width(char) in ("W", "F") else 1 for char in text)
        self._stream.write("\r" + text + " " * max(0, self._width - width))
        self._stream.flush()
        self._width = max(width, self._width)

    async def _animate(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            with self._lock:
                if self._prompts:
                    self._dots = self._dots % 3 + 1
                    self._draw_line()

    @asynccontextmanager
    async def active(self):
        task = asyncio.create_task(self._animate()) if self._interactive else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            self.set_waiting()


class StatusLogHandler(logging.Handler):
    def __init__(self, status: ConnectionStatus):
        super().__init__()
        self.status = status

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.status.message(self.format(record))
        except Exception:
            self.handleError(record)

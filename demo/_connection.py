import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from http import HTTPStatus

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from t2tpacker.packet import MAX_MESSAGE_SIZE
from t2tpacker.terminal import (
    EXIT_SHORTCUT_HINT,
    STATUS_HEADER,
    TERMINAL_PEER_PORT_HEADER,
    TERMINAL_UNAVAILABLE_REASON,
    TERMINAL_UNAVAILABLE_STATUS,
    ConnectionStatus,
)

from ._http import HTTPCollector, open_http


Session = ClientConnection | HTTPCollector | AsyncIterator[bytes]


class TerminalOccupied(Exception):
    def __init__(self, peer_port: int):
        super().__init__("压缩端已有终端连接")
        self.peer_port = peer_port


def occupied_peer_port(error: InvalidStatus | httpx.HTTPStatusError) -> int | None:
    response = error.response
    if response.status_code != HTTPStatus.SERVICE_UNAVAILABLE:
        return None
    if isinstance(error, InvalidStatus):
        values = error.response.headers.get_all(TERMINAL_PEER_PORT_HEADER)
    else:
        values = error.response.headers.get_list(TERMINAL_PEER_PORT_HEADER)
    if len(values) == 1:
        (value,) = values
        if 1 <= len(value) <= 5 and value.isascii() and value.isdecimal():
            port = int(value)
            if 1 <= port <= 65535:
                return port
    return None


def terminal_unavailable(error: InvalidStatus | httpx.HTTPStatusError) -> bool:
    response = error.response
    if response.status_code != HTTPStatus.SERVICE_UNAVAILABLE:
        return False
    if isinstance(error, InvalidStatus):
        return (
            error.response.headers.get_all(STATUS_HEADER) == [TERMINAL_UNAVAILABLE_STATUS]
            or error.response.body == (TERMINAL_UNAVAILABLE_REASON + "\n").encode()
        )
    return error.response.headers.get(STATUS_HEADER) == TERMINAL_UNAVAILABLE_STATUS


@asynccontextmanager
async def open_session(url: str, protocol: str, max_size: int, receiver: bool):
    if protocol == "websocket":
        async with connect(
            url, compression=None, proxy=None, max_size=max_size,
            open_timeout=3, close_timeout=2,
        ) as socket:
            yield socket
    else:
        async with open_http(url, protocol, receiver=receiver, max_size=max_size) as session:
            yield session


async def connect_to_compressor(
    url: str,
    session: Callable[[Session], Awaitable[bool]],
    *,
    max_size: int = MAX_MESSAGE_SIZE,
    protocol: str = "websocket",
    receiver: bool = False,
    offer_replacement: bool = False,
) -> None:
    status = ConnectionStatus()
    last_error = None
    async with status.active():
        status.message(EXIT_SHORTCUT_HINT)
        status.set_waiting("等待压缩端连接中")
        while True:
            terminal_missing = False
            try:
                async with open_session(url, protocol, max_size, receiver) as socket:
                    offer_replacement = False
                    status.set_waiting()
                    status.message(f"已连接压缩端 {url} · 协议 {protocol}")
                    last_error = None
                    if await session(socket):
                        return
                error = "压缩端连接已关闭"
                if isinstance(socket, ClientConnection):
                    terminal_missing = socket.close_code == 1013 and socket.close_reason == TERMINAL_UNAVAILABLE_REASON
                    error += f"（{socket.close_code}）"
                    if socket.close_reason:
                        error += f" · {socket.close_reason}"
            except ConnectionClosed as exc:
                terminal_missing = (
                    exc.rcvd is not None and exc.rcvd.code == 1013 and exc.rcvd.reason == TERMINAL_UNAVAILABLE_REASON
                )
                error = f"压缩端连接已关闭 · {exc}"
            except (InvalidStatus, httpx.HTTPStatusError) as exc:
                if receiver and offer_replacement:
                    peer_port = occupied_peer_port(exc)
                    if peer_port is not None:
                        raise TerminalOccupied(peer_port) from exc
                terminal_missing = terminal_unavailable(exc)
                error = f"压缩端连接失败 · {exc}"
            except BrokenPipeError:
                raise
            except (OSError, WebSocketException, httpx.HTTPError) as exc:
                error = f"压缩端连接失败 · {exc}"

            if terminal_missing and not receiver:
                error = "压缩端已启动，请启动使用同一份配置的终端。"
                waiting = "等待终端连接中"
            else:
                waiting = "等待压缩端连接中"
            if error != last_error:
                status.message(error)
                last_error = error
            status.set_waiting(waiting)
            await asyncio.sleep(1)

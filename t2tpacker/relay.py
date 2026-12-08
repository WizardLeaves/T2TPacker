import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from http import HTTPStatus

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed, ConnectionClosedError, ConnectionClosedOK
from websockets.http11 import Request, Response
from websockets.protocol import State

from .codecs import CodecRegistry, RegisteredCodec
from .config import Config, Endpoint
from .packet import MAX_MESSAGE_SIZE, encode_message, packet_sizes


logger = logging.getLogger(__name__)
ConnectionObserver = Callable[[bool, bool], None]


class Relay:
    def __init__(self, codec: RegisteredCodec, observer: ConnectionObserver | None = None):
        self.codec = codec
        self.observer = observer
        self.collectors: set[ServerConnection] = set()
        self.terminal: ServerConnection | None = None
        self.send_lock = asyncio.Lock()

    def notify_connections(self) -> None:
        if self.observer is not None:
            self.observer(bool(self.collectors), self.terminal is not None)

    def require_terminal(self, socket: ServerConnection, _: Request) -> Response | None:
        if self.terminal is None or self.terminal.state is not State.OPEN:
            return socket.respond(HTTPStatus.SERVICE_UNAVAILABLE, "terminal unavailable\n")
        return None

    def require_free_slot(self, socket: ServerConnection, _: Request) -> Response | None:
        if self.terminal is not None:
            return socket.respond(HTTPStatus.SERVICE_UNAVAILABLE, "terminal already connected\n")
        return None

    async def accept_terminal(self, socket: ServerConnection) -> None:
        if self.terminal is not None:
            logger.warning("已有终端连接，拒绝新连接 %s", socket.remote_address)
            await socket.close(code=1013, reason="terminal already connected")
            return

        self.terminal = socket
        self.notify_connections()
        logger.info("终端已连接 %s", socket.remote_address)
        try:
            await socket.recv()
            logger.warning("终端 %s 发来数据，结束该连接", socket.remote_address)
            await socket.close(code=1008, reason="terminal is receive-only")
        except ConnectionClosedError as exc:
            logger.warning("终端连接异常 %s · %s", socket.remote_address, exc)
        except ConnectionClosedOK:
            pass
        finally:
            self.terminal = None
            self.notify_connections()
            logger.info("终端已断开 %s", socket.remote_address)
            await asyncio.gather(*(
                collector.close(code=1013, reason="terminal unavailable")
                for collector in self.collectors
            ))

    async def accept_collector(self, socket: ServerConnection) -> None:
        if self.terminal is None:
            await socket.close(code=1013, reason="terminal unavailable")
            return

        self.collectors.add(socket)
        self.notify_connections()
        logger.info("采集端已连接 %s", socket.remote_address)
        try:
            async for message in socket:
                async with self.send_lock:
                    if await self.forward(socket, message):
                        continue

                await socket.close(code=1013, reason="terminal unavailable")
                return
        except ConnectionClosedError as exc:
            logger.warning("采集端连接异常 %s · %s", socket.remote_address, exc)
        except Exception:
            logger.exception("处理采集端 %s 的消息失败", socket.remote_address)
            await socket.close(code=1011, reason="message processing failed")
        finally:
            self.collectors.remove(socket)
            self.notify_connections()
            logger.info("采集端已断开 %s", socket.remote_address)

    async def forward(self, source: ServerConnection, message: str | bytes) -> bool:
        terminal = self.terminal
        if terminal is None:
            logger.warning("终端不可用，结束采集端连接 %s", source.remote_address)
            return False

        if self.codec.compress_in_thread:
            packet = await asyncio.to_thread(encode_message, message, self.codec)
        else:
            packet = encode_message(message, self.codec)

        try:
            await terminal.send(packet)
        except ConnectionClosed as exc:
            logger.warning(
                "转发失败 · 采集端 %s · 终端 %s · %s",
                source.remote_address, terminal.remote_address, exc,
            )
            return False

        raw_size, payload_size = packet_sizes(packet)
        logger.info(
            "转发 %s · 原始 %d B · 载荷 %d B · 终端消息 %d B",
            self.codec.name, raw_size, payload_size, len(packet),
        )
        return True


@asynccontextmanager
async def listen_endpoint(
    label: str, endpoint: Endpoint, handler: Callable[[ServerConnection], Awaitable[None]],
    max_size: int, process_request: Callable[[ServerConnection, Request], Response | None],
):
    try:
        server = await serve(
            handler, endpoint.host, endpoint.port, compression=None, max_size=max_size, max_queue=4,
            process_request=process_request, open_timeout=3, close_timeout=2,
        )
    except OSError as exc:
        raise OSError(f"{label}监听 {endpoint.url} 失败 · {exc}") from exc

    try:
        yield server
    finally:
        server.close()
        await server.wait_closed()


@asynccontextmanager
async def listen(
    config: Config, registry: CodecRegistry | None = None, *,
    observer: ConnectionObserver | None = None,
):
    registry = registry if registry is not None else config.build_registry()
    relay = Relay(registry.by_name(config.algorithm), observer)
    async with listen_endpoint(
        "采集端", config.collector, relay.accept_collector, MAX_MESSAGE_SIZE, relay.require_terminal,
    ) as collector, listen_endpoint(
        "终端", config.terminal, relay.accept_terminal, 1024, relay.require_free_slot,
    ) as terminal:
        logger.info("压缩端监听采集端 %s", config.collector.url)
        logger.info("压缩端监听终端 %s · 算法 %s", config.terminal.url, relay.codec.name)
        relay.notify_connections()
        try:
            yield
        finally:
            collector.close()
            terminal.close()

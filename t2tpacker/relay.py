import asyncio
import errno
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from http import HTTPStatus

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed, ConnectionClosedError, ConnectionClosedOK
from websockets.http11 import Request, Response
from websockets.protocol import State

from .codecs import CodecRegistry, RegisteredCodec
from .config import Config, Endpoint
from .http_transport import listen_http
from .packet import MAX_MESSAGE_SIZE, encode_message, packet_sizes
from .terminal import (
    STATUS_HEADER,
    TERMINAL_PEER_PORT_HEADER,
    TERMINAL_UNAVAILABLE_REASON,
    TERMINAL_UNAVAILABLE_STATUS,
    loopback_peer_port,
)


logger = logging.getLogger(__name__)
ConnectionObserver = Callable[[bool, bool], None]
ADDRESS_IN_USE = (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE))


class PortConflict(OSError):
    def __init__(self, endpoint: Endpoint):
        self.endpoint = endpoint
        super().__init__(f"压缩端无法启动 · 监听端口 {endpoint.bind} 已被占用")


@dataclass(frozen=True)
class TerminalPeer:
    address: object
    send: Callable[[bytes], Awaitable[None]]
    is_open: Callable[[], bool]


class Relay:
    def __init__(self, codec: RegisteredCodec, observer: ConnectionObserver | None = None):
        self.codec = codec
        self.observer = observer
        self.collectors: set[ServerConnection] = set()
        self.http_requests = 0
        self.terminal: TerminalPeer | None = None
        self.send_lock = asyncio.Lock()

    def notify_connections(self) -> None:
        if self.observer is not None:
            self.observer(bool(self.collectors or self.http_requests), self.terminal_ready())

    def terminal_ready(self) -> bool:
        return self.terminal is not None and self.terminal.is_open()

    def attach_terminal(
        self, address: object, send: Callable[[bytes], Awaitable[None]], is_open: Callable[[], bool],
    ) -> TerminalPeer | None:
        if self.terminal is not None:
            return None
        terminal = TerminalPeer(address, send, is_open)
        self.terminal = terminal
        return terminal

    def terminal_opened(self, terminal: TerminalPeer) -> None:
        self.notify_connections()
        logger.info("终端已连接 %s", terminal.address)

    async def detach_terminal(self, terminal: TerminalPeer) -> None:
        self.terminal = None
        self.notify_connections()
        logger.info("终端已断开 %s", terminal.address)
        await asyncio.gather(*(
            collector.close(code=1013, reason=TERMINAL_UNAVAILABLE_REASON)
            for collector in self.collectors
        ))

    @contextmanager
    def collector_request(self):
        self.http_requests += 1
        self.notify_connections()
        try:
            yield
        finally:
            self.http_requests -= 1
            self.notify_connections()

    def require_terminal(self, socket: ServerConnection, _: Request) -> Response | None:
        if not self.terminal_ready():
            response = socket.respond(HTTPStatus.SERVICE_UNAVAILABLE, TERMINAL_UNAVAILABLE_REASON + "\n")
            response.headers[STATUS_HEADER] = TERMINAL_UNAVAILABLE_STATUS
            return response
        return None

    def require_free_slot(self, socket: ServerConnection, _: Request) -> Response | None:
        if self.terminal is not None:
            response = socket.respond(HTTPStatus.SERVICE_UNAVAILABLE, "terminal already connected\n")
            peer_port = self.occupied_terminal_port(socket.remote_address)
            if peer_port is not None:
                response.headers[TERMINAL_PEER_PORT_HEADER] = str(peer_port)
            return response
        return None

    def occupied_terminal_port(self, requester: object) -> int | None:
        if self.terminal is None or loopback_peer_port(requester) is None:
            return None
        return loopback_peer_port(self.terminal.address)

    async def accept_terminal(self, socket: ServerConnection) -> None:
        terminal = self.attach_terminal(socket.remote_address, socket.send, lambda: socket.state is State.OPEN)
        if terminal is None:
            logger.warning("已有终端连接，拒绝新连接 %s", socket.remote_address)
            await socket.close(code=1013, reason="terminal already connected")
            return

        self.terminal_opened(terminal)
        try:
            await socket.recv()
            logger.warning("终端 %s 发来数据，结束该连接", socket.remote_address)
            await socket.close(code=1008, reason="terminal is receive-only")
        except ConnectionClosedError as exc:
            logger.warning("终端连接异常 %s · %s", socket.remote_address, exc)
        except ConnectionClosedOK:
            pass
        finally:
            await self.detach_terminal(terminal)

    async def accept_collector(self, socket: ServerConnection) -> None:
        if not self.terminal_ready():
            await socket.close(code=1013, reason=TERMINAL_UNAVAILABLE_REASON)
            return

        self.collectors.add(socket)
        self.notify_connections()
        logger.info("采集端已连接 %s", socket.remote_address)
        try:
            async for message in socket:
                if await self.forward(socket.remote_address, message):
                    continue

                await socket.close(code=1013, reason=TERMINAL_UNAVAILABLE_REASON)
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

    async def forward(self, source: object, message: str | bytes) -> bool:
        async with self.send_lock:
            terminal = self.terminal
            if terminal is None or not terminal.is_open():
                logger.warning("终端不可用，未转发采集端 %s 的消息", source)
                return False

            if self.codec.compress_in_thread:
                packet = await asyncio.to_thread(encode_message, message, self.codec)
            else:
                packet = encode_message(message, self.codec)

            try:
                await terminal.send(packet)
            except (ConnectionClosed, OSError) as exc:
                logger.warning("转发失败 · 采集端 %s · 终端 %s · %s", source, terminal.address, exc)
                return False

        raw_size, payload_size = packet_sizes(packet)
        logger.info(
            "转发 %s · 原始 %d B · 载荷 %d B · 终端消息 %d B",
            self.codec.name, raw_size, payload_size, len(packet),
        )
        return True


@asynccontextmanager
async def listen_endpoint(
    endpoint: Endpoint, handler: Callable[[ServerConnection], Awaitable[None]],
    max_size: int, process_request: Callable[[ServerConnection, Request], Response | None],
):
    server = await serve(
        handler, endpoint.host, endpoint.port, compression=None, max_size=max_size, max_queue=4,
        process_request=process_request, open_timeout=3, close_timeout=2,
    )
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
    shutdown = asyncio.Event()
    websocket_servers = []
    http_tasks = []
    endpoints = (
        ("采集端", config.collector, relay.accept_collector, MAX_MESSAGE_SIZE, relay.require_terminal),
        ("终端", config.terminal, relay.accept_terminal, 1024, relay.require_free_slot),
    )
    async with AsyncExitStack() as stack:
        for label, endpoint, handler, max_size, gate in endpoints:
            try:
                if endpoint.protocol == "websocket":
                    server = await stack.enter_async_context(listen_endpoint(endpoint, handler, max_size, gate))
                    websocket_servers.append(server)
                else:
                    context = listen_http(endpoint, relay, shutdown, collector=label == "采集端")
                    http_tasks.append(await stack.enter_async_context(context))
            except OSError as exc:
                if exc.errno in ADDRESS_IN_USE:
                    raise PortConflict(endpoint) from exc
                raise OSError(f"压缩端无法监听 {endpoint.url}（{label}入口） · {exc.strerror or exc}") from exc

        logger.info("压缩端监听采集端 %s · 协议 %s", config.collector.url, config.collector.protocol)
        logger.info(
            "压缩端监听终端 %s · 算法 %s · 协议 %s",
            config.terminal.url, relay.codec.name, config.terminal.protocol,
        )
        relay.notify_connections()
        try:
            yield tuple(http_tasks)
        finally:
            shutdown.set()
            for server in websocket_servers:
                server.close()

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from http import HTTPStatus
from typing import TYPE_CHECKING

from hypercorn.asyncio import serve
from hypercorn.config import Config as HypercornConfig, Sockets
from hypercorn.typing import ASGIReceiveCallable, ASGISendCallable, HTTPScope, Scope

from .config import Endpoint
from .packet import MAX_MESSAGE_SIZE, STREAM_LENGTH
from .terminal import (
    STATUS_HEADER,
    TERMINAL_PEER_PORT_HEADER,
    TERMINAL_UNAVAILABLE_REASON,
    TERMINAL_UNAVAILABLE_STATUS,
)

if TYPE_CHECKING:
    from .relay import Relay


logger = logging.getLogger(__name__)
server_logger = logger.getChild("hypercorn")
server_logger.setLevel(logging.WARNING)
COLLECTOR_PATH = "/data"
TERMINAL_PATH = "/stream"
STREAM_TYPE = b"application/x-t2tp-stream"
STREAM_CHUNK_SIZE = 16 * 1024


async def reply(
    send: ASGISendCallable, status: int, body: bytes = b"", *, extra_headers: tuple[tuple[bytes, bytes], ...] = (),
) -> None:
    headers = [(b"content-type", b"text/plain; charset=utf-8")] if body else []
    headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def reply_terminal_unavailable(send: ASGISendCallable) -> None:
    await reply(
        send, HTTPStatus.SERVICE_UNAVAILABLE, (TERMINAL_UNAVAILABLE_REASON + "\n").encode(),
        extra_headers=((STATUS_HEADER.encode(), TERMINAL_UNAVAILABLE_STATUS.encode()),),
    )


class HTTPRecordStream:
    def __init__(self, send: ASGISendCallable):
        self._send = send
        self._pending: asyncio.Queue[tuple[bytes, asyncio.Future[bool]]] = asyncio.Queue(maxsize=1)
        self.ready = False

    def is_open(self) -> bool:
        return self.ready

    async def send_packet(self, packet: bytes) -> None:
        if not self.ready:
            raise ConnectionError("terminal stream closed")
        receipt = asyncio.get_running_loop().create_future()
        await self._pending.put((packet, receipt))
        if not self.ready or not await receipt:
            raise ConnectionError("terminal stream closed")

    async def pump(self) -> None:
        while True:
            packet, receipt = await self._pending.get()
            if receipt.cancelled():
                continue
            sent = False
            try:
                frame = STREAM_LENGTH.pack(len(packet)) + packet
                for offset in range(0, len(frame), STREAM_CHUNK_SIZE):
                    await self._send({
                        "type": "http.response.body",
                        "body": frame[offset:offset + STREAM_CHUNK_SIZE],
                        "more_body": True,
                    })
                sent = True
            finally:
                if not receipt.done():
                    receipt.set_result(sent)

    def close(self) -> None:
        self.ready = False
        while not self._pending.empty():
            _, receipt = self._pending.get_nowait()
            if not receipt.done():
                receipt.set_result(False)


class HTTPTransport:
    def __init__(self, relay: "Relay", collector: bool, protocol: str, shutdown: asyncio.Event):
        self.relay = relay
        self.collector = collector
        self.version = "2" if protocol == "http2" else "1.1"
        self.shutdown = shutdown

    async def __call__(self, scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return

        if scope["http_version"] != self.version:
            await reply(send, HTTPStatus.HTTP_VERSION_NOT_SUPPORTED, f"expected HTTP/{self.version}\n".encode())
            return

        path, method = scope["path"], scope["method"]
        if path != (COLLECTOR_PATH if self.collector else TERMINAL_PATH):
            await reply(send, HTTPStatus.NOT_FOUND)
        elif self.collector and method in ("HEAD", "POST"):
            await self.accept_collector(scope, receive, send)
        elif not self.collector and method == "GET":
            await self.accept_terminal(scope, receive, send)
        else:
            allow = b"HEAD, POST" if self.collector else b"GET"
            await send({"type": "http.response.start", "status": 405, "headers": [(b"allow", allow)]})
            await send({"type": "http.response.body", "body": b""})

    async def accept_collector(self, scope: HTTPScope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        if not self.relay.terminal_ready():
            await reply_terminal_unavailable(send)
            return
        if scope["method"] == "HEAD":
            await reply(send, HTTPStatus.NO_CONTENT)
            return

        with self.relay.collector_request():
            body = bytearray()
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    return
                chunk = event.get("body", b"")
                if len(body) + len(chunk) > MAX_MESSAGE_SIZE:
                    await reply(send, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"record exceeds 1 MiB\n")
                    return
                body.extend(chunk)
                if not event.get("more_body", False):
                    break

            content_type = dict(scope["headers"]).get(b"content-type", b"").lower()
            try:
                message = body.decode("utf-8") if content_type.startswith(b"text/") else bytes(body)
            except UnicodeDecodeError:
                await reply(send, HTTPStatus.BAD_REQUEST, b"text must be UTF-8\n")
                return

            try:
                forwarded = await self.relay.forward(scope.get("client"), message)
            except Exception:
                logger.exception("处理 HTTP 采集端 %s 的消息失败", scope.get("client"))
                await reply(send, HTTPStatus.INTERNAL_SERVER_ERROR, b"message processing failed\n")
                return

            if forwarded:
                await reply(send, HTTPStatus.NO_CONTENT)
            else:
                await reply_terminal_unavailable(send)

    async def accept_terminal(self, scope: HTTPScope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        stream = HTTPRecordStream(send)
        terminal = self.relay.attach_terminal(scope.get("client"), stream.send_packet, stream.is_open)
        if terminal is None:
            peer_port = self.relay.occupied_terminal_port(scope.get("client"))
            headers = ((TERMINAL_PEER_PORT_HEADER.encode(), str(peer_port).encode()),) if peer_port is not None else ()
            await reply(send, HTTPStatus.SERVICE_UNAVAILABLE, b"terminal already connected\n", extra_headers=headers)
            return

        async def wait_for_disconnect() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        try:
            await send({
                "type": "http.response.start", "status": HTTPStatus.OK,
                "headers": [(b"content-type", STREAM_TYPE), (b"cache-control", b"no-store")],
            })
            stream.ready = True
            self.relay.terminal_opened(terminal)
            disconnect = asyncio.create_task(wait_for_disconnect())
            stop = asyncio.create_task(self.shutdown.wait())
            pump = asyncio.create_task(stream.pump())
            tasks = (disconnect, stop, pump)
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                stream.close()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

            if self.shutdown.is_set() and disconnect not in done:
                async with asyncio.timeout(1):
                    await send({"type": "http.response.body", "body": b""})
        except OSError:
            pass
        finally:
            await self.relay.detach_terminal(terminal)


class BoundConfig(HypercornConfig):
    def __init__(self, address: str):
        super().__init__()
        self.bind = [address]
        self.errorlog = server_logger
        self.graceful_timeout = 2.0
        self.bound = asyncio.Event()

    def create_sockets(self) -> Sockets:
        sockets = super().create_sockets()
        self.bound.set()
        return sockets


@asynccontextmanager
async def listen_http(endpoint: Endpoint, relay: "Relay", shutdown: asyncio.Event, *, collector: bool):
    config = BoundConfig(endpoint.bind)
    transport = HTTPTransport(relay, collector, endpoint.protocol, shutdown)
    worker = asyncio.create_task(serve(transport, config, shutdown_trigger=shutdown.wait, mode="asgi"))
    bound = asyncio.create_task(config.bound.wait())
    try:
        await asyncio.wait((bound, worker), return_when=asyncio.FIRST_COMPLETED)
        if worker.done():
            worker.result()
            raise OSError("HTTP listener stopped before startup")
        yield worker
    finally:
        shutdown.set()
        bound.cancel()
        with suppress(asyncio.CancelledError):
            await bound
        await asyncio.gather(worker, return_exceptions=True)

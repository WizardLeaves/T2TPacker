import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed, ConnectionClosedError, ConnectionClosedOK

from .config import Config, Endpoint
from .packet import Algorithm, HEADER, MAX_MESSAGE_SIZE, encode_message


logger = logging.getLogger(__name__)


class Relay:
    def __init__(self, config: Config):
        self.config = config
        self.downstream: ServerConnection | None = None
        self.send_lock = asyncio.Lock()

    async def accept_downstream(self, socket: ServerConnection) -> None:
        if self.downstream is not None:
            logger.warning("已有下游连接，拒绝新连接 %s", socket.remote_address)
            await socket.close(code=1013, reason="downstream already connected")
            return

        self.downstream = socket
        logger.info("下游已连接 %s", socket.remote_address)
        try:
            await socket.recv()
            logger.warning("下游 %s 发来数据，结束该连接", socket.remote_address)
            await socket.close(code=1008, reason="downstream is receive-only")
        except ConnectionClosedError as exc:
            logger.warning("下游连接异常 %s · %s", socket.remote_address, exc)
        except ConnectionClosedOK:
            pass
        finally:
            self.downstream = None
            logger.info("下游已断开 %s", socket.remote_address)

    async def accept_upstream(self, socket: ServerConnection) -> None:
        try:
            async for message in socket:
                async with self.send_lock:
                    if await self.forward(socket, message):
                        continue

                await socket.close(code=1013, reason="downstream unavailable")
                return
        except ConnectionClosedError as exc:
            logger.warning("上游连接异常 %s · %s", socket.remote_address, exc)
        except Exception:
            logger.exception("处理上游 %s 的消息失败", socket.remote_address)
            await socket.close(code=1011, reason="message processing failed")

    async def forward(self, source: ServerConnection, message: str | bytes) -> bool:
        downstream = self.downstream
        if downstream is None:
            logger.warning("下游不可用，结束上游连接 %s", source.remote_address)
            return False

        config = self.config
        if config.algorithm is Algorithm.GZIP:
            packet = await asyncio.to_thread(
                encode_message, message, config.algorithm, config.gzip_level
            )
        else:
            packet = encode_message(message, config.algorithm, config.gzip_level)

        try:
            await downstream.send(packet)
        except ConnectionClosed as exc:
            logger.warning(
                "转发失败 · 上游 %s · 下游 %s · %s",
                source.remote_address, downstream.remote_address, exc,
            )
            return False

        raw_size = HEADER.unpack_from(packet)[-1]
        logger.info(
            "转发 %s · 原始 %d B · 载荷 %d B · 下游消息 %d B",
            config.algorithm.name.lower(), raw_size,
            len(packet) - HEADER.size, len(packet),
        )
        return True


@asynccontextmanager
async def listen_endpoint(
    label: str, endpoint: Endpoint, handler: Callable[[ServerConnection], Awaitable[None]],
    max_size: int,
):
    try:
        server = await serve(
            handler, endpoint.host, endpoint.port, compression=None, max_size=max_size, max_queue=4,
        )
    except OSError as exc:
        raise OSError(f"{label}监听 {endpoint.url} 失败 · {exc}") from exc

    try:
        yield server
    finally:
        server.close()
        await server.wait_closed()


@asynccontextmanager
async def listen(config: Config):
    relay = Relay(config)
    async with listen_endpoint(
        "上游", config.upstream, relay.accept_upstream, MAX_MESSAGE_SIZE,
    ) as upstream, listen_endpoint(
        "下游", config.downstream, relay.accept_downstream, 1024,
    ) as downstream:
        logger.info("上游监听 %s", config.upstream.url)
        logger.info("下游监听 %s · 算法 %s", config.downstream.url, config.algorithm.name.lower())
        try:
            yield
        finally:
            upstream.close()
            downstream.close()

import asyncio
from collections.abc import Awaitable, Callable

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from t2tpacker.packet import MAX_MESSAGE_SIZE
from t2tpacker.terminal import ConnectionStatus


async def connect_to_compressor(
    url: str,
    session: Callable[[ClientConnection], Awaitable[bool]],
    *,
    max_size: int = MAX_MESSAGE_SIZE,
) -> None:
    status = ConnectionStatus()
    last_error = None
    async with status.active():
        status.message("按 Ctrl+C 退出")
        status.set_waiting("等待压缩端连接中")
        while True:
            try:
                async with connect(
                    url, compression=None, proxy=None, max_size=max_size,
                    open_timeout=3, close_timeout=2,
                ) as socket:
                    status.set_waiting()
                    status.message(f"已连接压缩端 {url}")
                    last_error = None
                    if await session(socket):
                        return
                error = f"压缩端连接已关闭（{socket.close_code}）"
                if socket.close_reason:
                    error += f" · {socket.close_reason}"
            except ConnectionClosed as exc:
                error = f"压缩端连接已关闭 · {exc}"
            except BrokenPipeError:
                raise
            except (OSError, WebSocketException) as exc:
                error = f"压缩端连接失败 · {exc}"

            if error != last_error:
                status.message(error)
                last_error = error
            status.set_waiting("等待压缩端连接中")
            await asyncio.sleep(1)

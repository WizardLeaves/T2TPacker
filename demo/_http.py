import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus

import httpx

from t2tpacker.http_transport import COLLECTOR_PATH, STREAM_TYPE, TERMINAL_PATH
from t2tpacker.packet import HEADER, STREAM_LENGTH


def check_response(response: httpx.Response, expected_version: str, status: HTTPStatus) -> None:
    if response.http_version != expected_version:
        raise httpx.RemoteProtocolError(f"需要 {expected_version}，压缩端返回了 {response.http_version}")
    response.raise_for_status()
    if response.status_code != status:
        raise httpx.RemoteProtocolError(f"压缩端返回 HTTP {response.status_code} {response.reason_phrase}")


class HTTPCollector:
    def __init__(self, client: httpx.AsyncClient, url: str, version: str):
        self.client = client
        self.url = url
        self.version = version

    async def send(self, data: str | bytes) -> None:
        text = isinstance(data, str)
        response = await self.client.post(
            self.url,
            content=data.encode("utf-8") if text else data,
            headers={"content-type": "text/plain; charset=utf-8" if text else "application/octet-stream"},
        )
        check_response(response, self.version, HTTPStatus.NO_CONTENT)


async def read_packets(chunks: AsyncIterator[bytes], max_size: int) -> AsyncIterator[bytes]:
    buffer = bytearray()
    async for chunk in chunks:
        buffer.extend(chunk)
        while len(buffer) >= STREAM_LENGTH.size:
            (size,) = STREAM_LENGTH.unpack_from(buffer)
            if not HEADER.size <= size <= max_size:
                raise httpx.RemoteProtocolError(f"HTTP 流中的 T2TP 数据包长度无效（{size} 字节）")
            end = STREAM_LENGTH.size + size
            if len(buffer) < end:
                break
            packet = bytes(buffer[STREAM_LENGTH.size:end])
            del buffer[:end]
            yield packet

    if buffer:
        raise httpx.RemoteProtocolError("HTTP 流在一个 T2TP 数据包传输完成前中断")


@asynccontextmanager
async def open_http(url: str, protocol: str, *, receiver: bool, max_size: int):
    http2 = protocol == "http2"
    version = "HTTP/2" if http2 else "HTTP/1.1"
    async with httpx.AsyncClient(
        http1=not http2, http2=http2, trust_env=False, timeout=httpx.Timeout(3, read=None),
    ) as client:
        if not receiver:
            collector_url = url + COLLECTOR_PATH
            async with asyncio.timeout(3):
                ready = await client.head(collector_url)
            check_response(ready, version, HTTPStatus.NO_CONTENT)
            yield HTTPCollector(client, collector_url, version)
            return

        request = client.build_request("GET", url + TERMINAL_PATH)
        async with asyncio.timeout(3):
            response = await client.send(request, stream=True)
        try:
            check_response(response, version, HTTPStatus.OK)
            if response.headers.get("content-type") != STREAM_TYPE.decode("ascii"):
                raise httpx.RemoteProtocolError("压缩端返回了未知的 HTTP 流类型")
            yield read_packets(response.aiter_raw(), max_size)
        finally:
            await response.aclose()

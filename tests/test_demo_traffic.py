import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from demo._connection import connect_to_compressor
from demo.collector import generate_batch, send_batches
from demo.terminal import receive_batches
from t2tpacker.codecs import CodecRegistry, PluginConfig
from t2tpacker.packet import HEADER, MAX_MESSAGE_SIZE, Algorithm, encode_message
from t2tpacker.terminal import STATUS_HEADER, TERMINAL_UNAVAILABLE_STATUS


class CollectorBatchTests(unittest.TestCase):
    def test_generated_text_fills_one_mib_at_the_packet_byte_limit(self):
        self.assertEqual(len(generate_batch().encode("utf-8")), MAX_MESSAGE_SIZE)
        self.assertEqual(MAX_MESSAGE_SIZE, 1_048_576)

    def test_generated_text_fits_requested_utf8_size(self):
        for size in (1, 2, 3, 4, 17):
            with self.subTest(size=size):
                self.assertEqual(len(generate_batch(size).encode("utf-8")), size)


class DemoTrafficTests(unittest.IsolatedAsyncioTestCase):
    async def test_collector_waits_for_terminal_then_resumes(self):
        websocket_error = InvalidStatus(Response(503, "Service Unavailable", Headers(), b"terminal unavailable\n"))
        request = httpx.Request("HEAD", "http://127.0.0.1:6767/data")
        http_response = httpx.Response(503, headers={STATUS_HEADER: TERMINAL_UNAVAILABLE_STATUS}, request=request)
        http_error = httpx.HTTPStatusError("503 Service Unavailable", request=request, response=http_response)
        unrelated_error = InvalidStatus(Response(503, "Service Unavailable", Headers(), b"other error\n"))

        for failure, waiting_for_terminal in ((websocket_error, True), (http_error, True), (unrelated_error, False)):
            with self.subTest(failure=failure, waiting_for_terminal=waiting_for_terminal):
                socket = object()
                session = AsyncMock(return_value=True)

                @asynccontextmanager
                async def connection(error=None):
                    if error is not None:
                        raise error
                    yield socket

                output = StringIO()
                with (
                    patch("demo._connection.open_session", side_effect=(connection(failure), connection())),
                    patch("demo._connection.asyncio.sleep", new=AsyncMock()),
                    redirect_stderr(output),
                ):
                    await connect_to_compressor("ws://127.0.0.1:6767", session)

                self.assertEqual("等待终端连接中" in output.getvalue(), waiting_for_terminal)
                self.assertEqual("HTTP 503" in output.getvalue(), not waiting_for_terminal)
                session.assert_awaited_once_with(socket)

    async def test_collector_totals_follow_random_batch_sizes(self):
        socket = AsyncMock()

        async def run_session(url, session, *, protocol):
            self.assertEqual(protocol, "websocket")
            self.assertTrue(await session(socket))

        output = StringIO()
        with (
            patch("demo.collector.connect_to_compressor", side_effect=run_session),
            patch("demo.collector.random.randint", side_effect=(1, 4, 7)) as choose,
            redirect_stdout(output),
        ):
            await send_batches("ws://localhost:6767", 0, 3, max_bytes=7)

        self.assertEqual(choose.call_args_list, [call(1, 7)] * 3)
        sizes = [len(args.args[0].encode("utf-8")) for args in socket.send.await_args_list]
        self.assertEqual(sizes, [1, 4, 7])
        self.assertIn("（12 B） · 3 批", output.getvalue())

    async def test_terminal_displays_payload_only_when_requested(self):
        name = "example.zlib.v1"
        registry = CodecRegistry(plugins={name: PluginConfig("algorithm.example:create_codec", {})})
        socket = MagicMock()
        packets = [
            encode_message("采集文字", Algorithm.GZIP),
            encode_message(b"\xff\x00", registry.by_name(name)),
        ]
        socket.__aiter__.return_value = packets
        received = sum(map(len, packets))
        header = 2 * HEADER.size + len(name)

        async def run_session(url, session, *, max_size, protocol, receiver, offer_replacement):
            self.assertEqual(protocol, "websocket")
            self.assertTrue(receiver)
            self.assertFalse(await session(socket))

        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                output = StringIO()
                with (
                    patch("demo.terminal.connect_to_compressor", side_effect=run_session),
                    redirect_stdout(output),
                ):
                    await receive_batches("ws://localhost:7676", registry, show_data=enabled)
                lines = output.getvalue().splitlines()
                self.assertEqual("采集文字" in lines, enabled)
                self.assertEqual("ff 00" in lines, enabled)
                self.assertIn(f"收包总量 0.00 MiB（{received} B）", lines[-2])
                self.assertIn("已复原 0.00 MiB（14 B）", lines[-2])
                self.assertIn(f"编码载荷 0.00 MiB（{received - header} B）", lines[-1])
                self.assertIn(f"T2TP 包头 0.00 MiB（{header} B）", lines[-1])

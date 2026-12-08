import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, call, patch

from demo.collector import generate_batch, send_batches
from demo.terminal import receive_batches
from t2tpacker.codecs import CodecRegistry
from t2tpacker.packet import MAX_MESSAGE_SIZE, Algorithm, encode_message


class CollectorBatchTests(unittest.TestCase):
    def test_generated_text_fills_one_mib_at_the_packet_byte_limit(self):
        self.assertEqual(len(generate_batch().encode("utf-8")), MAX_MESSAGE_SIZE)
        self.assertEqual(MAX_MESSAGE_SIZE, 1_048_576)

    def test_generated_text_fits_requested_utf8_size(self):
        for size in (1, 2, 3, 4, 17):
            with self.subTest(size=size):
                self.assertEqual(len(generate_batch(size).encode("utf-8")), size)


class DemoTrafficTests(unittest.IsolatedAsyncioTestCase):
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
        socket = MagicMock()
        socket.__aiter__.return_value = [
            encode_message("采集文字", Algorithm.GZIP),
            encode_message(b"\xff\x00", Algorithm.GZIP),
        ]

        async def run_session(url, session, *, max_size, protocol, receiver):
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
                    await receive_batches("ws://localhost:7676", CodecRegistry(), show_data=enabled)
                lines = output.getvalue().splitlines()
                self.assertEqual("采集文字" in lines, enabled)
                self.assertEqual("ff 00" in lines, enabled)
                self.assertIn("已复原 0.00 MiB（14 B）", lines[-1])

import errno
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from demo._http import read_packets
from t2tpacker.config import parse_yaml
from t2tpacker.packet import MAX_PACKET_SIZE, STREAM_LENGTH, Algorithm, encode_message
from t2tpacker.relay import Relay, listen


async def chunks(*pieces: bytes):
    for piece in pieces:
        yield piece


class HTTPProtocolConfigTests(unittest.TestCase):
    def test_configures_each_protocol_independently(self):
        config = parse_yaml("collector: {protocol: http}\nterminal: {protocol: http2, host: '::'}\n")
        self.assertEqual(config.collector.url, "http://127.0.0.1:6767")
        self.assertEqual(config.terminal.connect_url, "http://[::1]:7676")
        self.assertEqual(config.terminal.protocol, "http2")
        self.assertEqual(parse_yaml("").collector.protocol, "websocket")

    def test_cannot_share_the_same_listen_address_across_protocols(self):
        with self.assertRaisesRegex(ValueError, "不同的监听地址"):
            parse_yaml("collector: {protocol: http2}\nterminal: {protocol: websocket, port: 6767}\n")


class HTTPFramingTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_parser_handles_split_and_coalesced_frames(self):
        first = encode_message("甲", Algorithm.GZIP)
        second = encode_message(b"\x00\xff", Algorithm.NONE)
        stream = STREAM_LENGTH.pack(len(first)) + first + STREAM_LENGTH.pack(len(second)) + second
        pieces = chunks(stream[:1], stream[1:9], stream[9:])
        self.assertEqual([packet async for packet in read_packets(pieces, MAX_PACKET_SIZE)], [first, second])

    async def test_stream_parser_distinguishes_invalid_length_and_disconnection(self):
        with self.assertRaisesRegex(httpx.RemoteProtocolError, "长度无效"):
            async for _ in read_packets(chunks(STREAM_LENGTH.pack(MAX_PACKET_SIZE + 1)), MAX_PACKET_SIZE):
                self.fail("oversized packet should not be yielded")

        prefix = STREAM_LENGTH.pack(20)
        with self.assertRaisesRegex(httpx.RemoteProtocolError, "传输完成前中断"):
            async for _ in read_packets(chunks(prefix, b"short packet"), MAX_PACKET_SIZE):
                self.fail("truncated packet should not be yielded")


class ListenerStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_port_conflict_is_reported_as_compressor_startup_failure(self):
        for protocol in ("websocket", "http", "http2"):
            config = parse_yaml(f"collector: {{protocol: {protocol}}}\n")
            server = "t2tpacker.relay.serve" if protocol == "websocket" else "t2tpacker.http_transport.serve"
            bind_error = OSError(errno.EADDRINUSE, "address already in use")
            with self.subTest(protocol=protocol), patch(server, side_effect=bind_error):
                with self.assertRaises(OSError) as failure:
                    async with listen(config):
                        self.fail("server should not start when its port is occupied")

                self.assertEqual(str(failure.exception), "压缩端无法启动 · 监听端口 127.0.0.1:6767 已被占用")
                self.assertIs(failure.exception.__cause__, bind_error)

    def test_incumbent_port_is_only_shared_between_loopback_connections(self):
        relay = Relay(parse_yaml("").build_registry().by_name("gzip"))
        local = ("127.0.0.1", 54321)
        remote = ("192.0.2.10", 54322)
        terminal = relay.attach_terminal(local, AsyncMock(), lambda: True)
        self.assertIsNotNone(terminal)
        self.assertEqual(relay.occupied_terminal_port(("127.0.0.1", 54323)), local[1])
        self.assertIsNone(relay.occupied_terminal_port(remote))

        relay = Relay(parse_yaml("").build_registry().by_name("gzip"))
        relay.attach_terminal(remote, AsyncMock(), lambda: True)
        self.assertIsNone(relay.occupied_terminal_port(local))

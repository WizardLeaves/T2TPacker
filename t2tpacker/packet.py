import gzip
import struct
import zlib
from enum import IntEnum


class Algorithm(IntEnum):
    NONE = 0
    GZIP = 1


MAX_MESSAGE_SIZE = 1024 * 1024
HEADER = struct.Struct("!4sBBBI")
MAX_PACKET_SIZE = HEADER.size + 2 * MAX_MESSAGE_SIZE
MAGIC = b"T2TP"
VERSION = 1
BINARY = 0
TEXT = 1


def encode_message(message: str | bytes, algorithm: Algorithm, level: int) -> bytes:
    kind = TEXT if isinstance(message, str) else BINARY
    raw = message.encode("utf-8") if isinstance(message, str) else message
    if len(raw) > MAX_MESSAGE_SIZE:
        raise ValueError("message exceeds the size limit")

    payload = raw
    if algorithm is Algorithm.GZIP:
        payload = gzip.compress(raw, compresslevel=level, mtime=0)

    return HEADER.pack(MAGIC, VERSION, algorithm, kind, len(raw)) + payload


def decode_message(packet: str | bytes) -> str | bytes:
    if not isinstance(packet, bytes) or not HEADER.size <= len(packet) <= MAX_PACKET_SIZE:
        raise ValueError("invalid downstream packet type or size")

    magic, version, algorithm_id, kind, raw_size = HEADER.unpack_from(packet)
    if magic != MAGIC or version != VERSION:
        raise ValueError("unsupported packet format")
    if kind not in (BINARY, TEXT) or raw_size > MAX_MESSAGE_SIZE:
        raise ValueError("invalid original message type or size")

    algorithm = Algorithm(algorithm_id)
    raw = packet[HEADER.size:]
    if algorithm is Algorithm.GZIP:
        decoder = zlib.decompressobj(wbits=31)
        try:
            raw = decoder.decompress(raw, max_length=raw_size + 1)
        except zlib.error as exc:
            raise ValueError("invalid gzip payload") from exc
        if not decoder.eof or decoder.unused_data:
            raise ValueError("expected exactly one complete gzip member")

    if len(raw) != raw_size:
        raise ValueError("decoded size differs from the packet header")

    return raw.decode("utf-8") if kind == TEXT else raw

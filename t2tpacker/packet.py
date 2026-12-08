import struct

from .codecs import MAX_CODEC_NAME_SIZE, Algorithm, CodecRegistry, RegisteredCodec, valid_codec_name


MAX_MESSAGE_SIZE = 1024 * 1024
MAX_PAYLOAD_SIZE = 2 * MAX_MESSAGE_SIZE
HEADER = struct.Struct("!4sBBBI")
MAX_PACKET_SIZE = HEADER.size + MAX_CODEC_NAME_SIZE + MAX_PAYLOAD_SIZE
STREAM_LENGTH = struct.Struct("!I")
MAGIC = b"T2TP"
VERSION = 1
NAMED_VERSION = 2
BINARY = 0
TEXT = 1
DEFAULT_REGISTRY = CodecRegistry()


def encode_message(
    message: str | bytes, algorithm: Algorithm | RegisteredCodec, level: int = 1,
) -> bytes:
    codec = (
        algorithm if isinstance(algorithm, RegisteredCodec)
        else CodecRegistry(gzip_level=level).by_legacy_id(algorithm)
    )
    if isinstance(message, str):
        kind, raw = TEXT, message.encode("utf-8")
    else:
        kind, raw = BINARY, message
    if len(raw) > MAX_MESSAGE_SIZE:
        raise ValueError("message exceeds the size limit")

    try:
        payload = codec.codec.compress(raw)
    except Exception as exc:
        raise ValueError(f"算法 {codec.name!r} 压缩失败 · {exc}") from exc
    if not isinstance(payload, bytes) or len(payload) > MAX_PAYLOAD_SIZE:
        raise ValueError(f"算法 {codec.name!r} 返回了无效的压缩载荷类型或长度")

    if codec.legacy_id is not None:
        return HEADER.pack(MAGIC, VERSION, codec.legacy_id, kind, len(raw)) + payload

    name = codec.name.encode("ascii")
    return HEADER.pack(MAGIC, NAMED_VERSION, len(name), kind, len(raw)) + name + payload


def packet_sizes(packet: bytes) -> tuple[int, int]:
    """Return the original and payload sizes of an already encoded message."""
    _, version, field, _, raw_size = HEADER.unpack_from(packet)
    name_size = field if version == NAMED_VERSION else 0
    return raw_size, len(packet) - HEADER.size - name_size


def decode_message(packet: str | bytes, *, registry: CodecRegistry | None = None) -> str | bytes:
    if not isinstance(packet, bytes) or not HEADER.size <= len(packet) <= MAX_PACKET_SIZE:
        raise ValueError("invalid terminal packet type or size")

    magic, version, field, kind, raw_size = HEADER.unpack_from(packet)
    if magic != MAGIC or version not in (VERSION, NAMED_VERSION):
        raise ValueError("unsupported packet format")
    if kind not in (BINARY, TEXT) or raw_size > MAX_MESSAGE_SIZE:
        raise ValueError("invalid original message type or size")

    registry = registry if registry is not None else DEFAULT_REGISTRY
    payload_start = HEADER.size
    if version == VERSION:
        codec = registry.by_legacy_id(field)
    else:
        payload_start += field
        if not 1 <= field <= MAX_CODEC_NAME_SIZE or payload_start > len(packet):
            raise ValueError("invalid v2 codec name length")
        try:
            name = packet[HEADER.size:payload_start].decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid v2 codec name") from exc
        if not valid_codec_name(name):
            raise ValueError(f"invalid v2 codec name {name!r}")
        codec = registry.by_name(name)
        if codec.legacy_id is not None:
            raise ValueError(f"built-in codec {name!r} requires a v1 packet")

    if len(packet) - payload_start > MAX_PAYLOAD_SIZE:
        raise ValueError("compressed payload exceeds the size limit")
    try:
        raw = codec.codec.decompress(packet[payload_start:], max_output_size=raw_size)
    except Exception as exc:
        raise ValueError(f"算法 {codec.name!r} 解压失败 · {exc}") from exc
    if not isinstance(raw, bytes) or len(raw) != raw_size:
        raise ValueError("decoded type or size differs from the packet header")

    return raw.decode("utf-8") if kind == TEXT else raw

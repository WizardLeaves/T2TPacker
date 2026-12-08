"""Example zlib plugin registered as ``algorithm.example:create_codec``."""

import zlib
from collections.abc import Mapping


class ZlibCodec:
    def __init__(self, level: int):
        self.level = level

    def compress(self, data: bytes) -> bytes:
        # Encode a complete record that can be decoded independently.
        return zlib.compress(data, level=self.level)

    def decompress(self, data: bytes, *, max_output_size: int) -> bytes:
        decoder = zlib.decompressobj()
        # Permit one extra byte to detect an overflow without decoding the full stream.
        raw = decoder.decompress(data, max_length=max_output_size + 1)
        if len(raw) > max_output_size:
            raise ValueError("decoded data exceeds the output limit")
        if not decoder.eof or decoder.unused_data:
            raise ValueError("expected exactly one complete zlib stream")
        return raw


def create_codec(options: Mapping[str, object]) -> ZlibCodec:
    """Validate the YAML options and return an object implementing the codec methods."""
    unknown = options.keys() - {"level"}
    if unknown:
        raise ValueError(f"unsupported zlib options: {', '.join(sorted(unknown))}")
    level = options.get("level", 1)
    if type(level) is not int or not 0 <= level <= 9:
        raise ValueError("zlib level must be an integer from 0 to 9")
    return ZlibCodec(level)


if __name__ == "__main__":
    codec = create_codec({"level": 1})
    source = b"sensor=A,temperature=23.8\n" * 32
    compressed = codec.compress(source)
    if codec.decompress(compressed, max_output_size=len(source)) != source:
        raise SystemExit("Decoded data differs from the input.")
    print(f"Round trip passed ({len(source)} B -> {len(compressed)} B).")

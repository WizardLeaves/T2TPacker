import gzip
import zlib


class GzipCodec:
    def __init__(self, level: int):
        self.level = level

    def compress(self, data: bytes) -> bytes:
        return gzip.compress(data, compresslevel=self.level, mtime=0)

    def decompress(self, data: bytes, *, max_output_size: int) -> bytes:
        decoder = zlib.decompressobj(wbits=31)
        try:
            raw = decoder.decompress(data, max_length=max_output_size + 1)
        except zlib.error as exc:
            raise ValueError("invalid gzip payload") from exc
        if len(raw) > max_output_size:
            raise ValueError("decoded size exceeds the declared size")
        if not decoder.eof or decoder.unused_data:
            raise ValueError("expected exactly one complete gzip member")
        return raw

import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from enum import IntEnum
from importlib import import_module
from inspect import iscoroutinefunction
from typing import Protocol

from algorithm.gzip_codec import GzipCodec


class Algorithm(IntEnum):
    NONE = 0
    GZIP = 1


BUILTIN_NAMES = frozenset(algorithm.name.lower() for algorithm in Algorithm)
MAX_CODEC_NAME_SIZE = 63
CODEC_NAME = re.compile(r"[a-z][a-z0-9._-]*")


def valid_codec_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and 1 <= len(name) <= MAX_CODEC_NAME_SIZE
        and CODEC_NAME.fullmatch(name) is not None
    )


class Codec(Protocol):
    def compress(self, data: bytes) -> bytes: ...

    def decompress(self, data: bytes, *, max_output_size: int) -> bytes: ...


@dataclass(frozen=True)
class PluginConfig:
    factory: str
    options: dict[str, object]


@dataclass(frozen=True)
class RegisteredCodec:
    name: str
    codec: Codec
    legacy_id: Algorithm | None = None
    compress_in_thread: bool = True


class NoneCodec:
    def compress(self, data: bytes) -> bytes:
        return data

    def decompress(self, data: bytes, *, max_output_size: int) -> bytes:
        if len(data) > max_output_size:
            raise ValueError("decoded size exceeds the declared size")
        return data


def load_plugin(name: str, config: PluginConfig) -> RegisteredCodec:
    try:
        module, _, attribute = config.factory.partition(":")
        if not all(part.isidentifier() for part in module.split(".")) or not attribute.isidentifier():
            raise ValueError("expected a factory in module:attribute format")
        factory = getattr(import_module(module), attribute)
        if not callable(factory) or iscoroutinefunction(factory):
            raise ValueError("factory must be a synchronous callable")
        codec = factory(deepcopy(config.options))
        for method in ("compress", "decompress"):
            operation = getattr(codec, method, None)
            if not callable(operation) or iscoroutinefunction(operation):
                raise ValueError(f"codec must define a synchronous {method} method")
    except Exception as exc:
        raise ValueError(f"无法加载压缩插件 {name!r}（{config.factory}）· {exc}") from exc
    return RegisteredCodec(name, codec)


class CodecRegistry:
    def __init__(
        self, gzip_level: int = 1, plugins: Mapping[str, PluginConfig] | None = None,
    ):
        gzip_codec = RegisteredCodec("gzip", GzipCodec(gzip_level), legacy_id=Algorithm.GZIP)
        none_codec = RegisteredCodec(
            "none", NoneCodec(), legacy_id=Algorithm.NONE, compress_in_thread=False,
        )
        self._by_name = {"gzip": gzip_codec, "none": none_codec}
        self._by_id = {Algorithm.GZIP: gzip_codec, Algorithm.NONE: none_codec}

        for name, config in (plugins or {}).items():
            if not valid_codec_name(name):
                raise ValueError(f"无效的压缩插件名称 {name!r}")
            if name in self._by_name:
                raise ValueError(f"压缩算法名称重复 {name!r}")
            self._by_name[name] = load_plugin(name, config)

    @property
    def names(self) -> tuple[str, ...]:
        return "gzip", "none", *sorted(self._by_name.keys() - BUILTIN_NAMES)

    def by_name(self, name: str) -> RegisteredCodec:
        try:
            return self._by_name[name]
        except KeyError:
            raise ValueError(f"未注册的压缩算法 {name!r}") from None

    def by_legacy_id(self, algorithm_id: int) -> RegisteredCodec:
        try:
            return self._by_id[algorithm_id]
        except KeyError:
            raise ValueError(f"未知的 v1 压缩算法编号 {algorithm_id}") from None

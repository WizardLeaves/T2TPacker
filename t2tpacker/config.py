from dataclasses import asdict, dataclass, field
from ipaddress import ip_address
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile

import yaml
from yaml.constructor import ConstructorError

from .codecs import BUILTIN_NAMES, MAX_CODEC_NAME_SIZE, CodecRegistry, PluginConfig, valid_codec_name


DEFAULT_HOST = "127.0.0.1"
DEFAULT_CONFIG_PATH = Path("config.yaml")
DEFAULT_ALGORITHMS_FILENAME = "algorithms.yaml"
SUPPORTED_PROTOCOLS = ("websocket", "http", "http2")


class ConfigLoader(yaml.SafeLoader):
    def __init__(self, stream: str):
        super().__init__(stream)
        self.checked_mappings: set[yaml.MappingNode] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        # Check explicit keys before PyYAML applies overrides from merge keys.
        if node not in self.checked_mappings:
            self.checked_mappings.add(node)
            keys = set()
            for key, _ in node.value:
                if key.tag == "tag:yaml.org,2002:str":
                    if key.value in keys:
                        raise ConstructorError(
                            "while reading configuration", node.start_mark,
                            f"重复的配置键 {key.value!r}", key.start_mark,
                        )
                    keys.add(key.value)
        super().flatten_mapping(node)


@dataclass(frozen=True)
class Endpoint:
    protocol: str
    host: str
    port: int

    @property
    def bind(self) -> str:
        return self.authority(self.host)

    def authority(self, host: str) -> str:
        if ":" in host:
            host = f"[{host}]"
        return f"{host}:{self.port}"

    @property
    def scheme(self) -> str:
        return "ws" if self.protocol == "websocket" else "http"

    @property
    def url(self) -> str:
        return f"{self.scheme}://{self.bind}"

    @property
    def connect_url(self) -> str:
        host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(self.host, self.host)
        return f"{self.scheme}://{self.authority(host)}"


@dataclass(frozen=True)
class Connections:
    collector: Endpoint
    terminal: Endpoint

    @property
    def upstream(self) -> Endpoint:
        return self.collector

    @property
    def downstream(self) -> Endpoint:
        return self.terminal


@dataclass(frozen=True)
class Config(Connections):
    algorithm: str
    gzip_level: int
    plugins: dict[str, PluginConfig] = field(default_factory=dict)

    def build_registry(self) -> CodecRegistry:
        return CodecRegistry(self.gzip_level, self.plugins)


def read_mapping(value: object, name: str, keys: set[str]) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a mapping")
    for key in value.keys() - keys:
        raise ValueError(f"unknown field in {name}: {key!r}")
    return value


def read_host(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是 IPv4 或 IPv6 地址")
    try:
        return str(ip_address(value))
    except ValueError as exc:
        raise ValueError(f"{name} 必须是 IPv4 或 IPv6 地址") from exc


def read_endpoint(value: object, name: str, default_port: int) -> Endpoint:
    values = read_mapping(value, name, {"protocol", "host", "port"})
    protocol = values.get("protocol", "websocket")
    if protocol not in SUPPORTED_PROTOCOLS:
        raise ValueError(f"{name}.protocol 必须是 websocket、http 或 http2")

    host = read_host(values.get("host", DEFAULT_HOST), f"{name}.host")
    port = values.get("port", default_port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f"{name}.port must be an integer from 1 to 65535")
    return Endpoint(protocol, host, port)


def read_role_endpoint(root: dict, name: str, legacy_name: str, default_port: int) -> Endpoint:
    if name in root and legacy_name in root:
        raise ValueError(f"{name} 和 {legacy_name} 指定了同一个端点，请使用 {name}")
    return read_endpoint(root.get(name, root.get(legacy_name, {})), name, default_port)


def default_algorithms_path(config_path: Path) -> Path:
    return config_path.with_name(DEFAULT_ALGORITHMS_FILENAME)


def read_yaml_file(path: Path, *, missing_ok: bool = False) -> object:
    try:
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} · YAML 文件必须使用 UTF-8 编码") from exc
    try:
        values = yaml.load(source, Loader=ConfigLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} · YAML 解析失败 · {exc}") from exc
    return {} if values is None else values


def load_connections(path: Path, *, missing_ok: bool = False) -> Connections:
    values = read_yaml_file(path, missing_ok=missing_ok)
    try:
        return read_connections(read_config_root(values))
    except ValueError as exc:
        raise ValueError(f"{path} · {exc}") from exc


def load_config(
    path: Path, algorithms_path: Path | None = None, *, missing_ok: bool = False,
) -> Config:
    values = read_yaml_file(path, missing_ok=missing_ok)
    try:
        root = read_config_root(values)
        connections = read_connections(root)
    except ValueError as exc:
        raise ValueError(f"{path} · {exc}") from exc

    algorithm_file = algorithms_path if algorithms_path is not None else default_algorithms_path(path)
    if algorithm_file.resolve() == path.resolve():
        raise ValueError("连接配置与算法配置必须使用不同的文件")
    algorithms = read_yaml_file(algorithm_file, missing_ok=algorithms_path is None)
    if algorithms is None:
        algorithm_file = path
    try:
        if algorithms is not None:
            root = read_mapping(algorithms, "algorithms", {"compression"})
        return read_compression(connections, root.get("compression", {}))
    except ValueError as exc:
        raise ValueError(f"{algorithm_file} · {exc}") from exc


def parse_yaml(source: str) -> Config:
    return parse_config(yaml.load(source, Loader=ConfigLoader))


def read_plugins(values: object) -> dict[str, PluginConfig]:
    if not isinstance(values, dict):
        raise ValueError("compression.plugins must be a mapping")

    plugins = {}
    for name, value in values.items():
        if not valid_codec_name(name):
            raise ValueError(
                f"无效的压缩插件名称 {name!r}，须以小写字母开头且最多 {MAX_CODEC_NAME_SIZE} 个 ASCII 字符"
            )
        if name in BUILTIN_NAMES:
            raise ValueError(f"压缩算法名称重复 {name!r}")

        prefix = f"compression.plugins.{name}"
        plugin = read_mapping(value, prefix, {"factory", "options"})
        factory = plugin.get("factory")
        if not isinstance(factory, str) or not factory:
            raise ValueError(f"{prefix}.factory must specify a module:attribute")
        options = plugin.get("options", {})
        if not isinstance(options, dict) or any(not isinstance(key, str) for key in options):
            raise ValueError(f"{prefix}.options must be a mapping with string keys")
        plugins[name] = PluginConfig(factory, options)

    return plugins


def read_config_root(values: object) -> dict:
    return read_mapping({} if values is None else values, "config", {
        "collector", "terminal", "upstream", "downstream", "compression",
    })


def read_connections(root: dict) -> Connections:
    collector = read_role_endpoint(root, "collector", "upstream", 6767)
    terminal = read_role_endpoint(root, "terminal", "downstream", 7676)
    if collector.bind == terminal.bind:
        raise ValueError("采集端和终端必须使用不同的监听地址")
    return Connections(collector, terminal)


def read_compression(connections: Connections, values: object) -> Config:
    compression = read_mapping(values, "compression", {"algorithm", "gzip_level", "plugins"})
    plugins = read_plugins(compression.get("plugins", {}))
    name = compression.get("algorithm", "gzip")
    if not isinstance(name, str) or (name not in BUILTIN_NAMES and name not in plugins):
        raise ValueError(f"compression.algorithm 选中了未注册的压缩算法 {name!r}")
    level = compression.get("gzip_level", 1)
    if type(level) is not int or not 1 <= level <= 9:
        raise ValueError("compression.gzip_level must be an integer from 1 to 9")

    return Config(connections.collector, connections.terminal, name, level, plugins)


def parse_config(values: object) -> Config:
    root = read_config_root(values)
    return read_compression(read_connections(root), root.get("compression", {}))


def save_config(path: Path, config: Connections, *, create: bool) -> None:
    values = {
        "collector": asdict(config.collector),
        "terminal": asdict(config.terminal),
    }
    write_yaml_file(path, values, create=create)


def save_algorithms(path: Path, config: Config, *, create: bool) -> None:
    compression: dict[str, object] = {"algorithm": config.algorithm, "gzip_level": config.gzip_level}
    if config.plugins:
        compression["plugins"] = {
            name: {"factory": plugin.factory, "options": plugin.options}
            for name, plugin in config.plugins.items()
        }
    write_yaml_file(path, {"compression": compression}, create=create)


def write_yaml_file(path: Path, values: dict, *, create: bool) -> None:
    target = path.resolve()
    file = NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, delete=False,
    )
    temporary = Path(file.name)
    try:
        with file:
            yaml.safe_dump(values, file, sort_keys=False)
        if create:
            if target.exists():
                raise FileExistsError(f"配置已由另一进程创建：{path}")
        else:
            temporary.chmod(S_IMODE(target.stat().st_mode))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)

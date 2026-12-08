from dataclasses import asdict, dataclass
from ipaddress import ip_address
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile

import yaml

from .packet import Algorithm


DEFAULT_HOST = "127.0.0.1"


@dataclass(frozen=True)
class Endpoint:
    protocol: str
    host: str
    port: int

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"ws://{host}:{self.port}"

    @property
    def connect_url(self) -> str:
        if self.host == "0.0.0.0":
            return f"ws://127.0.0.1:{self.port}"
        if self.host == "::":
            return f"ws://[::1]:{self.port}"
        return self.url


@dataclass(frozen=True)
class Config:
    upstream: Endpoint
    downstream: Endpoint
    algorithm: Algorithm
    gzip_level: int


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
    if protocol != "websocket":
        raise ValueError(f"{name}.protocol must be websocket")

    host = read_host(values.get("host", DEFAULT_HOST), f"{name}.host")
    port = values.get("port", default_port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f"{name}.port must be an integer from 1 to 65535")
    return Endpoint(protocol, host, port)


def load_config(path: Path) -> Config:
    with path.open(encoding="utf-8") as file:
        return parse_config(yaml.safe_load(file))


def parse_config(values: object) -> Config:
    root = read_mapping({} if values is None else values, "config", {
        "upstream", "downstream", "compression",
    })
    upstream = read_endpoint(root.get("upstream", {}), "upstream", 6767)
    downstream = read_endpoint(root.get("downstream", {}), "downstream", 7676)
    if upstream == downstream:
        raise ValueError("upstream and downstream must use distinct listening addresses")

    compression = read_mapping(root.get("compression", {}), "compression", {
        "algorithm", "gzip_level",
    })
    name = compression.get("algorithm", "gzip")
    if name not in ("gzip", "none"):
        raise ValueError("compression.algorithm must be gzip or none")
    level = compression.get("gzip_level", 1)
    if type(level) is not int or not 1 <= level <= 9:
        raise ValueError("compression.gzip_level must be an integer from 1 to 9")

    return Config(upstream, downstream, Algorithm[name.upper()], level)


def save_config(path: Path, config: Config, *, create: bool) -> None:
    target = path.resolve()
    values = {
        "upstream": asdict(config.upstream),
        "downstream": asdict(config.downstream),
        "compression": {
            "algorithm": config.algorithm.name.lower(),
            "gzip_level": config.gzip_level,
        },
    }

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

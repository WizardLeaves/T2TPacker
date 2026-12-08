from pathlib import Path

from t2tpacker.config import DEFAULT_CONFIG_PATH, Config, Connections, load_config, load_connections


def load_demo_connections(path: Path | None) -> Connections:
    return load_connections(path or DEFAULT_CONFIG_PATH, missing_ok=path is None)


def load_demo_config(path: Path | None, algorithms_path: Path | None = None) -> Config:
    return load_config(path or DEFAULT_CONFIG_PATH, algorithms_path, missing_ok=path is None)

from pathlib import Path

import yaml

from t2tpacker.config import Config, load_config, parse_config


def load_demo_config(path: Path | None) -> Config:
    filename = path if path is not None else Path("config.yaml")
    try:
        return load_config(filename)
    except FileNotFoundError:
        if path is None:
            return parse_config({})
        raise
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"配置 {filename} · {exc}") from exc

import argparse
import asyncio
import logging
from dataclasses import replace
from pathlib import Path

import yaml
from websockets.exceptions import WebSocketException

from .codecs import CodecRegistry
from .config import Config, load_config, parse_config, parse_yaml, read_host, save_config
from .relay import listen
from .terminal import ConnectionStatus, StatusLogHandler


def ask_host(label: str, default: str) -> str:
    while True:
        value = input(f"{label}监听 IP [{default}]：").strip()
        try:
            return read_host(value or default, f"{label}监听 IP")
        except ValueError as exc:
            logging.warning("%s，请重新输入。", exc)


def ask_addresses(config: Config) -> Config:
    while True:
        answer = input(f"是否修改监听 IP（默认 {config.collector.host}）？[y/N] ").strip().lower()
        if answer in ("", "n", "no"):
            return config
        if answer in ("y", "yes"):
            return replace(
                config,
                collector=replace(config.collector, host=ask_host("采集端", config.collector.host)),
                terminal=replace(config.terminal, host=ask_host("终端", config.terminal.host)),
            )
        logging.warning("请输入 y 或 n。")


def ask_algorithm(default: str, registry: CodecRegistry) -> str:
    choices = {str(number): name for number, name in enumerate(registry.names, start=1)}
    print("压缩模式")
    for number, name in choices.items():
        print(f"  {number}. {name}")
    while True:
        answer = input(f"请选择模式编号 [回车使用 {default}]：").strip()
        if not answer:
            return default
        if answer in choices:
            return choices[answer]
        logging.warning("请输入 %s。", " 或 ".join(choices))


def interactive_config(path: Path) -> tuple[Config, CodecRegistry]:
    try:
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        source = None
        config = ask_addresses(parse_config({}))
    else:
        config = parse_yaml(source)

    registry = config.build_registry()
    algorithm = ask_algorithm(config.algorithm, registry)
    if source is not None:
        # Apply the choice to the latest settings in case the YAML was edited at the prompt.
        latest = path.read_text(encoding="utf-8")
        if latest != source:
            config = parse_yaml(latest)
            registry = config.build_registry()
            registry.by_name(algorithm)
        if config.algorithm == algorithm:
            return config, registry

    config = replace(config, algorithm=algorithm)
    try:
        save_config(path, config, create=source is None)
    except OSError as exc:
        raise ValueError(f"无法保存配置 · {exc}") from exc
    logging.info("配置已保存 %s", path)
    return config, registry


async def run(config: Config, registry: CodecRegistry, status: ConnectionStatus) -> None:
    def show_waiting(collector: bool, terminal: bool) -> None:
        connections = ((collector, "等待采集端连接中"), (terminal, "等待终端连接中"))
        status.set_waiting(*(prompt for connected, prompt in connections if not connected))

    last_error = None
    async with status.active():
        status.message("按 Ctrl+C 退出")
        while True:
            try:
                async with listen(config, registry, observer=show_waiting) as http_tasks:
                    if not http_tasks:
                        await asyncio.Future()
                    done, _ = await asyncio.wait(http_tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    raise OSError("HTTP 监听已停止")
            except OSError as exc:
                error = str(exc)
                if error != last_error:
                    logging.warning("%s", error)
                    last_error = error
                status.set_waiting("等待压缩端监听中")
                await asyncio.sleep(1)


def main() -> int:
    parser = argparse.ArgumentParser(description="T2TPacker 压缩端")
    parser.add_argument(
        "command", nargs="?", default="serve", choices=("serve",), help="启动压缩端（默认）",
    )
    parser.add_argument("--config", type=Path, help="YAML 配置路径（默认 config.yaml）")
    parser.add_argument("--non-interactive", action="store_true", help="直接按已有 YAML 启动服务")
    args = parser.parse_args()
    path = args.config if args.config is not None else Path("config.yaml")

    status = ConnectionStatus()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[StatusLogHandler(status)],
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)
    try:
        if not args.non_interactive:
            config, registry = interactive_config(path)
        else:
            config = load_config(path)
            registry = config.build_registry()
    except EOFError:
        parser.error("终端输入已结束。请在终端重试，或用 --non-interactive 读取已有 YAML。")
    except KeyboardInterrupt:
        return 130
    except yaml.YAMLError as exc:
        parser.error(f"YAML 解析失败 {path} · {exc}")
    except (OSError, ValueError) as exc:
        parser.error(f"配置 {path} · {exc}")

    try:
        asyncio.run(run(config, registry, status))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, WebSocketException) as exc:
        logging.error("运行失败 · %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import argparse
import asyncio
import logging
import sys
from dataclasses import replace
from pathlib import Path

from websockets.exceptions import WebSocketException

from .codecs import CodecRegistry
from .config import (
    DEFAULT_CONFIG_PATH,
    Config,
    Connections,
    Endpoint,
    default_algorithms_path,
    load_config,
    read_host,
    save_algorithms,
    save_config,
)
from .port_conflicts import offer_port_release
from .relay import PortConflict, listen
from .terminal import EXIT_SHORTCUT_HINT, ConnectionStatus, StatusLogHandler, exit_on_ctrl_z


def ask_host(label: str, default: str) -> str:
    while True:
        value = input(f"{label}监听 IP [{default}]：").strip()
        try:
            return read_host(value or default, f"{label}监听 IP")
        except ValueError as exc:
            logging.warning("%s，请重新输入。", exc)


def ask_addresses(config: Connections) -> Connections:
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


def interactive_config(path: Path, algorithms_path: Path | None = None) -> tuple[Config, CodecRegistry]:
    first_start = not path.exists()
    config = load_config(path, algorithms_path, missing_ok=first_start)
    addresses = ask_addresses(Connections(config.collector, config.terminal)) if first_start else config
    registry = config.build_registry()
    algorithm = ask_algorithm(config.algorithm, registry)

    # Re-read both files in case they changed while the menu was open.
    create_connections = first_start and not path.exists()
    default_algorithms = default_algorithms_path(path)
    create_algorithms = algorithms_path is None and not default_algorithms.exists()
    latest = load_config(path, algorithms_path, missing_ok=create_connections)
    if latest != config:
        registry = latest.build_registry()
        registry.by_name(algorithm)

    config = replace(latest, algorithm=algorithm)
    if create_connections:
        save_config(path, addresses, create=True)
        logging.info("连接配置已保存 %s", path)
        config = replace(config, collector=addresses.collector, terminal=addresses.terminal)
    if algorithms_path is None and (create_algorithms or algorithm != latest.algorithm):
        save_algorithms(default_algorithms, config, create=create_algorithms)
        logging.info("算法配置已保存 %s", default_algorithms)
    return config, registry


async def run(
    config: Config, registry: CodecRegistry, status: ConnectionStatus, *,
    prompt_for: frozenset[Endpoint] = frozenset(), last_error: str | None = None,
) -> None:
    def show_waiting(collector: bool, terminal: bool) -> None:
        connections = ((collector, "等待采集端连接中"), (terminal, "等待终端连接中"))
        status.set_waiting(*(prompt for connected, prompt in connections if not connected))

    async with status.active():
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
                if isinstance(exc, PortConflict) and exc.endpoint in prompt_for:
                    raise
                status.set_waiting("正在重试启动压缩端")
                await asyncio.sleep(1)


@exit_on_ctrl_z()
def main() -> int:
    parser = argparse.ArgumentParser(description="T2TPacker 压缩端")
    parser.add_argument(
        "command", nargs="?", default="serve", choices=("serve",), help="启动压缩端（默认）",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="连接配置路径（默认 config.yaml）")
    parser.add_argument("--algorithms", type=Path, help="只读算法配置路径（默认读取连接配置同目录的 algorithms.yaml）")
    parser.add_argument("--non-interactive", action="store_true", help="直接按已有 YAML 启动服务")
    args = parser.parse_args()

    status = ConnectionStatus()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[StatusLogHandler(status)],
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)
    try:
        if not args.non_interactive:
            config, registry = interactive_config(args.config, args.algorithms)
        else:
            config = load_config(args.config, args.algorithms)
            registry = config.build_registry()
    except EOFError:
        parser.error("终端输入已结束。请在终端重试，或用 --non-interactive 读取已有 YAML。")
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        parser.error(f"配置错误 · {exc}")

    prompt_for = frozenset()
    if not args.non_interactive and sys.stdin is not None and sys.stdin.isatty():
        prompt_for = frozenset((config.collector, config.terminal))
    last_error = None
    status.message(EXIT_SHORTCUT_HINT)
    try:
        while True:
            try:
                asyncio.run(run(config, registry, status, prompt_for=prompt_for, last_error=last_error))
                return 0
            except PortConflict as exc:
                prompt_for -= {exc.endpoint}
                last_error = str(exc)
                offer_port_release(exc.endpoint)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, WebSocketException) as exc:
        logging.error("运行失败 · %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

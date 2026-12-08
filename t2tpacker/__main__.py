import argparse
import asyncio
import logging
from dataclasses import replace
from pathlib import Path

import yaml
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .config import Config, load_config, parse_config, read_host, save_config
from .packet import Algorithm, MAX_PACKET_SIZE, decode_message
from .relay import listen


def ask_host(label: str, default: str) -> str:
    while True:
        value = input(f"{label}监听 IP [{default}]：").strip()
        try:
            return read_host(value or default, f"{label}监听 IP")
        except ValueError as exc:
            logging.warning("%s，请重新输入。", exc)


def ask_addresses(config: Config) -> Config:
    while True:
        answer = input(f"是否修改监听 IP（默认 {config.upstream.host}）？[y/N] ").strip().lower()
        if answer in ("", "n", "no"):
            return config
        if answer in ("y", "yes"):
            return replace(
                config,
                upstream=replace(config.upstream, host=ask_host("上游", config.upstream.host)),
                downstream=replace(config.downstream, host=ask_host("下游", config.downstream.host)),
            )
        logging.warning("请输入 y 或 n。")


def ask_algorithm(default: Algorithm) -> Algorithm:
    choices = {"1": Algorithm.GZIP, "2": Algorithm.NONE}
    print("压缩模式\n  1. gzip\n  2. none", flush=True)
    while True:
        answer = input(f"请选择模式编号 [回车使用 {default.name.lower()}]：").strip()
        if not answer:
            return default
        if answer in choices:
            return choices[answer]
        logging.warning("请输入 1 或 2。")


def interactive_config(path: Path) -> Config:
    first_run = False
    try:
        config = load_config(path)
    except FileNotFoundError:
        first_run = True
        config = ask_addresses(parse_config({}))

    algorithm = ask_algorithm(config.algorithm)
    if not first_run:
        # Apply the choice to the latest settings in case the YAML was edited at the prompt.
        config = load_config(path)
        if config.algorithm == algorithm:
            return config

    config = replace(config, algorithm=algorithm)
    try:
        save_config(path, config, create=first_run)
    except OSError as exc:
        raise ValueError(f"无法保存配置 · {exc}") from exc
    logging.info("配置已保存 %s", path)
    return config


async def demo(config: Config) -> None:
    samples = [
        '采集设备 A · {"temperature":23.8,"state":"stable"}\n' * 64,
        bytes(range(256)) * 8,
    ]
    async with asyncio.timeout(10):
        async with connect(
            config.downstream.connect_url, compression=None, max_size=MAX_PACKET_SIZE, proxy=None,
        ) as receiver, connect(
            config.upstream.connect_url, compression=None, proxy=None,
        ) as sender:
            for message in samples:
                await sender.send(message)
                packet = await receiver.recv()
                restored = decode_message(packet)
                if restored != message:
                    raise ValueError("演示数据还原不一致")

                if isinstance(restored, str):
                    print(f"下游还原文本 · {restored.splitlines()[0]}", flush=True)
                else:
                    print(f"下游还原二进制 · 前 16 字节 {restored[:16].hex(' ')}", flush=True)

    print("演示完成，2 条消息的类型和内容均一致。", flush=True)


async def run(config: Config, command: str) -> None:
    async with listen(config):
        if command == "demo":
            await demo(config)
        else:
            await asyncio.Future()


def main() -> int:
    parser = argparse.ArgumentParser(description="T2TPacker 实时数据压缩中间件")
    parser.add_argument(
        "command", nargs="?", default="serve", choices=("serve", "demo"),
        help="启动服务（默认）或运行单次演示",
    )
    parser.add_argument("--config", type=Path, help="YAML 配置路径（默认 config.yaml）")
    parser.add_argument("--non-interactive", action="store_true", help="直接按已有 YAML 启动服务")
    args = parser.parse_args()
    path = args.config if args.config is not None else Path("config.yaml")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    try:
        if args.command == "serve" and not args.non_interactive:
            config = interactive_config(path)
        else:
            try:
                config = load_config(path)
            except FileNotFoundError:
                if args.command != "demo" or args.config is not None:
                    raise
                config = parse_config({})
    except EOFError:
        parser.error("终端输入已结束。请在终端重试，或用 --non-interactive 读取已有 YAML。")
    except KeyboardInterrupt:
        return 130
    except yaml.YAMLError as exc:
        parser.error(f"YAML 解析失败 {path} · {exc}")
    except (OSError, ValueError) as exc:
        parser.error(f"配置 {path} · {exc}")

    try:
        asyncio.run(run(config, args.command))
    except KeyboardInterrupt:
        return 130
    except TimeoutError:
        logging.error("终端演示超时")
        return 1
    except (OSError, ValueError, WebSocketException) as exc:
        logging.error("运行失败 · %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

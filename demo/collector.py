import argparse
import asyncio
import math
import random
import sys
from pathlib import Path

from websockets.asyncio.client import ClientConnection
from websockets.exceptions import WebSocketException

from t2tpacker.packet import MAX_MESSAGE_SIZE
from t2tpacker.terminal import exit_on_ctrl_z

from ._config import load_demo_connections
from ._connection import connect_to_compressor
from ._http import HTTPCollector
from ._traffic import TransferReport, format_bytes


CHARACTERS = (
    "天地人山水风雨云星月日东西南北春夏秋冬花草木鸟鱼虫石光夜"
    "江海林田桥路船车村城市钟灯画书窗门声音高低快慢冷热明暗"
)
ASCII_FILL = "abcdefghijklmnopqrstuvwxyz"


def generate_batch(size: int = MAX_MESSAGE_SIZE) -> str:
    # Each Han character takes three UTF-8 bytes. Fill any remaining bytes with ASCII.
    characters, remainder = divmod(size, 3)
    text = "".join(random.choices(CHARACTERS, k=characters))
    return text + "".join(random.choices(ASCII_FILL, k=remainder))


async def send_batches(
    url: str, interval: float, batch_limit: int | None, max_bytes: int = MAX_MESSAGE_SIZE,
    *, protocol: str = "websocket",
) -> None:
    batches = sent_bytes = 0
    report = TransferReport()

    def show_totals(*, force: bool = False) -> None:
        report.show(
            f"采集端 · 已向压缩端发送 {format_bytes(sent_bytes)} · {batches:,} 批",
            force=force,
        )

    async def send_session(socket: ClientConnection | HTTPCollector) -> bool:
        nonlocal batches, sent_bytes
        try:
            while True:
                size = random.randint(1, max_bytes)
                await socket.send(generate_batch(size))
                batches += 1
                sent_bytes += size
                show_totals()
                if batches == batch_limit:
                    return True

                if not interval or isinstance(socket, HTTPCollector):
                    await asyncio.sleep(interval)
                    continue
                try:
                    await asyncio.wait_for(socket.wait_closed(), timeout=interval)
                except TimeoutError:
                    continue
                return False
        finally:
            if batches:
                show_totals(force=True)

    await connect_to_compressor(url, send_session, protocol=protocol)


@exit_on_ctrl_z()
def main() -> int:
    parser = argparse.ArgumentParser(description="T2TPacker 采集端（随机批次大小）")
    parser.add_argument("--config", type=Path, help="连接配置路径（默认 config.yaml）")
    parser.add_argument("--interval", type=float, default=0.0, help="批次间隔秒数（默认连续发送）")
    parser.add_argument("--count", type=int, help="发送批数（默认持续发送）")
    parser.add_argument(
        "--max-bytes", type=int, default=MAX_MESSAGE_SIZE,
        help=f"单批字节上限，实际大小在 1 到上限之间随机取值（默认 {MAX_MESSAGE_SIZE}）",
    )
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval < 0:
        parser.error("--interval 必须是大于或等于 0 的有限秒数")
    if args.count is not None and args.count < 1:
        parser.error("--count 必须是正整数")
    if not 1 <= args.max_bytes <= MAX_MESSAGE_SIZE:
        parser.error(f"--max-bytes 必须在 1 到 {MAX_MESSAGE_SIZE} 之间")

    try:
        config = load_demo_connections(args.config)
        asyncio.run(send_batches(
            config.collector.connect_url, args.interval, args.count, args.max_bytes,
            protocol=config.collector.protocol,
        ))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, WebSocketException) as exc:
        print(f"采集端运行失败 · {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import argparse
import asyncio
import sys
from collections.abc import AsyncIterable
from pathlib import Path

from websockets.exceptions import WebSocketException

from t2tpacker.codecs import CodecRegistry
from t2tpacker.packet import MAX_PACKET_SIZE, decode_message, packet_sizes
from t2tpacker.port_conflicts import find_connected_terminal, offer_process_termination
from t2tpacker.terminal import exit_on_ctrl_z

from ._config import load_demo_config
from ._connection import TerminalOccupied, connect_to_compressor
from ._traffic import TransferReport, format_bytes


async def receive_batches(
    url: str, registry: CodecRegistry, show_data: bool = False, *, protocol: str = "websocket",
    offer_replacement: bool = False,
) -> None:
    received = restored = payload_bytes = 0
    report = TransferReport()

    def show_totals(*, force: bool = False) -> None:
        report.show(
            f"终端 · 收包总量 {format_bytes(received)} · 已复原 {format_bytes(restored)}\n"
            f"　　 · 编码载荷 {format_bytes(payload_bytes)} · T2TP 包头 {format_bytes(received - payload_bytes)}",
            force=force,
        )

    async def receive_session(socket: AsyncIterable[str | bytes]) -> bool:
        nonlocal received, restored, payload_bytes
        try:
            async for packet in socket:
                if not isinstance(packet, bytes):
                    raise ValueError("压缩端消息须为二进制数据包")
                decoded = decode_message(packet, registry=registry)
                raw_size, payload_size = packet_sizes(packet)
                received += len(packet)
                restored += raw_size
                payload_bytes += payload_size
                show_totals()
                if show_data:
                    print(decoded if isinstance(decoded, str) else decoded.hex(" "), flush=True)
        finally:
            if received:
                show_totals(force=True)
        return False

    await connect_to_compressor(
        url, receive_session, max_size=MAX_PACKET_SIZE, protocol=protocol, receiver=True,
        offer_replacement=offer_replacement,
    )


@exit_on_ctrl_z()
def main() -> int:
    parser = argparse.ArgumentParser(description="T2TPacker 终端（接收、复原并统计数据）")
    parser.add_argument("--config", type=Path, help="连接配置路径（默认 config.yaml）")
    parser.add_argument("--algorithms", type=Path, help="算法配置路径（默认读取连接配置同目录的 algorithms.yaml）")
    parser.add_argument(
        "--show-data", action=argparse.BooleanOptionalAction, default=False,
        help="显示复原后的数据（文本原样输出，二进制用十六进制，默认关闭）",
    )
    args = parser.parse_args()

    try:
        config = load_demo_config(args.config, args.algorithms)
        registry = config.build_registry()
        endpoint = config.terminal
        interactive = sys.stdin is not None and sys.stdin.isatty()
        try:
            asyncio.run(receive_batches(
                endpoint.connect_url, registry, args.show_data, protocol=endpoint.protocol,
                offer_replacement=interactive,
            ))
        except TerminalOccupied as exc:
            offer_process_termination(
                f"压缩端 {endpoint.connect_url} 的终端连接",
                lambda: find_connected_terminal(endpoint, exc.peer_port),
                lambda message: print(message, file=sys.stderr, flush=True),
            )
            asyncio.run(receive_batches(endpoint.connect_url, registry, args.show_data, protocol=endpoint.protocol))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, WebSocketException) as exc:
        print(f"终端运行失败 · {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

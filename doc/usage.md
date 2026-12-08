# 使用与设备接入

## 配置和启动

在项目根目录按 [README](../README.md) 安装依赖。省略命令或使用 `serve` 都会进入交互式启动，配置好后持续监听，按 Ctrl+C 退出。

```bash
.venv/bin/python -m t2tpacker
.venv/bin/python -m t2tpacker serve --config local.yaml
```

所选 YAML 不存在时，终端会询问是否修改监听 IP，直接回车让上下游都使用 `127.0.0.1`。选择修改时可分别输入上下游的 IPv4 或 IPv6 地址。每次启动都会询问压缩模式，输入 `1` 选择 `gzip`，输入 `2` 选择 `none`，直接回车沿用当前配置。确认后，首次启动会创建 YAML，之后会在模式变更时写回文件。写回保留配置值，YAML 注释和排版可能变化。

默认配置文件是当前目录的 `config.yaml`。也可以从仓库的 [config.example.yaml](../config.example.yaml) 复制一份再修改。直接编辑 YAML 后，下次启动读取新设置。

```bash
.venv/bin/python -m t2tpacker serve --non-interactive --config config.yaml
.venv/bin/python -m t2tpacker demo --config config.example.yaml
```

`serve --non-interactive` 读取已有 YAML 后直接监听，适合脚本运行。`demo` 启动模拟设备发送两条记录并自动退出。直接运行 `demo` 时，如果当前目录还没有 `config.yaml`，会用内置默认值运行。配置无法读取或写入、监听地址不可用、端口被占用时，终端会立即报错并退出。单个客户端连接发生问题时，服务会报告问题并继续监听。

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `upstream.protocol` / `downstream.protocol` | `websocket` | 首版两端均使用 `ws://`。 |
| `upstream.host` / `downstream.host` | `127.0.0.1` | 绑定的 IPv4 或 IPv6 地址。跨主机接入时，配置中间件所在主机的接口地址。 |
| `upstream.port` / `downstream.port` | `6767` / `7676` | 上游和下游分别监听的 TCP 端口。 |
| `compression.algorithm` | `gzip` | `gzip` 逐条无损压缩，`none` 逐条原样封装。 |
| `compression.gzip_level` | `1` | `1`–`9`，用于 `gzip` 模式。 |

以 `none` 运行时，载荷大小等于原始消息大小。每条下游消息还会带有 11 字节头部。`gzip` 的收益取决于数据内容和大小，短消息或难以压缩的二进制消息可能变大。终端显示的大小以应用层字节计，WebSocket 和 TCP 头部另计。

## 接入流程

1. 启动中间件。两个端口均由中间件监听，设备作为 WebSocket 客户端连接。
2. 下游先连接 `ws://127.0.0.1:7676` 并持续接收。首版允许一个下游连接。
3. 上游连接 `ws://127.0.0.1:6767`，每条 WebSocket 文本或二进制消息对应一条采集记录。单条原始消息上限为 1 MiB，文本按 UTF-8 字节数计算。
4. 下游调用 `decode_message()`，文本恢复为 Python `str`，二进制恢复为 `bytes`。每个上游连接内保持消息顺序。多路上游可并发发送，消息在同一个下游连接交错到达。

下游不可用时，上游发送消息会收到关闭码 `1013`。下游恢复后，上游需重新连接。首版的交付语义是在线转发，慢下游会通过发送过程施加背压。应用级确认、持久化和断线补传见路线图。

### Python 客户端示例

从项目根目录运行下游示例。把 `print()` 换成分析程序的处理函数即可直接接收原始记录。

```python
import asyncio

from websockets.asyncio.client import connect
from t2tpacker.packet import MAX_PACKET_SIZE, decode_message


async def main():
    async with connect(
        "ws://127.0.0.1:7676", compression=None, max_size=MAX_PACKET_SIZE
    ) as socket:
        async for packet in socket:
            print(decode_message(packet), flush=True)


asyncio.run(main())
```

在另一个终端用 `.venv/bin/python` 运行上游示例。实际设备可用采集接口返回的记录替换 `send()` 的参数。

```python
import asyncio

from websockets.asyncio.client import connect


async def main():
    async with connect("ws://127.0.0.1:6767", compression=None) as socket:
        await socket.send('{"device":"A","temperature":23.8}')
        await socket.send(bytes.fromhex("00 01 02 ff"))


asyncio.run(main())
```

## 下游消息格式

一条下游 WebSocket 二进制消息包含一个完整的数据包。整数使用网络字节序（大端）。压缩在应用层逐条执行，两个监听器均禁用了 WebSocket 的 `permessage-deflate`。

| 偏移（字节） | 长度（字节） | 内容 |
| --- | --- | --- |
| 0 | 4 | ASCII `T2TP` |
| 4 | 1 | 版本 `1` |
| 5 | 1 | 算法 `0` 为 `none`，`1` 为 `gzip` |
| 6 | 1 | 消息类型 `0` 为二进制，`1` 为 UTF-8 文本 |
| 7 | 4 | 原始载荷长度 |
| 11 | 剩余字节 | 原始载荷或一个完整的 gzip 数据成员 |

其他语言的下游客户端可读取算法字段来决定是否解压，并用长度字段校验还原结果。

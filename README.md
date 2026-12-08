# T2TPacker

T2TPacker 是 Python 实时数据压缩中间件。上游设备通过 WebSocket 发送采集消息，中间件逐条用 `gzip` 无损压缩或以 `none` 原样封装，下游设备通过另一条 WebSocket 连接接收并还原数据。

| 接口 | 默认监听地址 |
| --- | --- |
| 上游采集设备发送数据 | `ws://127.0.0.1:6767` |
| 下游设备接收数据 | `ws://127.0.0.1:7676` |

## 快速开始

使用 Python 3.11 或更高版本。在项目根目录运行以下命令。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m t2tpacker
```

首次启动时，如果当前目录没有 `config.yaml`，终端会询问是否修改上下游监听 IP。每次启动时选择 `1` 使用 `gzip`，或选择 `2` 使用 `none`。直接回车沿用上次保存的模式，首次默认 `gzip`。选定的模式会写入本地配置。

服务启动后先连接下游，再从上游发送，按 Ctrl+C 停止监听。运行 `.venv/bin/python -m t2tpacker demo` 可发送两条模拟消息并查看下游还原结果。

- [使用与设备接入](doc/usage.md)
- [后续版本路线图](doc/roadmap.md)

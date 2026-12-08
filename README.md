# T2TPacker

![T2TPacker 实时数据压缩中间件，金属鱼正在打包数据](assets/banner.jpg)

T2TPacker 是 Python 实时数据压缩中间件。采集端通过 WebSocket 发送数据，压缩端逐批用 `gzip` 无损压缩或以 `none` 原样封装，终端通过另一条 WebSocket 连接接收并复原数据。

| 接口 | 默认监听地址 |
| --- | --- |
| 采集端发送数据 | `ws://127.0.0.1:6767` |
| 终端接收数据 | `ws://127.0.0.1:7676` |

## 快速开始

使用 Python 3.11 或更高版本。在项目根目录运行以下命令。

### Windows

```bat
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start.bat
```

依赖装好后可以双击 `start.bat` 进入交互式启动。启动器优先使用项目的 `.venv`。如果系统提供 `python` 命令，可用 `python -m venv .venv` 创建虚拟环境。

### macOS 和 Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m t2tpacker
```

### 交互式启动

首次启动时，如果当前目录没有 `config.yaml`，压缩端会询问是否修改采集端和终端的监听 IP。每次启动时选择 `1` 使用 `gzip`，或选择 `2` 使用 `none`。直接回车沿用上次保存的模式，首次默认 `gzip`。选定的模式会写入本地配置。

用另外两个命令行窗口运行 `python -m demo.terminal` 和 `python -m demo.collector`。采集端连续发送随机大小的批次，`--max-bytes` 可设置单批上限，默认 1 MiB。终端显示累计接收量和复原量，添加 `--show-data` 可同时查看复原内容。连接失败或断开时，两端会等待并自动重连。三个进程均可按 Ctrl+C 退出。[三端演示命令](doc/usage.md#三端演示)

- [使用与设备接入](doc/usage.md)
- [编写与接入自定义压缩插件](doc/plugins.md)
- [后续版本路线图](doc/roadmap.md)

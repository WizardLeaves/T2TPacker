# T2TPacker

![T2TPacker 实时数据压缩中间件，金属鱼正在打包数据](assets/banner.jpg)

T2TPacker 是 Python 实时数据压缩中间件。采集端通过 WebSocket 发送数据，压缩端逐批处理并封装，终端通过另一条 WebSocket 连接接收并复原数据。

**可自定义压缩算法**。在 YAML 中登记 Python 插件，压缩端启动时即可在 `gzip`、`none` 和已登记的算法之间选择。[自定义算法接入教程](#接入自定义压缩算法)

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

## 接入自定义压缩算法

### 1. 实现编解码器

在 `algorithm/` 下创建 Python 模块，提供同步工厂函数 `create_codec(options)`。工厂读取 YAML 的 `options`，返回实现以下两个同步方法的对象。[完整 zlib 插件示例](algorithm/example.py)

```python
def compress(self, data: bytes) -> bytes: ...
def decompress(self, data: bytes, *, max_output_size: int) -> bytes: ...
```

每次调用处理一条完整记录。两个方法都返回 `bytes`，解压方法须在解压过程中限制输出大小。压缩端会在启动时导入登记的模块并运行工厂函数，请登记可信代码。

### 2. 在 YAML 中登记并选用算法

以下配置选择仓库自带的 zlib 插件。接入自己的实现时，将 `factory` 改为对应的 `模块路径:工厂函数`。例如 `algorithm/my_codec.py` 对应 `algorithm.my_codec:create_codec`。[可直接运行的示例配置](algorithm/example.yaml)

```yaml
compression:
  algorithm: example.zlib.v1
  plugins:
    example.zlib.v1:
      factory: algorithm.example:create_codec
      options:
        level: 1
```

`compression.algorithm` 决定压缩端启动时使用的算法，也可以在交互菜单中切换。终端按数据包中的算法名称解码，因此要登记同名、兼容的插件，并提供解码需要的选项。修改 YAML 后，重启使用该配置的进程。

### 3. 用三个窗口验证

在项目根目录分别运行以下命令。采集端发送三批模拟数据，终端显示复原内容和累计字节数。Windows 可将 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`。

```bash
# 压缩端
.venv/bin/python -m t2tpacker serve --non-interactive --config algorithm/example.yaml
# 终端
.venv/bin/python -m demo.terminal --config algorithm/example.yaml --show-data
# 采集端
.venv/bin/python -m demo.collector --config algorithm/example.yaml --max-bytes 64 --count 3
```

- [使用与设备接入](doc/usage.md)
- [插件命名、版本兼容与终端解码](doc/plugins.md)
- [后续版本路线图](doc/roadmap.md)

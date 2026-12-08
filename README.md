# T2TPacker

![T2TPacker 实时数据压缩中间件，金属鱼正在打包数据](assets/banner.jpg)

T2TPacker 是 Python 实时数据压缩中间件。采集端发送原始数据，压缩端逐批处理并封装，终端接收并复原数据。采集端和终端可分别选择 WebSocket、HTTP/1.1 或 HTTP/2。[配置连接协议](#选择连接协议)

**可自定义压缩算法**。在 `algorithms.yaml` 中登记 Python 插件，压缩端启动时即可在 `gzip`、`none` 和已登记的算法之间选择。[自定义算法接入教程](#接入自定义压缩算法)

| 接口 | 默认监听地址 |
| --- | --- |
| 采集端发送数据 | `ws://127.0.0.1:6767` |
| 终端接收数据 | `ws://127.0.0.1:7676` |

## 快速开始

使用 Python 3.11 或更高版本。在项目根目录运行以下命令。

### Windows

```bat
pip install -r requirements.txt
.\start.bat
```

依赖装好后可以双击 `start.bat` 进入交互式启动。启动器优先使用项目的 `.venv`。如果系统提供 `python` 命令，可用 `python -m venv .venv` 创建虚拟环境。

### macOS 和 Linux

```bash
python -m pip install -r requirements.txt
python -m t2tpacker
```

### 交互式启动

首次启动时，如果当前目录没有 `config.yaml`，压缩端会询问是否修改采集端和终端的监听 IP。每次启动时选择 `1` 使用 `gzip`，或选择 `2` 使用 `none`。直接回车沿用已配置的模式，首次默认 `gzip`。默认将所选模式保存到 `algorithms.yaml`。

端口冲突时，压缩端会在交互终端显示已确认的占用进程和 PID。输入 `y` 终止该进程并重试启动，回车则保留进程并等待端口释放。已有环境可重新运行安装命令以添加所需依赖。[端口冲突处理](doc/usage.md#端口冲突)

本机已有终端连接时，从交互终端启动的新终端会尝试识别旧终端。确认旧终端进程后可输入 `y` 终止它并接替连接。回车则等待旧连接释放。[替换已有终端](doc/usage.md#替换已有终端)

| 本地配置 | 内容 |
| --- | --- |
| `config.yaml` | 采集端和终端的协议、IP 和端口。[连接配置模板](config.example.yaml) |
| `algorithms.yaml` | 当前压缩模式、gzip 级别和插件登记。[算法配置模板](algorithms.example.yaml) |

用另外两个命令行窗口运行 `python -m demo.terminal` 和 `python -m demo.collector`。采集端连续发送随机大小的批次，`--max-bytes` 可设置单批上限，默认 1 MiB。终端分别显示累计收包、编码载荷、包头和复原字节数，添加 `--show-data` 可同时查看复原内容。连接失败或断开时，两端会等待并自动重连。三个进程均可按 Ctrl+C 退出，macOS 和 Linux 也可以按 Ctrl+Z 退出。[三端演示命令](doc/usage.md#三端演示)

### 选择连接协议

在 `config.yaml` 中分别设置 `collector.protocol` 和 `terminal.protocol`。两端可以混用不同协议，默认端口分别为 `6767` 和 `7676`。

| 配置值 | 连接方式 |
| --- | --- |
| `websocket` | WebSocket（`ws://`，默认） |
| `http` | HTTP/1.1（`http://`） |
| `http2` | 明文 HTTP/2（h2c，`http://`） |

下面的配置让采集端使用 HTTP/1.1，终端使用 HTTP/2。

```yaml
collector:
  protocol: http
terminal:
  protocol: http2
```

已有环境先运行 `python -m pip install -r requirements.txt` 安装新增依赖，然后用同一份 `config.yaml` 重启压缩端、采集端和终端。演示客户端会读取各自的协议设置。

### HTTP 设备接入

| 角色 | 请求 | 用途 |
| --- | --- | --- |
| 采集端 | `POST /data` | 每次请求发送一条原始记录，上限 1 MiB。`text/*` 按 UTF-8 处理，其余按二进制处理。压缩端将记录交给响应流后返回 `204`。 |
| 采集端 | `HEAD /data` | 检查终端是否就绪。就绪返回 `204`，否则返回 `503`。 |
| 终端 | `GET /stream` | 持续读取 `application/x-t2tp-stream` 响应。每条记录由 4 字节大端长度和对应的 T2TP 数据包组成。 |

接入 `http2` 端点时，客户端需支持明文 HTTP/2。用支持 HTTP/2 的 curl 直连时，可传入 `--http2-prior-knowledge`。[HTTP 接入细节](doc/usage.md#http-接入)

## 接入自定义压缩算法

### 1. 实现编解码器

在 `algorithm/` 下创建 Python 模块，提供同步工厂函数 `create_codec(options)`。工厂读取 YAML 的 `options`，返回实现以下两个同步方法的对象。[完整 zlib 插件示例](algorithm/example.py)

```python
def compress(self, data: bytes) -> bytes: ...
def decompress(self, data: bytes, *, max_output_size: int) -> bytes: ...
```

每次调用处理一条完整记录。两个方法都返回 `bytes`，解压方法须在解压过程中限制输出大小。压缩端会在启动时导入登记的模块并运行工厂函数，请登记可信代码。

### 2. 在 YAML 中登记并选用算法

`algorithms.example.yaml` 已登记仓库自带的 zlib 插件。首次配置时，将模板复制为与 `config.yaml` 同目录的 `algorithms.yaml`。已有本地算法文件时，可把示例的 `example.zlib.v1` 条目加入 `compression.plugins`。接入自己的实现时，在同一处用新名称登记 `factory` 和 `options`。例如 `algorithm/my_codec.py` 对应 `algorithm.my_codec:create_codec`。[算法配置模板](algorithms.example.yaml)

```yaml
compression:
  algorithm: example.zlib.v1
  plugins:
    example.zlib.v1:
      factory: algorithm.example:create_codec
      options:
        level: 1
```

`compression.algorithm` 决定压缩端发送的数据格式，也可以在交互菜单中切换。模板默认选择 `gzip`，设为上例的 `example.zlib.v1` 后就会发送 zlib 压缩的 T2TP 数据包。终端读取同一份算法配置，并按数据包里的算法标记解压。压缩端和终端也可用 `--algorithms 路径` 读取其他算法文件。显式指定的算法文件作为只读配置，交互菜单中的选择只对本次运行生效。[配置加载与旧版迁移](doc/usage.md#配置和启动)

### 3. 用三个窗口验证

将本地 `algorithms.yaml` 的 `compression.algorithm` 设为 `example.zlib.v1`。如果还没有 `config.yaml`，可从 `config.example.yaml` 复制。随后在项目根目录的三个窗口分别运行以下命令。压缩端和终端会自动读取 `algorithms.yaml`。采集端发送三批模拟数据，终端显示复原内容和累计字节数。

```bash
# 压缩端
python -m t2tpacker serve --non-interactive --config config.yaml
# 终端
python -m demo.terminal --config config.yaml --show-data
# 采集端
python -m demo.collector --config config.yaml --max-bytes 64 --count 3
```

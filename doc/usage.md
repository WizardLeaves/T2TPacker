# 使用与设备接入

## 配置和启动

在项目根目录按 [README](../README.md) 安装依赖。省略命令或使用 `serve` 都会进入交互式启动，配置好后持续监听，按 Ctrl+C 退出。

```bash
.venv/bin/python -m t2tpacker
.venv/bin/python -m t2tpacker serve --config local.yaml
```

连接配置不存在时，压缩端会询问是否修改监听 IP。直接回车时，采集端和终端都连接 `127.0.0.1`。选择修改时可分别输入两个监听端点的 IPv4 或 IPv6 地址。每次交互式启动都会询问压缩模式，输入 `1` 选择 `gzip`，输入 `2` 选择 `none`，直接回车沿用当前配置。已登记的插件按名称排在这两个选项之后。

默认连接配置是当前目录的 `config.yaml`，可以从 [config.example.yaml](../config.example.yaml) 复制。压缩端和终端默认读取连接配置同目录的 `algorithms.yaml`，可以从 [algorithms.example.yaml](../algorithms.example.yaml) 复制。也可以传入 `--algorithms 路径` 指定另一个文件。交互式首次启动会创建缺少的连接配置。默认算法文件会在首次保存或切换模式时写入，保留配置值，注释和排版可能变化。显式传入 `--algorithms` 时，选择的模式只在本次运行生效。手动修改配置后，重启相应进程即可读取。

旧版 `config.yaml` 中的 `compression` 在没有外部算法文件时仍可读取。采用分离配置时，将整个 `compression` 段移到同目录的 `algorithms.yaml`。如果两个文件都含有算法设置，以外部算法文件为准。

算法模板已登记 `example.zlib.v1`。可将 `compression.algorithm` 设为这个名称来发送 zlib 压缩的数据，终端会按包头的算法标记解压。[插件演示](plugins.md#登记和演示)

```bash
.venv/bin/python -m t2tpacker serve --non-interactive --config config.yaml
```

`serve --non-interactive` 读取已有 YAML 后直接监听，适合脚本运行。端口被占用或监听地址暂不可用时，压缩端会报告原因并每秒重试。连接关闭后，压缩端继续监听并显示正在等待的端点。配置文件无法读写或内容有误时，需要修正配置再启动。

| 配置文件 | 字段 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `config.yaml` | `collector.protocol` / `terminal.protocol` | `websocket` | 两端可分别选择 `websocket`（`ws://`）、`http`（HTTP/1.1）或 `http2`（明文 HTTP/2，h2c）。 |
| `config.yaml` | `collector.host` / `terminal.host` | `127.0.0.1` | 绑定的 IPv4 或 IPv6 地址。跨主机接入时，配置压缩端所在主机的接口地址。 |
| `config.yaml` | `collector.port` / `terminal.port` | `6767` / `7676` | 压缩端分别为采集端和终端监听的 TCP 端口。 |
| `algorithms.yaml` | `compression.algorithm` | `gzip` | 选择 `gzip`、`none` 或已登记的插件名称。 |
| `algorithms.yaml` | `compression.gzip_level` | `1` | `1`–`9`，用于 `gzip` 模式。 |
| `algorithms.yaml` | `compression.plugins` | `{}` | 插件名称及工厂函数配置。见 [开发者指南](plugins.md)。 |

旧配置中的 `upstream` 和 `downstream` 仍可读取，分别对应 `collector` 和 `terminal`。同一端点使用一个键即可，配置写回时会采用新名称。

### 端口冲突

从交互终端启动时，如果程序能确认冲突端口由当前账户的单个进程监听，就会显示地址、进程名和 PID，每个端口在本次启动中最多询问一次。输入 `y` 后，程序会再次核对同一个进程仍占用该端口，再尝试终止它并继续重试监听。回车或输入 `n` 会保留该进程。Windows 使用系统的进程终止操作，macOS 和 Linux 发送 `SIGTERM`。

使用 `--non-interactive`、从输入重定向启动，或无法确认占用进程时，压缩端会继续等待端口释放。端口释放后自动启动，等待时可用 Ctrl+C 退出。

### 替换已有终端

终端首次连接本机压缩端时，如果接收位置已被占用，新终端会根据冲突连接查找当前账户下运行的 `demo.terminal` 或 `demo.downstream` 进程。查到后会显示进程名和 PID，并询问是否替换。输入 `y` 后再次核对旧进程仍持有连接，再终止它。新终端会自动重连。

直接回车或输入 `n` 会保留旧终端。遇到远端连接、无法确认进程或从输入重定向启动时，新终端会继续等待接收位置释放。采集端可继续并行连接。

## 接入流程

1. 启动压缩端。两个端口均由压缩端监听，采集端和终端按各自配置的协议接入。
2. 终端连接 `127.0.0.1:7676` 并持续接收。压缩端允许一个终端连接。
3. 采集端连接 `127.0.0.1:6767`，每条 WebSocket 消息或 HTTP `POST` 对应一条采集记录。单条原始消息上限为 1 MiB，文本按 UTF-8 字节数计算。
4. 终端调用 `decode_message()`，文本恢复为 Python `str`，二进制恢复为 `bytes`。使用插件时，终端需要传入自己配置的注册表。每个采集端连接内保持消息顺序。多路采集端可并发发送，消息在同一个终端连接交错到达。[插件终端示例](plugins.md#终端解码)

终端未连接时，采集端的 WebSocket 握手或 HTTP 请求会收到 `503`，响应头 `X-T2TP-Status` 为 `terminal-unavailable`。演示采集端会显示「等待终端连接中」，终端接入后自动发送。终端断开时，压缩端以关闭码 `1013` 关闭 WebSocket 采集连接，后续 HTTP 采集请求会收到同一状态。已有终端连接时，新终端的握手或请求也会收到 `503`。压缩端采用在线转发，应用级确认、持久化和断线补传见路线图。

## HTTP 接入

`http` 端点使用 HTTP/1.1，`http2` 端点使用 `http://` 上的明文 HTTP/2。演示客户端根据同一份 YAML 使用对应协议。压缩端对版本与配置不符的 HTTP 请求返回 `505`。使用 curl 直连 `http2` 端点时，可传入 `--http2-prior-knowledge`。

| 角色 | 方法与路径 | 含义 |
| --- | --- | --- |
| 采集端 | `POST /data` | 请求体携带一条原始记录。`text/*` 按 UTF-8 处理，其余按二进制处理。压缩端将记录交给终端响应流后返回 `204`。 |
| 采集端 | `HEAD /data` | 检查终端是否就绪，就绪返回 `204`，否则返回 `503`。 |
| 终端 | `GET /stream` | 返回一条持续的二进制响应流，内容类型为 `application/x-t2tp-stream`。 |

终端响应流中的每条记录从 4 字节大端无符号长度开始，紧接该长度的完整 T2TP 数据包。长度前缀只计 T2TP 数据包的字节数。客户端要按这个前缀读满一条记录，即使记录跨越多个 HTTP 数据块。解码仍可调用 `decode_message()`。终端应持续读取响应流。HTTP/2 终端读取过慢时，待发记录可能暂存在 HTTP 服务端缓冲区，采集端的 `204` 只确认压缩端已将记录交给响应流。

## 三端演示

在项目根目录打开三个命令行窗口。三个命令使用同一份 YAML，可以按任意顺序启动。缺少连接时，等待状态会用一到三个点循环显示。演示客户端在标准错误流显示连接状态，在标准输出显示流量统计。

```bash
# 窗口 1 · 压缩端
.venv/bin/python -m t2tpacker serve --non-interactive --config config.example.yaml
# 窗口 2 · 终端
.venv/bin/python -m demo.terminal --config config.example.yaml
# 窗口 3 · 采集端
.venv/bin/python -m demo.collector --config config.example.yaml
```

Windows 下将 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`。压缩端也可通过 `.\start.bat serve --non-interactive --config config.example.yaml` 启动。

两个客户端默认读取当前目录的 `config.yaml`，该文件缺失时使用 `127.0.0.1` 和默认端口 `6767`、`7676`。显式指定的 YAML 需要存在。测试自定义算法时，压缩端和终端读取登记了该算法的配置，采集端只读取连接配置。[插件演示](plugins.md#登记和演示)

采集端默认连续发送。每批独立随机选择大小，范围为 1 字节到 `--max-bytes` 指定的上限，含两个端点。上限默认 1,048,576 字节（1 MiB），数据以随机中文为主。追加 `--max-bytes 64 --interval 0.5 --count 3` 可每隔半秒发送一批 1–64 字节的数据，累计发送三批后退出。

采集端按实际字节数累计发送量。终端统计成功解码的数据包，分别显示收包总量、编码载荷、T2TP 包头和复原量。收包总量是编码载荷与包头之和，包头包含插件名称，复原量按原始数据字节计。统计均以 MiB 和精确字节数显示，HTTP 流长度前缀和传输协议的开销另计。终端加 `--show-data` 后会显示复原内容，文本原样输出，二进制以十六进制输出。`--no-show-data` 可显式关闭。

每条记录独立编码。短记录会为每条 gzip 成员支付固定格式开销，再加上 T2TP 包头，因此收包总量可能高于复原量。例如，5 字节的 `abcde` 编码成 25 字节的 gzip 载荷，加 11 字节 T2TP 包头后共 36 字节。用演示采集端观察压缩效果时，可以增加批次大小，例如使用 `--max-bytes 65536`。

连接失败或断开时，采集端和终端会等待一秒后重连，累计量从进程启动时计起。在任意窗口按 **Ctrl+C** 可退出该进程。macOS 和 Linux 下按 **Ctrl+Z** 也会退出，压缩端退出时会释放监听端口。

设备接入时，可以把采集端的随机文本换成采集接口返回的记录，并将终端解码后的数据交给分析程序。[采集端源码](../demo/collector.py) · [终端源码](../demo/terminal.py)

## 终端消息格式

WebSocket 以一条二进制消息承载一个 T2TP 数据包，HTTP 以长度前缀划分同样的数据包。两个版本的固定头部均为 11 字节，整数使用网络字节序（大端）。WebSocket 端点禁用 `permessage-deflate`，压缩由应用层逐条执行。

| 偏移（字节） | 长度（字节） | v1（内置算法） | v2（插件） |
| --- | --- | --- | --- |
| 0 | 4 | ASCII `T2TP` | ASCII `T2TP` |
| 4 | 1 | `1` | `2` |
| 5 | 1 | 算法编号，`0` 为 `none`，`1` 为 `gzip` | ASCII 算法名称长度 N，范围 1–63 |
| 6 | 1 | `0` 为二进制，`1` 为 UTF-8 文本 | `0` 为二进制，`1` 为 UTF-8 文本 |
| 7 | 4 | 原始载荷长度 | 原始载荷长度 |
| 11 | 剩余字节 | 原始载荷或一个完整的 gzip 数据成员 | N 字节的算法名称，之后为压缩载荷 |

两种格式的压缩载荷上限均为 2 MiB。其他语言的客户端可以按消息版本和算法字段选择解码器，并用头部中的原始长度限制和校验解压结果。

# 自定义压缩插件

建议把项目内自定义算法放在根目录的 `algorithm/` 中，例如 `algorithm/my_codec.py`，并在 YAML 中登记 `algorithm.my_codec:create_codec`。内置 gzip 的实现也位于这个目录。[内置 gzip 实现](../algorithm/gzip_codec.py)

可被 Python 导入的其他模块也支持登记。T2TPacker 会在监听前实例化所有已登记的插件。模块和工厂函数在 T2TPacker 进程中执行，只应登记你信任的代码。

## 编写插件

模块提供一个同步工厂函数，例如 `create_codec(options)`。它接收 YAML 中此插件的 `options`，省略时收到空字典。工厂验证选项并返回实现以下两个同步方法的对象。

```python
def compress(self, data: bytes) -> bytes: ...

def decompress(self, data: bytes, *, max_output_size: int) -> bytes: ...
```

每次调用对应一条完整记录。单条原始记录最多 1 MiB，压缩结果最多 2 MiB。解码器应在解压时限制输出，完整消费一个载荷并校验流是否结束。返回值必须是 `bytes`，T2TPacker 会检查还原出的字节数是否与消息头一致。支持空记录和任意二进制内容。压缩端在工作线程中调用插件的 `compress()`。

算法名称须以小写 ASCII 字母开头，可包含小写字母、数字、句点、下划线和连字符，最长 63 字节。建议使用 `组织.算法.版本` 这样的名称，避免部署冲突。若改动会使旧解码器无法读取新载荷，就注册一个新名称，例如从 `example.zlib.v1` 改为 `example.zlib.v2`，并先升级终端。

## 登记和演示

可以参照 `algorithm/example.py` 编写自己的插件。示例使用标准库 zlib，包含选项校验、独立记录的编解码和解压长度检查。在 `algorithms.yaml` 的 `compression` 下登记工厂函数，再用 `algorithm` 设定默认模式。启动菜单会显示已登记的插件选项。[示例脚本](../algorithm/example.py)

```yaml
compression:
  algorithm: example.zlib.v1
  plugins:
    example.zlib.v1:
      factory: algorithm.example:create_codec
      options:
        level: 1
```

从项目根目录运行 `.venv/bin/python -m algorithm.example` 可以检查算法的压缩与还原。算法模板已注册 zlib。将模板复制为与 `config.yaml` 同目录的 `algorithms.yaml`，将 `compression.algorithm` 改为 `example.zlib.v1`。随后在三个命令行窗口分别运行以下命令。压缩端和终端会自动读取 `algorithms.yaml`，终端按包头中标记的算法解压。[算法配置模板](../algorithms.example.yaml)

```bash
.venv/bin/python -m t2tpacker serve --non-interactive --config config.yaml
.venv/bin/python -m demo.terminal --config config.yaml
.venv/bin/python -m demo.collector --config config.yaml --count 3
```

已有 `algorithms.yaml` 时，可将模板中的 zlib 条目合入 `compression.plugins`。部署使用其他文件名时，压缩端和终端都可用 `--algorithms` 指定路径。此前复制过示例配置的开发者，可将旧的 `examples.zlib_codec:create_codec` 更新为 `algorithm.example:create_codec`。[三端演示与 Windows 命令](usage.md#三端演示)

## 终端解码

终端需要可导入的兼容插件，以及用同一算法名称登记的本地 YAML。若选项会影响解码，终端也需要对应选项。通过配置构建一次注册表，再复用于每条消息。现有 `gzip` 和 `none` 消息仍可以直接调用 `decode_message(packet)` 解码。

```python
from pathlib import Path

from t2tpacker.config import load_config
from t2tpacker.packet import decode_message

registry = load_config(Path("config.yaml")).build_registry()


def handle_packet(packet: bytes) -> str | bytes:
    return decode_message(packet, registry=registry)
```

终端建立 WebSocket 连接时可以用 `MAX_PACKET_SIZE` 设置接收上限。收到 v2 消息时，解码器用线上名称查找本地已加载的插件，找不到时会报出该名称。其他语言的客户端可以按 [消息格式](usage.md#终端消息格式) 实现相同的名称匹配与载荷解码。

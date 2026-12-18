# AuriType IBus Frontend

> An IBus component providing the Linux frontend and engine adapter for AuriType.

AuriType 输入法的 IBus 引擎前端包装器。通过 Python GObject 绑定直接桥接 IBus 守护进程与底层的 Auri 输入引擎（`libauri.so`）。

本项目采用 **原生桌面服务（Desktop Application）** 的工程架构设计：
- **不使用** Setuptools/Wheel 构建流程，源码树保持干净，完全避免生成 `.egg-info`。
- 本地调试通过 `PYTHONPATH` 直连源码目录。
- 最终通过 Debian 包直接分发文件，由 Shell 包装器（Wrapper）和 IBus Component XML 完成注册与调起。

---

## 架构与职责分工

```text
pyproject.toml
    ├── 代码检查与格式化 (Ruff)
    ├── 静态类型检查规则与 GI 豁免 (Mypy)
    └── 单元测试与覆盖率基线 (Pytest & Coverage)
             ↓
Makefile
    ├── 隔离且集成系统库的虚拟环境管理 (--system-site-packages)
    ├── 避免污染桌面的隔离单测环境 (TEST_ENV)
    └── 一键化本地工作流与 CI 门禁
             ↓
Debian Packaging
    ├── 系统级依赖装配 (python3-gi, gir1.2-ibus-1.0, python3-gi-cairo)
    ├── 文件系统布局 (/usr/share/auritype/python/auri；libauri.so 由 libauri1 提供)
    ├── IBus 描述文件 (/usr/share/ibus/component/com.auritype.ibus.xml)
    └── 启动器脚本 (/usr/libexec/ibus-auritype)
```

---

## 环境准备与快速上手

### 1. 安装系统底层依赖
PyGObject 与 IBus 的 C 语言绑定依赖系统的 GObject Introspection (GI)，请在系统层安装：

```bash
sudo apt update
sudo apt install python3-gi python3-gi-cairo gir1.2-ibus-1.0
```

### 2. 初始化开发虚拟环境
项目配置会自动检查上述系统依赖，并在创建虚拟环境时开启 `--system-site-packages`：

```bash
make init
```
> **注意**：本项目仅在虚拟环境中安装开发与测试工具（`requirements-dev.txt`），不会执行 `pip install -e .`，源码根目录保持零污染。

---

## 开发工作流

日常开发统一通过 `Makefile` 进行驱动：

| 命令 | 说明 | 工具 / 机制 |
| :--- | :--- | :--- |
| `make check-all` | **默认目标**。依次执行格式检查、静态扫描、类型检查和单元测试 | Ruff, Mypy, Pytest |
| `make format` | 自动格式化代码并自动修复常规 Lint 警告 | `ruff check --fix` + `ruff format` |
| `make lint` | 仅检查代码规范与安全隐患 | `ruff check` |
| `make typecheck` | 执行静态类型检查（已配置 PyGObject 模块豁免） | `mypy` |
| `make test` | 运行单元测试（已隔离宿主机桌面 IBus 守护进程） | `pytest` |
| `make coverage` | 运行测试并输出覆盖率报告（要求覆盖率达到 80%） | `pytest-cov` |
| `make clean` | 清理 Ruff/Mypy/Pytest 缓存及临时文件 | `find`, `rm` |
| `make clean-venv` | 完全销毁虚拟环境与安装标记 | `rm -rf .venv` |

---

## 开发注意事项与规范

### 1. PyGObject 动态绑定的导入规范
由于 IBus 依赖动态指定版本，`gi.require_version` **必须**在导入 `IBus` 之前调用：

```python
import gi

gi.require_version("IBus", "1.0")

# 如果启用了 isort，请使用 split 标记防止自动重排导致报错
# isort: split
from gi.repository import GLib, IBus
```
> 工程配置中已针对 `src/**/ibus_main.py` 豁免了 Ruff 的 `E402`（Module level import not at top of file）规则。

### 2. 为什么测试环境需要 `TEST_ENV`？
在执行 `make test` 时，Makefile 会自动注入：
```makefile
TEST_ENV := IBUS_ADDRESS=none XMODIFIERS=@im=none
```
这保证了在开发机或 CI 环境中运行自动化测试时，**不会误连接或干扰当前桌面正在运行的输入法进程**，避免桌面冻结或单测偶发性死锁。

### 3. IDE（VS Code / PyCharm）配置说明
* **测试运行**：`pyproject.toml` 中已内置 `pythonpath = ["src"]`，因此直接在 IDE 的测试树面板点击单测，无需配置额外环境变量即可直接运行。
* **类型推导**：Mypy 配置已内置 `mypy_path = "src"` 与 `gi.*` 的安全忽略规则，编辑器不会对 `from gi.repository import IBus` 报红。

---

## 打包与运行时机制 (Debian)

在最终构建 `.deb` 安装包时，遵循的部署结构看仓库根目录的 [`docs/build.md`](../docs/build.md)；IBus 桥接的架构边界见 [`docs/architecture/bridge.md`](../docs/architecture/bridge.md)，候选面板协议见 [`docs/specs/protocols/panel-protocol.md`](../docs/specs/protocols/panel-protocol.md)。跨平台引擎契约（C-ABI、emoji/symbol 目录格式）的权威源在 [`auritype/libauri`](https://github.com/auritype/libauri/tree/main/docs/specs)。




## debug

PYTHONPATH=/usr/share/auritype/python /usr/bin/python3 /usr/share/auritype/python/auri/ibus_main.py 

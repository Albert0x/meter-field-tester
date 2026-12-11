# Windows 分发说明

## 构建

在 x64 Windows 上使用 Python 3.13 和 uv，在仓库根目录执行 `uv sync --locked`、`uv run pytest -q` 和 `.\build_exe.bat`。`dist/电表调试工具/` 包含可执行文件和单独存放的运行库。复制或压缩时保留目录结构。

## 随包声明和源码

项目源码暂无单独的开源许可证。项目使用 PySide6 和 Shiboken 调用 Qt。采用 LGPLv3 分发这些组件时，应随包提供显著声明、LGPLv3 和 GPLv3 的完整文本，并提供已分发组件完整对应源码的获取方式。以实际构建依赖版本和文件清单为准。

当前构建验证使用 Qt、PySide6 Essentials 与 Shiboken 6.12.1。Qt for Python 源码归档包含 PySide6 和 Shiboken。分发所用版本变更时，更新归档地址和组件清单。 [Qt 6.12.1 源码归档](https://download.qt.io/official_releases/qt/6.12/6.12.1/single/) · [Qt for Python 6.12.1 源码归档](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/)

按构建清单保留其他随包组件的版权和许可声明。公开 ZIP 包含 CPython 及其原生依赖、pySerial 和 PyInstaller 引导程序，Microsoft Visual C++ 运行库由 Windows 环境提供。Qt 自带的插件及其第三方组件也要纳入检查。 [Qt 第三方组件清单](https://doc.qt.io/qt-6.12/licenses-used-in-qt.html) · [Qt 官方分发要求](https://www.qt.io/development/open-source-lgpl-obligations)

制作公开 ZIP 时，在目录版构建命令中排除未使用的 `PySide6.QtNetwork`、`_hashlib` 和 `_ssl`，并检查产物中没有 OpenSSL 文件。压缩时排除可由 Windows 或官方 x64 Redistributable 提供的 UCRT、MSVC 运行库，以及应用无需的软件 OpenGL 回退库 `opengl32sw.dll`。在 Release 中附上 SHA-256 校验文件和 Microsoft 运行库下载说明。

## 替换库与发布验证

退出程序，在新解压的副本中替换库文件，保持其原有文件名和相对路径。Qt DLL 位于 `_internal/PySide6/`，平台插件位于其 `plugins/platforms/` 子目录。使用与当前程序接口和架构兼容的版本，替换后启动程序，运行一次模拟读表并核对输出。

发布前检查 ZIP 中的许可证与对应源码地址，确认包内模板已脱敏。在没有安装开发环境的 Windows 上解压并验证启动、模拟读表和库替换。上传后重新下载 ZIP 并比对 SHA-256。

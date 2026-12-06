# 乐图 (Letu)

PySide6 + QtWebEngine 打造的 Windows 桌面看图 / 截图 / 翻译工具，**免安装绿色版**，解压即用。

当前版本：**v3.1.1**（在 v3.1.0 基础上全面 Bug 检测与修复：启动崩溃、脏数据防御、缓存一致性等 6 项）

## 下载

- **v3.1.1（最新）**：[乐图 v3.1.1 win64 绿色版](https://github.com/mutonglook/letu/releases/tag/v3.1.1)（解压即用，无需安装）
- 历史版本与更新说明：[GitHub Releases](https://github.com/mutonglook/letu/releases)

## 功能特性

- 🖼️ **看图**：支持常见格式及 HEIC / WebP / AVIF 等现代格式，缩放、平移、旋转、画廊浏览
- 📸 **截图**：全屏覆盖层选区截图，支持 DPI 缩放换算、标注
- 🌐 **翻译**：集成截图翻译能力
- ⚙️ **设置**：外观（主题 / 强调色）、通用、关于等设置分组
- 🪟 **无边框窗口**：DWM 圆角 + 原生拖拽 / 缩放 / Aero Snap 手感，视觉 1:1 还原设计稿

## 技术架构

| 层 | 说明 |
|---|---|
| `ui/` | HTML+CSS+JS 界面（viewer / settings / shot），无构建、传统 script，由 QWebEngineView 渲染 |
| `bridge/` | 薄适配层：JSON 解析/序列化、线程切换、信号转发（QWebChannel 双向 JSON 通信） |
| `service/` | 领域逻辑（图像、目录、缩略图、设置、截图、标注、剪贴板、缓存），不依赖 Qt Widget，可单测 |
| `main.py` | 极薄入口，负责 Chromium / DPI 环境变量与启动顺序 |

- **技术栈**：PySide6 6.12（外壳）+ QWebEngineView（渲染）+ QWebChannel（通信）+ Pillow / pillow_heif（图像）+ mss（抓屏）
- **数据流**：Python 是唯一数据源；JS 只负责视图状态
- **通信协议**：双向 JSON 字符串，统一信封 `{ok, data, error}`

详细设计见 [`docs/architecture.md`](docs/architecture.md)（含类图、时序图、任务分解）。

## 目录结构

```
├── main.py            # 入口
├── app/               # 应用组装
├── bridge/            # QWebChannel 桥接层
├── service/           # 领域逻辑（可单测）
├── ui/                # HTML/CSS/JS 界面
├── resources/         # 资源
├── tools/             # 工具脚本
├── docs/              # 架构文档 / UI 设计稿 / 设计规范 / 审查报告
├── _selftest/         # 自测用例与 QA 报告
└── requirements.txt
```

## 文档

- [架构设计与落地方案](docs/architecture.md)
- [类图](docs/class-diagram.mermaid) / [时序图](docs/sequence-diagram.mermaid)
- [UI 设计稿（HTML 原型）](docs/design/html_pages/) 与[主页演示](docs/design/main_page/)
- [设计规范 PDF（v1.0 / v1.1 / v1.2）](docs/design/)
- [v3.0.0 代码审查报告](docs/乐图3.0代码审查报告.md)

## 本地运行

```bash
pip install -r requirements.txt
python main.py
```

## 构建

使用 PyInstaller 打包为 onedir 免安装绿色版（`--noconsole`）：

```bash
pyinstaller --noconfirm --onedir --noconsole main.py
```

产物位于 `dist/` 下（如 `dist/乐图_v3.1.1/乐图.exe`）。

## 版本历史

| 版本 | 说明 |
|---|---|
| v3.1.1 | 全面 Bug 治理（6 项，均已复现并回归验证）：①[P0] 修复 settings.json 中 windowState 结构损坏导致启动崩溃；②[P2] ViewState zoom 钳制到 5%–800% 并拒绝非有限数；③[P2] 目录扫描 exts 脏元素不再崩溃；④[P3] 超长数字文件名自然排序不再溢出；⑤[P2] 缩略图缓存改用纳秒 mtime，内容变更即时刷新（磁盘+内存双层）；⑥[P3] 命令行支持 `--` 与 '-' 开头文件路径、frozen 文件关联不再附加失效的 main.py 参数。新增回归用例 `_selftest/v311_regress.py`（9/9 通过）。 |
| v3.1.0 | 修复代码审查发现的 P0/P1/P2 问题（2+26+25 项）后升级版本号 |
| v3.0.0 | 全新架构：PySide6 + QtWebEngine 重写，视觉 1:1 还原设计稿 |

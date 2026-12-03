# 乐图 LeTu 3.0

> 看得清每一张图，截得下每一处重点
> Windows 10 / 11 · 64 位 · 免安装绿色版 · **v3.0.0**

3.0 是**全新架构版本**：相对 2.x（PyQt/QSS 单进程）完全重写为
**PySide6 + QtWebEngine** 混合架构——原生窗口壳 + Web 技术渲染三大界面。

---

## v3.0.0 变化

- **架构重写**：PySide6 原生壳（无边框、自绘标题栏、窗口状态/几何、全局热键、单实例）
  \+ QtWebEngine 渲染 `viewer / settings / shot` 三套界面，QWebChannel 桥接；
  Python 负责图片解码、设置持久化、截图栅格化，Web 只管呈现与交互。
- **看图页**：工具条闲置 2.6 秒淡出、滚轮锚点缩放（rAF 合并，48MP 图连续 60 帧 P95 < 2ms）、
  先 716px 预览后异步清晰图升级、图库、EXIF 信息面板、右键菜单、旋转/翻转/适应/1:1。
- **设置页**：8 页 39 项全量可配、行式清单、粘性分组标题、实时搜索（`Ctrl+K`）、
  快捷键录制与冲突检测、危险操作二次确认、页面缩放 50%–200%（`Ctrl+±` / `Ctrl+滚轮`）。
- **截图与标注**：全屏覆盖层、框选/移动/四角缩放、工具条贴选区右下并四级避让、
  13 个工具（矩形/椭圆/箭头/直线/马克笔/马赛克/文字/编号/放大镜/裁剪/撤销/重做/贴图），
  Pillow 真像素栅格化，DPI 1.0/1.25/1.5/2.0 导出尺寸实测通过，屏幕亮度采样自动反色。
  全局热键 `Ctrl+Shift+S`。
- **主题**：深色 / 浅色 / 跟随系统三选一，即时生效并持久化。琥珀 `#F0B429`
  仅表示「当前生效」；白底上的琥珀文字改用 `#7A5400`（对比度 ≥4.5:1）。
- **格式**：JPEG/PNG/WEBP/GIF/BMP/TIFF/ICO 原生；HEIC/AVIF 通过 pillow-heif（可关闭）；
  EXIF 转正；48MP 大图分级解码不卡界面。
- **质量**：独立 QA 全量通过（主题对比度、跨 DPI 导出、热键链路、进程退出洁净）。

设计与验收见 `docs/architecture.md`。完整 UI 定稿图见 `_selftest/ui-confirm.html`。

## 目录结构

```
乐图/
├── main.py                  极薄入口：环境变量 → QApplication → 单实例 → 主窗口
├── app/
│   ├── bridge/              QWebChannel 桥（app / viewer / settings / shot）
│   ├── service/             图片解码、文件夹扫描、设置、截图、标注、剪贴板
│   └── shell/               无边框窗口、全局热键、主窗口路由、覆盖层、窗口状态
├── ui/
│   ├── common/              设计令牌、通用组件、图标、QWebChannel js
│   ├── viewer/              看图页（html/css/js）
│   ├── settings/            设置页
│   └── shot/                截图覆盖层
├── resources/               图标映射表、设置 schema、令牌
├── docs/                    架构设计、类图、时序图
├── build/                   PyInstaller spec 与打包脚本
├── _selftest/               自检回归脚本、QA 报告、UI 定稿图
└── requirements.txt
```

## 运行与打包

```bash
pip install -r requirements.txt
python main.py [图片路径]
python -m PyInstaller build/letu.spec --noconfirm --distpath dist --workpath build/_work
```

产物：`dist/乐图_v3.0.0/乐图.exe`（onedir，无控制台）。配置写在 `%APPDATA%\Letu\`。
打包产物不进 git（含 203MB 的 Qt6WebEngineCore.dll，超 GitHub 单文件上限），
从 Releases 下载或用上面的命令自行生成。

## 快捷键

| 快捷键 | 动作 |
|---|---|
| `Ctrl+Shift+S` | 全局区域截图 |
| `Ctrl+,` | 打开设置 |
| `Ctrl+K` | 设置内搜索 |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` | 设置页页面缩放 / 复位 |
| 滚轮 / `Ctrl+滚轮` | 看图缩放；设置页 Ctrl+滚轮缩放 |
| `←` `→` | 上一张 / 下一张 |
| `Space` | 适应窗口 / 1:1 |
| `Ctrl+R` | 旋转 |
| `Esc` | 取消截图 / 关闭 |

## 隐私

配置、图库、缩略图缓存全部在本机 `%APPDATA%\Letu\`，不上传。注册表只写 `HKEY_CURRENT_USER`。

## 版本

| 版本 | 变化 |
|---|---|
| **v3.0.0** | 全新 PySide6 + QtWebEngine 架构；看图/设置/截图三界面重做；浅色主题；设置页缩放；看图缩放性能优化；独立 QA 通过 |
| v2.8.0 | 「工业极简」UI 重设计（旧 PyQt 架构，见历史提交） |
| v2.6.1 | 旧架构 bugfix 版 |

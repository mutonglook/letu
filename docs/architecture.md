# 乐图 3.0 Windows 桌面版 · 落地方案与任务分解

> 版本：v1.0（实施依据）
> 规格来源：`letu-redesign/10-design-spec.html`（唯一权威）、`01-viewer-A.html`、`04-settings-A1.html`、`09-shot-C.html`、`shot-core.js`
> 目标产物：`乐图_v3.1.1/乐图.exe`（PyInstaller onedir / `--noconsole`）
> 本文不写实现代码，只出方案；但所有接口契约精确到字段名，可直接照着编码。

---

## 0. 一页速览

| 项 | 决策 |
|---|---|
| 技术栈 | PySide6 6.12（外壳）+ QWebEngineView（渲染）+ QWebChannel（通信）+ Pillow/pillow_heif（图像）+ mss（抓屏） |
| 界面组织 | **一个主窗口 + 2 个 WebEngine 页（viewer / settings）用 QStackedWidget 切换**；截图是**独立全屏覆盖层窗口**（第 3 个页 shot.html） |
| 数据流 | Python 是唯一数据源（图片列表、索引、旋转状态、设置值、标注栅格化）；JS 只负责视图状态（缩放比例、平移、闲置、浮层、撤销栈） |
| 通信协议 | **双向 JSON 字符串**，统一信封 `{ok, data, error}`；Python→JS 全部走 `Signal(str)`，JS 侧 `JSON.parse` |
| 页面加载 | `file://` 绝对路径 + **传统 `<script>`（禁止 ES module，file:// 下会被 CORS 拦）** |
| 无边框 | `FramelessWindowHint` + DWM 圆角(33/2) + JS 命中边缘后调 `startSystemResize` / `startSystemMove`（**不用 8px 原生留白，保证视觉 1:1**） |
| 令牌 | 直接粘贴 `10-design-spec.html` §10.4 的 copy-ready 变量，不改一个数值（见 §9 映射表） |

三个界面的窗口尺寸不同（看图 1280×800 / 设置 1080×740），**切换路由时要同时改 `minimumSize` 与 `resize()`**，并在各自路由关闭时记住各自尺寸。

---

## Part A · 系统设计

## 1. 实现方案总述

### 1.1 核心难点判断

1. **视觉 1:1 但外壳要原生**。设计稿是纯 HTML/CSS（玻璃、backdrop-filter、outline-offset、conic-gradient 都在用），只有 Chromium 能较完整还原 `backdrop-filter`、`outline-offset:-1px`、`tabular-nums`。→ 必须 WebEngine，不能 QML/QSS 手搓。
2. **无边框窗口的原生手感**。拖拽、双击最大化、边缘缩放、Aero Snap、DWM 圆角阴影，这些在纯 Qt 无边框下最容易"能用但不像 Windows"。→ 用 Qt 6 的 `startSystemMove/startSystemResize` + DWM 属性，而不是手写 `mouseMoveEvent` 挪窗口。
3. **截图是全屏覆盖层，不是窗口**。它要盖住整个虚拟桌面、要拿到物理像素、要在 DPI≠100% 时把选区坐标换回物理像素。→ mss 抓屏 + 覆盖层 WebEngine + 一次严格的坐标换算规则（§5.3）。
4. **Pillow 解码会卡 UI**。HEIC 单张 300–800ms，翻页连续触发会堆栈。→ QThreadPool + token 失效机制 + 先低分辨率预览。
5. **QWebChannel 的时序与类型**。对象注入早于/晚于页面 ready 都会拿到 `undefined`；复杂嵌套对象在 Qt→JS 转换上偶有类型漂移。→ 统一走 JSON 字符串（见 §3），并且 `setWebChannel` 必须在 `load()` 之前。

### 1.2 分层

```
┌─────────────────────────────────────────────────────────┐
│ ui/ (HTML+CSS+JS, 无构建、传统 script)                    │
│   viewer.html / settings.html / shot.html                │
│   common/: tokens.css base.css icons.js bridge.js idle.js│
└───────────────▲──────────────────────┬──────────────────┘
                │ JSON over QWebChannel│
┌───────────────┴──────────────────────▼──────────────────┐
│ bridge/  薄适配层：只做 JSON 解析/序列化、线程切换、信号转发 │
│   web_host.py  app_bridge.py  viewer_bridge.py            │
│   settings_bridge.py  shot_bridge.py                      │
└───────────────▲──────────────────────┬──────────────────┘
                │ 纯 Python 调用        │
┌───────────────┴──────────────────────▼──────────────────┐
│ service/ 领域逻辑（**不 import 任何 Qt Widget**，可单测）    │
│   image_service folder_service thumbnail_service          │
│   settings_service shot_service annotate_service          │
│   clipboard_service cache_service                         │
└───────────────▲──────────────────────┬──────────────────┘
                │                      │
┌───────────────┴──────────────────────▼──────────────────┐
│ shell/  原生窗口与系统能力                                │
│   frameless_window main_window overlay_window             │
│   tray single_instance hotkey window_state drop_webview   │
└─────────────────────────────────────────────────────────┘
        models.py（dataclass，四层共用）  paths.py  config.py
```

**为什么这么切**

- `service` 不碰 Qt Widget → 解码、缩放、标注栅格化、设置读写都能在无显示环境下跑单测；工程师调试时不用每次开窗口。
- `bridge` 极薄（每个方法 3–8 行）→ 出错面收窄到"字段名"和"线程"两件事，好排查。
- `shell` 独立 → 截图覆盖层、托盘、热键这些原生能力与页面逻辑解耦；接入第 4 个页面时不动现有代码。
- `models` 单一出处 → 前端拿到的 JSON 字段名只由 `models.to_wire()` 决定，避免"三处各写一套 key"。

### 1.3 进程内线程模型

| 工作 | 线程 | 说明 |
|---|---|---|
| 全部 Qt/窗口/DWM/QWebChannel 信号 | GUI 主线程 | **信号只能从主线程 emit**，worker 结果用 `Signal` 回到主线程再转发给 JS |
| Pillow 解码 / 缩略图 / HEIC | `QThreadPool`（max=4） | QRunnable + Signal；带 `token` 取消 |
| mss 抓屏 | 主线程（一次性，<80ms） | 抓屏必须在触发瞬间完成，异步会抓到别的画面；抓完立刻写临时 PNG |
| 标注栅格化（Pillow 绘制） | 主线程（用户点"完成"那一刻，<200ms 可接受） | 若要更快可移 worker，v1 不做 |
| settings.json 写盘 | 主线程 + 300ms 去抖 | 文件 <4KB，无需线程 |

---

## 2. 完整文件清单

目录根：`letu3/`。行数为预估（含注释与空行），用于排期与代码审查时判断"是否写歪了"。

### 2.1 入口与基础设施

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `main.py` | 极薄入口：设置环境变量 → 建 QApplication（DPI 策略）→ 单实例 → 建 MainWindow → `app.exec()` | 40 |
| `requirements.txt` | PySide6 6.12.0 / Pillow 13.0.0 / pillow-heif 1.9.0 / mss 10.2.0 / pyinstaller 6.22.3 | 8 |
| `app/__init__.py` | 包标记 + `__version__` | 6 |
| `app/config.py` | 常量：APP_NAME="乐图"、APP_ID、VERSION="3.1.1"、BUILD、默认窗口尺寸、RESIZE_BAND=6、路径常量 | 60 |
| `app/paths.py` | `resource_path()`（`sys._MEIPASS` vs 开发根）、`user_data_dir()`、`settings_file()`、`log_dir()`、`cache_dir()`、`temp_dir()`、`ui_url(name)`、`ensure_dirs()` | 90 |
| `app/logging_setup.py` | RotatingFileHandler、`install_excepthook()`、`faulthandler`、`log_call` 装饰器（方法名+耗时+payload 字节数） | 80 |
| `app/models.py` | 全部 dataclass + `to_wire()`：`ImageItem` `FolderInfo` `ImageInfo` `Settings` `WindowState` `ShotRequest` `ShotState` `Annotation` `Rect` `BridgeError` | 320 |

### 2.2 shell（原生窗口与系统）

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `app/shell/__init__.py` | 包标记 | 3 |
| `app/shell/frameless_window.py` | `FramelessWindow(QMainWindow)`：FramelessWindowHint、DWM 圆角/边框色、`startSystemMove/startSystemResize` 包装、最大化时修正溢出、`changeEvent` 里切换 fullscreen 样式、`nativeEvent`（DSF 变化/系统主题变化） | 220 |
| `app/shell/main_window.py` | 主窗口：QStackedWidget[viewerHost, settingsHost]、路由切换（`show_viewer()/show_settings()`）、按路由改 minSize/resize、窗口状态存取、关闭行为分支、拖放接收、命令行参数投递 | 260 |
| `app/shell/overlay_window.py` | 截图覆盖层：全屏无边框 `Tool|WindowStaysOnTopHint`、虚拟屏 geometry、置 `shot.html`、开始时抓屏、结束销毁 | 180 |
| `app/shell/drop_webview.py` | `DropWebView(QWebEngineView)` 子类：拦截 `dragEnterEvent/dropEvent`，从 `mimeData().urls()` 取本地路径（**HTML5 File API 在 QtWebEngine 里拿不到 path**），emit `filesDropped(list)` | 80 |
| `app/shell/tray.py` | QSystemTrayIcon + 菜单（显示主窗口 / 开始截图 / 设置 / 退出），单击行为跟 `closeAction` | 120 |
| `app/shell/single_instance.py` | `QLocalServer`/`QLocalSocket`，命名管道 `Letu3-SingleInstance`；第二实例把 argv 发给第一实例后退出 | 90 |
| `app/shell/hotkey.py` | `RegisterHotKey/UnregisterHotKey`（ctypes user32，挂在隐藏的 message-only 窗口或 QAbstractNativeEventFilter），注册 `Ctrl+Shift+S` 与 4 个可录制快捷键 | 150 |
| `app/shell/window_state.py` | `WindowState` 保存/恢复（几何、是否最大化、最后路由、每路由尺寸） | 70 |

### 2.3 bridge（JS↔Python 适配）

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `app/bridge/__init__.py` | 包标记；导出 `bridge_method` 装饰器 | 10 |
| `app/bridge/decorator.py` | `@bridge_method`：try/except → 统一错误信封 + 日志 + 计时 | 60 |
| `app/bridge/web_host.py` | `WebHost(QObject)`：持 QWebEngineProfile（缓存落 `%APPDATA%\Letu\webengine`）、建 View、装 QWebChannel、注册对象、load `file://`、`loadFinished` 后 emit ready、`setBackgroundColor`、devtools（仅开发态） | 190 |
| `app/bridge/app_bridge.py` | 窗口控制、全屏、路由、主题、对话框（文件/文件夹/保存）、剪贴板文本、关于信息、Toast 转发、DPI 变化通知 | 200 |
| `app/bridge/viewer_bridge.py` | 看图全部方法/信号（§3.2） | 320 |
| `app/bridge/settings_bridge.py` | 设置全部方法/信号（§3.3） | 260 |
| `app/bridge/shot_bridge.py` | 截图全部方法/信号（§3.4） | 260 |

### 2.4 service（领域逻辑）

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `app/service/__init__.py` | 包标记 | 3 |
| `app/service/image_service.py` | 解码（Pillow + pillow_heif 注册）、EXIF 方向、缩放到 maxEdge、token 缓存（最多 3 张全图）、原图尺寸/色彩空间、旋转/翻转状态、复制像素 | 380 |
| `app/service/folder_service.py` | 目录扫描（非递归/递归）、扩展名白名单、排序（名称/时间/大小）、自然排序 | 140 |
| `app/service/thumbnail_service.py` | 缩略图批处理、LRU（500）、写入 cacheDir、批量返回 dataUrl（小图，base64 可接受） | 180 |
| `app/service/settings_service.py` | 39 项 schema、默认值、加载/校验/迁移、去抖写盘、变更事件、恢复默认、导入导出 | 300 |
| `app/service/shot_service.py` | mss 抓屏、虚拟屏与多显示器几何、逻辑↔物理换算、亮度采样（8 点均值）、临时 PNG 落盘 | 220 |
| `app/service/annotate_service.py` | 把 `Annotation[]` 用 Pillow 画到截图（矩形/椭圆/箭头/直线/马克笔/马赛克/文字/编号/放大镜/裁剪） | 340 |
| `app/service/clipboard_service.py` | 图片进剪贴板（Windows DIB，Qt 原生 `QClipboard.setImage`），文本剪贴板 | 70 |
| `app/service/cache_service.py` | 占用统计、上限清理（按 mtime 最旧）、清空 | 120 |

### 2.5 ui（页面资源）

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `ui/common/tokens.css` | §10.4 全部令牌 + `@font-face` + `:focus-visible` + 滚动条 + `prefers-reduced-motion` | 160 |
| `ui/common/base.css` | 窗口外壳、标题栏、`.win-controls`、按钮 4 类、开关、下拉、分段、菜单、Toast、空状态 | 480 |
| `ui/common/vendor/qwebchannel.js` | 从 PySide6 安装目录拷贝的官方文件（**禁 CDN、禁 qrc 依赖**） | 350 |
| `ui/common/bridge.js` | 连接 QWebChannel，暴露 `Py.call(obj,method,payload)→Promise`、`Py.on(obj,signal,handler)`、`Py.ready` | 110 |
| `ui/common/icons.js` | 30 个图标 path 映射 + `icon(name,size)`（按 §3.1 补偿表自动设 stroke-width） | 150 |
| `ui/common/idle.js` | `IdleController`：五条件判定、`bump()`、`layers++/--`、`busy++/--`、reduced-motion 分支 | 130 |
| `ui/common/components.js` | switch/segment/select/chips/dock/menu/toast 的 DOM 构造与状态机（三个页面共用） | 320 |
| `ui/viewer/viewer.html` | 结构：标题栏 + 空状态 + 看图 + 图库 + 右键菜单 + 信息面板（改自 `01-viewer-A.html`） | 320 |
| `ui/viewer/viewer.css` | 看图/图库/空状态样式（改自原型 style，令牌化） | 620 |
| `ui/viewer/viewer.js` | 状态机、缩放/平移、缩放滑杆、闲置、图库渲染、菜单、拖放、键盘、与 Python 交互 | 620 |
| `ui/settings/settings.html` | 左导航 + 搜索 + 内容区骨架（改自 `04-settings-A1.html`） | 120 |
| `ui/settings/settings.css` | 行式清单、粘性标题、各控件（改自原型） | 420 |
| `ui/settings/schema.js` | **39 项元数据**（页面/分组/标题/描述/键名/控件类型/枚举/单位/只读标记）——从 `04-settings-A1.html` 的 `DATA` 迁移并补充 `key` | 300 |
| `ui/settings/settings.js` | 渲染、搜索过滤（Ctrl+K）、控件双向绑定、快捷键录制、恢复默认、危险项确认 | 520 |
| `ui/shot/shot.html` | 覆盖层结构：底图 `<img>`、选区、四角把手、尺寸标签、两态工具条（改自 `09-shot-C.html`） | 200 |
| `ui/shot/shot.css` | 蒙版、选区、括号、辅助线、工具条两态、自动反色两套变量 | 460 |
| `ui/shot/shot.js` | 框选/移动/缩放、避让、两态切换、标注绘制栈、撤销重做、导出 | 700 |

### 2.6 资源与打包

| 相对路径 | 职责 | 预估行数 |
|---|---|---|
| `resources/icon.ico` | 应用图标（多尺寸 16/24/32/48/64/128/256） | 二进制 |
| `resources/logo.svg` | 标题栏品牌标记（conic 渐变方块） | 20 |
| `resources/fonts/Sora-*.woff2`、`JetBrainsMono-*.woff2`、`NotoSansSC-Subset.woff2` | 见 §9.5 字体策略 | 二进制 |
| `build/letu.spec` | onedir、`--noconsole`、datas 收集 ui/resources/fonts/qwebchannel、`collect-binaries('pillow_heif')`、hiddenimports | 120 |
| `build/build.ps1` | 一键构建 + 产物改名 `乐图_v3.1.1/` | 40 |
| `build/version_info.txt` | 文件版本/产品版本/公司名（exe 属性面板） | 40 |
| `README.md` | 开发态运行、构建、目录说明 | 60 |
| `docs/architecture.md` | 本文 | — |
| `docs/sequence-diagram.mermaid` / `docs/class-diagram.mermaid` | 图源文件 | — |

合计约 **9,000 行**，其中前端 ~5,000、Python ~4,000。

---

## 3. JS ↔ Python 桥接口契约

> 这是最容易出错的地方。**所有字段名以本节为准**，实现时不得自行改名。

### 3.0 通用约定（先读这一节）

**对象注册名**（`channel.registerObject(name, obj)`）：

| 注册名 | Python 类 | 挂载页面 |
|---|---|---|
| `py.app` | `AppBridge` | viewer.html + settings.html（两个页面各一份实例） |
| `py.viewer` | `ViewerBridge` | viewer.html |
| `py.settings` | `SettingsBridge` | settings.html |
| `py.shot` | `ShotBridge` | shot.html |

**统一信封**

```jsonc
// 成功
{ "ok": true, "data": { /* ... */ }, "error": null }
// 失败
{ "ok": false, "data": null,
  "error": { "code": "EDECODE", "message": "无法解码此文件", "detail": "UnidentifiedImageError: ..." } }
```

**错误码**：`EPARAM`（参数非法）/ `ENOENT`（文件不存在）/ `EUNSUPPORTED`（格式不支持）/ `EDECODE`（解码失败）/ `EIO`（读写失败）/ `EPERM`（权限/被占用）/ `EBUSY`（上一次未完成）/ `ECONFLICT`（快捷键冲突）/ `EINTERNAL`（兜底）。

**类型规则**

- Python 侧方法参数**只用 `str`**，内容为 JSON（简单单值可直接传字符串，如 `"dark"`）。装饰器统一 `@Slot(str, result=str)`。
- 复杂返回一律 `json.dumps(..., ensure_ascii=False)`。**不要**直接返回 dict/list（Qt→JS 的嵌套转换在空数组、None、大整数上有边界问题）。
- Python→JS **只用 `Signal(str)`**（pyqtSignal），payload 同信封结构；JS 侧 `JSON.parse`。**不要**用 Property（`@Property` 在 PySide6 的 notify 时序不稳）。
- **命名**：Python `snake_case`，**wire 上一律 `camelCase`**（`models.to_wire()` 负责转换）。布尔用 `true/false`，空值用 `null`，时间用 ISO 8601 UTC 字符串，尺寸/坐标一律**整数**（`round()`），缩放比例用 `float` 保留 3 位。
- **路径**：wire 上一律 Windows 绝对路径，反斜杠**不转义成双反斜杠**（JSON 序列化自动处理）。
- **量大二进制**（截图底图、原图预览）**不走 JSON**：传 `file://` URL（临时文件），见 §3.4 与 §8.6。

**JS 侧调用封装**（`ui/common/bridge.js` 必须提供，三个页面统一用）

```js
Py.ready.then(() => { ... })                       // 等 channel 就绪
const res = await Py.call('viewer', 'openPaths', { paths, mode: 'replace' }); // 自动 JSON 编解码 + 信封拆包 + 异常抛出
Py.on('viewer', 'imageChanged', (payload) => {});  // 订阅 Python 信号
```

`Py.call` 内部：`obj[method](JSON.stringify(payload), cb)`；cb 里 `JSON.parse`；`ok===false` 时 `throw new BridgeError(code,message)`。

---

### 3.1 `py.app`（AppBridge）

| 方法 | 参数 JSON | 返回 data | 调用时机 |
|---|---|---|---|
| `windowControl` | `{action:"minimize"\|"maximize"\|"restore"\|"toggleMaximize"\|"close"}` | `{state:"normal"\|"maximized"\|"fullscreen"}` | 标题栏三键、双击标题栏 |
| `startDrag` | `{}` | `{}` | 标题栏空白区 `pointerdown`（左键） |
| `startResize` | `{edges:"left,top,right,bottom" 的子集}` | `{}` | 页面边缘 6px 内 `pointerdown` |
| `setFullscreen` | `{on:bool}` | `{state}` | F11 / 工具条全屏 / Esc 退出全屏 |
| `openSettings` | `{page:"general"}` 可选 | `{route:"settings", page}` | 右键菜单"设置"、`Ctrl+,` |
| `openViewer` | `{}` | `{route:"viewer"}` | 设置页返回、关闭设置 |
| `pickFiles` | `{multi:bool, filters:"Images (*.jpg;*.png)" , startDir:string\|null}` | `{paths:[string]}`（取消返回空数组） | 空状态"打开图片"、`Ctrl+O`、拖入替换 |
| `pickFolder` | `{startDir:string\|null}` | `{path:string\|null}` | 打开文件夹、设置里选目录 |
| `pickSave` | `{suggestedName:string, startDir:string}` | `{path:string\|null}` | 截图"保存"、另存为 |
| `setTheme` | `{value:"system"\|"dark"\|"light"}` | `{theme:"dark", resolved:"dark"}` | 主题子菜单、设置页主题项（浅色本期置灰） |
| `getAppInfo` | `{}` | `{name,version,build,os,webviewVersion,userDataDir,cacheDir,shotDir}` | 设置"关于"页、启动自检 |
| `copyText` | `{text:string}` | `{}` | 复制路径类操作 |
| `openPath` | `{path:string}` | `{}` | 信息面板"在资源管理器中显示" |
| `notify` | `{level:"info"\|"warn"\|"error", message:string}` | `{}` | 需要**可停留**的错误提示（Toast 只报完成类） |
| `log` | `{level:"debug"\|"info"\|"warn"\|"error", msg:string}` | `{}` | 前端异常上报（`window.onerror` 挂钩） |
| `confirm` | `{title, message, confirmText, danger:bool}` | `{confirmed:bool}` | 取消截图有标注时二次确认、清空缓存 |

| 信号 | payload | 触发 |
|---|---|---|
| `ready` | `{route:"viewer"\|"settings", theme, dpr:float, appInfo}` | `loadFinished` 且 channel 已注入（**JS 初始化唯一入口**） |
| `windowStateChanged` | `{state:"normal"\|"maximized"\|"fullscreen"}` | 最大化/还原/全屏切换（JS 用于给 body 加类、切换舞台内边距 34→24） |
| `themeChanged` | `{theme, resolved}` | 系统主题变化（"跟随系统"时） |
| `dprChanged` | `{dpr:float, screenName}` | 窗口被拖到不同缩放比显示器 |
| `filesDropped` | `{paths:[string], x:int, y:int}` | 原生 drop（见 `drop_webview.py`） |
| `routeChanged` | `{route:"viewer"\|"settings", page?}` | Python 侧切路由（如工具条进入设置） |
| `toast` | `{message, kind:"ok"\|"info"}` | Python 主动报"已复制/已保存" |
| `closeRequested` | `{action:"quit"\|"toTray"}` | 关闭前通知前端做收尾（保存会话） |

---

### 3.2 `py.viewer`（ViewerBridge）

| 方法 | 参数 JSON | 返回 data | 调用时机 |
|---|---|---|---|
| `init` | `{restoreSession:bool}` | `{image:ImageItem\|null, folder:FolderInfo\|null, index:int, total:int, rotation:int, flipped:bool, viewState:{zoomMode,zoom,panX,panY}}` | `py.app.ready` 后第一件事 |
| `openPaths` | `{paths:[string], mode:"replace"\|"append"}` | `{items:[ImageItem], index:int, folder:FolderInfo}` | 打开文件/文件夹/命令行/拖放 |
| `scanFolder` | `{folder:string, recursive:bool, filter:{exts:[string]}\|null, sort:"name"\|"mtime"\|"size"}` | `{items:[ImageItem], folder:FolderInfo}` | 打开文件夹、图库切换排序 |
| `getImageData` | `{path:string, maxEdge:int, kind:"preview"\|"full"}` | `{token:string, url:string, naturalWidth:int, naturalHeight:int, displayWidth:int, displayHeight:int, orientation:int, downscaled:bool, decodeMs:int}` | 切到某张图、缩放超阈值时换全图 |
| `getOriginalSize` | `{path:string}` | `{width, height, format, mode, hasAlpha:bool}` | 信息面板、1:1 判定 |
| `getInfo` | `{path:string}` | `{name, path, sizeBytes, width, height, format, colorSpace, exif:{camera, lens, iso, aperture, shutter, focal, takenAt}\|null}` | `I` 信息浮层、看图顶部信息条 |
| `goTo` | `{index:int}` | `{index, image:ImageItem, rotation:int, flipped:bool}` | 上一张/下一张、图库点选、方向键 |
| `getThumbnails` | `{paths:[string], size:int, offset:int, limit:int}` | `{thumbs:[{path, dataUrl, width, height, failed:bool}]}` | 图库滚动（分批 40 个/次） |
| `rotate` | `{dir:"cw"\|"ccw"}` | `{rotation:int, flipped:bool}` | `R` / `Shift+R` / 工具条旋转 |
| `flip` | `{}` | `{rotation:int, flipped:bool}` | `F` / 工具条翻转 |
| `setViewState` | `{zoomMode:"fit"\|"actual"\|"free", zoom:float, panX:float, panY:float}` | `{}` | 缩放/平移变化后 **400ms 去抖**上报（仅用于会话恢复） |
| `copyCurrent` | `{}` | `{width, height}` | `Ctrl+C` / 右键"复制图片" |
| `saveAs` | `{path:string, rotation:int, flipped:bool}` | `{path:string}` | 右键"另存为"（应用旋转/翻转） |
| `preloadNeighbors` | `{paths:[string]}` | `{}` | 切图后异步预热前后 N 张（N 来自设置） |
| `clearSession` | `{}` | `{}` | 关闭所有图片（Esc 到最后一层） |
| `enterGallery` | `{}` | `{folder:FolderInfo, total:int}` | `T` / 工具条"图库" |

`ImageItem` wire 结构（**唯一来源 `models.ImageItem.to_wire()`**）：

```jsonc
{ "path":"D:\\Pics\\a.jpg", "name":"a.jpg", "ext":"jpg", "sizeBytes":14890624,
  "width":6016, "height":4016, "mtime":1764500000.0,
  "format":"JPEG", "colorSpace":"Display P3", "isRaw":false,
  "ok":true, "error":null }
```

| 信号 | payload | 触发 |
|---|---|---|
| `itemsChanged` | `{items:[ImageItem], index:int, folder:FolderInfo}` | openPaths / scanFolder 完成 |
| `imageChanged` | `{image:ImageItem, index:int, total:int, rotation:int, flipped:bool}` | 索引变化（含首张） |
| `imageDataReady` | `{token, url, displayWidth, displayHeight, downscaled, decodeMs}` | 异步解码完成（**主链路：先占位再刷图**） |
| `imageDataFailed` | `{path, code, message}` | 解码失败（占位 + 行内错误文案） |
| `rotationChanged` | `{rotation:int, flipped:bool}` | 旋转/翻转后 |
| `infoReady` | `{info:ImageInfo}` | getInfo 完成 |
| `thumbsChunk` | `{thumbs:[...], offset:int, done:bool}` | 缩略图批次到达 |
| `folderChanged` | `{folder:FolderInfo}` | 目录/排序变化 |
| `busyChanged` | `{busy:bool, reason:"decode"\|"scan"\|"thumb"}` | 加载态（JS 用它 +1/−1 闲置计时器的 busy 计数） |

---

### 3.3 `py.settings`（SettingsBridge）

| 方法 | 参数 JSON | 返回 data | 调用时机 |
|---|---|---|---|
| `load` | `{}` | `{values:{...39 键...}, meta:{schemaVersion, defaults:{...}, enums:{...}, paths:{cacheDir, shotDir, userDataDir}, cacheUsageBytes, assocRegistered:[string], updateLastChecked:string\|null}}` | settings.html `py.app.ready` 后 |
| `set` | `{key:string, value:any, origin:"ui"}` | `{key, value, effects:[string]}` | 任一控件改动（**即时生效**） |
| `setMany` | `{patch:{key:value,...}}` | `{values:{...}, effects:[...]}` | 恢复默认、导入配置 |
| `reset` | `{scope:"all"\|"page", page:string\|null}` | `{values:{...}, effects:[...]}` | "恢复默认" |
| `pickDirectory` | `{key:"cacheDir"\|"screenshotDir", current:string}` | `{path:string\|null, value:string}` | 路径行"更改" |
| `getCacheUsage` | `{}` | `{bytes:int, count:int, limitBytes:int}` | 性能页进入、"清空"后刷新 |
| `clearCache` | `{}` | `{freedBytes:int, bytes:int, count:int}` | "清空"按钮（**危险，前端先 confirm**） |
| `setDefaultApps` | `{exts:[string], enable:bool}` | `{ok:bool, registered:[string], needElevation:bool}` | "设为默认"按钮（写 HKCU，无需提权） |
| `exportConfig` | `{path:string}` | `{path:string}` | 关于页"导出配置" |
| `importConfig` | `{path:string}` | `{values:{...}, effects:[...]}` | 关于页"导入配置" |
| `checkUpdate` | `{}` | `{hasUpdate:bool, latest:string, checkedAt:string}` | "检查"按钮（v1 返回 no-update + 记录时间） |
| `beginHotkeyRecord` | `{key:"keyOpen"\|"keyPrevNext"\|"keyFitWindow"\|"keyScreenshot"}` | `{ok:bool, current:string}` | 点键帽 → 进入录制态（前端显示"按下按键…"） |
| `cancelHotkeyRecord` | `{}` | `{}` | Esc / 点击别处 |

`effects` 是字符串枚举，前端据此做局部刷新：`"theme"` `"tray"` `"hotkey"` `"viewerReload"` `"canvasBg"` `"overlayOpacity"` `"autoHide"` `"afterShot"` `"cacheDir"` `"restartHint"`。

| 信号 | payload | 触发 |
|---|---|---|
| `valuesChanged` | `{values:{...}, changedKeys:[string], origin:"tray"\|"menu"\|"hotkey"\|"external"}` | 设置被页面之外的入口改动（托盘切主题、菜单切主题） |
| `hotkeyRecorded` | `{key:string, combo:string}` | 录制成功（前端把键帽替换成新值） |
| `hotkeyRecordFailed` | `{key:string, reason:"conflict"\|"reserved"\|"timeout", combo:string}` | 冲突/被系统占用 → 前端标红该行 |
| `cacheChanged` | `{bytes, count}` | 清理完成 / 后台统计完成 |
| `applyFailed` | `{key, code, message}` | 某项生效失败（如目录不可写）→ 该行回滚 + 行内错误 |

---

### 3.4 `py.shot`（ShotBridge）

> 覆盖层是独立窗口、独立页面、独立 profile 会话；进入时主窗口 hide，退出时 show。

| 方法 | 参数 JSON | 返回 data | 调用时机 |
|---|---|---|---|
| `beginSession` | `{trigger:"hotkey"\|"menu"\|"toolbar"}` | `{ok:bool, virtualRect:{x,y,w,h}, scale:float, monitors:[{name,x,y,w,h,scale}], imageUrl:string, imageWidth:int, imageHeight:int, hint:"drag"}` | 覆盖层 `py.app.ready` 后立即调用（**抓屏在此刻完成**） |
| `updateSelection` | `{x:int,y:int,w:int,h:int}`（覆盖层逻辑 px） | `{physical:{x,y,w,h}, scale:float, bgLuma:float, toolbarTheme:"dark"\|"light", pixelWidth:int, pixelHeight:int}` | 选区任何变化（**指针抬起后**才调用，拖动中不调，避免每帧 IPC） |
| `getToolbarTheme` | `{x,y,w,h}` | `{bgLuma, toolbarTheme}` | 选区移动结束时（可与 updateSelection 合并） |
| `commit` | `{action:"copy"\|"save"\|"pin", rect:{x,y,w,h}, annotations:[Annotation], scale:float, savePath:string\|null}` | `{ok, path:string\|null, bytes:int, pinId:string\|null}` | 点"复制/完成/保存/贴图" |
| `cancel` | `{hasAnnotations:bool}` | `{}` | Esc（有标注时 Python 先 `confirm`） |
| `pickSavePath` | `{suggestedName:string}` | `{path:string\|null}` | 点"保存"且未设默认目录 |
| `closePin` | `{pinId:string}` | `{}` | 贴图窗口关闭 |

`Annotation` wire 结构见 §4.4。

| 信号 | payload | 触发 |
|---|---|---|
| `sessionStarted` | `{virtualRect, scale, imageUrl, imageWidth, imageHeight}` | 抓屏完成、底图可显示 |
| `themeSwitched` | `{toolbarTheme:"dark"\|"light", bgLuma:float}` | 自动反色（§7.6）判定变化 |
| `committed` | `{action, path:string\|null, bytes:int}` | 导出完成（前端 Toast"已复制/已保存到 …"） |
| `sessionEnded` | `{reason:"done"\|"cancelled"}` | 覆盖层即将销毁 → 前端停掉所有计时器 |
| `error` | `{code, message}` | 抓屏失败（多屏权限/独占全屏游戏） |

---

## 4. 数据结构

### 4.1 `ImageItem`

```python
@dataclass(slots=True)
class ImageItem:
    path: str                 # 绝对路径
    name: str                 # 文件名（含扩展名）
    ext: str                  # 小写无点：jpg png heic avif tif webp gif bmp psd raw...
    size_bytes: int = 0
    width: int | None = None  # 未经探测时为 None（列表阶段不逐张解码）
    height: int | None = None
    mtime: float = 0.0
    format: str | None = None      # "JPEG" / "HEIC" / "PNG" ...
    color_space: str | None = None # "sRGB" / "Display P3" / "Adobe RGB"
    is_raw: bool = False
    ok: bool = True
    error: str | None = None
```
wire：`path,name,ext,sizeBytes,width,height,mtime,format,colorSpace,isRaw,ok,error`

### 4.2 `FolderInfo`

```python
@dataclass
class FolderInfo:
    path: str | None
    name: str            # 目录名，无目录时 "未命名"
    total: int           # 项目数
    total_bytes: int
    sort: str            # "name" | "mtime" | "size"
    recursive: bool
```
wire：`path,name,total,totalBytes,sort,recursive`

### 4.3 `Settings`：39 项全表

**持久化文件**：`%APPDATA%\Letu\settings.json`

```jsonc
{ "schemaVersion": 1,
  "values": { /* 33 个可写键 */ },
  "windowState": { "route":"viewer", "viewer":{"x":..,"y":..,"w":1280,"h":800,"maximized":false},
                   "settings":{"x":..,"y":..,"w":1080,"h":740,"maximized":false},
                   "lastFile":"D:\\Pics\\a.jpg", "lastIndex":2, "viewState":{"zoomMode":"fit","zoom":1.0,"panX":0,"panY":0} }
}
```

| # | 页 | 行标题（UI） | 键名 | 类型 | 默认值 | 控件 | R/W |
|---|---|---|---|---|---|---|---|
| 1 | 通用 | 语言 | `language` | enum | `"system"` | 下拉 | RW |
| 2 | 通用 | 主题 | `theme` | enum | `"dark"` | 分段 | RW |
| 3 | 通用 | 无边框窗口 | `framelessWindow` | bool | `true` | 开关 | RW |
| 4 | 通用 | 启动时恢复上次会话 | `restoreLastSession` | bool | `true` | 开关 | RW |
| 5 | 通用 | 滚轮切换图片 | `wheelSwitchImage` | bool | `true` | 开关 | RW |
| 6 | 通用 | 双击标题栏最大化 | `doubleClickTitlebarMaximize` | bool | `true` | 开关 | RW |
| 7 | 通用 | 关闭主窗口时 | `closeAction` | enum | `"quit"` | 下拉 | RW |
| 8 | 外观 | 背景 | `canvasBackground` | enum | `"black"` | 分段 | RW |
| 9 | 外观 | 图片描边 | `imageBorder` | bool | `false` | 开关 | RW |
| 10 | 外观 | 圆角预览 | `imageRounded` | bool | `true` | 开关 | RW |
| 11 | 外观 | 工具栏自动隐藏 | `autoHideToolbar` | bool | `true` | 开关 | RW |
| 12 | 外观 | 浮层不透明度 | `overlayOpacity` | int 20–100 | `78` | 滑杆+数值 | RW |
| 13 | 外观 | 显示 EXIF 浮层 | `showExifOverlay` | bool | `true` | 开关 | RW |
| 14 | 图片处理 | HEIC / HEIF | `heicEnabled` | bool | `true` | 开关 | RW |
| 15 | 图片处理 | AVIF | `avifEnabled` | bool | `true` | 开关 | RW |
| 16 | 图片处理 | RAW | `rawEnabled` | bool | `true` | 开关 | RW |
| 17 | 图片处理 | PSD 分层预览 | `psdFlattened` | bool | `false` | 开关 | RW |
| 18 | 图片处理 | 缩放算法 | `scaleAlgorithm` | enum | `"lanczos"` | 下拉 | RW |
| 19 | 图片处理 | 色彩管理 | `colorManagement` | enum | `"display"` | 下拉 | RW |
| 20 | 性能 | 缓存位置 | `cacheDir` | path | `%APPDATA%\Letu\Cache` | 路径+按钮 | RW |
| 21 | 性能 | 磁盘占用上限 | `cacheLimitGB` | int 1–100 | `5` | 数字+滑杆 | RW |
| 22 | 性能 | 当前占用 | `cacheUsageBytes` | int | `0` | 只读文本 | **RO** |
| 23 | 性能 | 硬件加速 | `hardwareAcceleration` | bool | `true` | 开关 | RW |
| 24 | 性能 | 预加载相邻图片 | `preloadNeighbors` | int 0–10 | `3` | 数字 | RW |
| 25 | 动作 | 双击图片 | `doubleClickCanvas` | enum | `"toggleFitActual"` | 下拉 | RW |
| 26 | 动作 | 拖入文件时 | `dropBehavior` | enum | `"append"` | 下拉 | RW |
| 27 | 动作 | 单击空白区域 | `clickBlankArea` | enum | `"none"` | 下拉 | RW |
| 28 | 动作 | 打开图片 | `keyOpen` | keystr | `"Ctrl+O"` | 键帽组（可录制） | RW |
| 29 | 动作 | 上一张 / 下一张 | `keyPrevNext` | keystr | `"Left\|Right"` | 键帽组（可录制） | RW |
| 30 | 动作 | 适应窗口 | `keyFitWindow` | keystr | `"0"` | 键帽组（可录制） | RW |
| 31 | 动作 | 截图标注 | `keyScreenshot` | keystr | `"Ctrl+Shift+S"` | 键帽组（可录制） | RW |
| 32 | 文件关联 | 默认打开方式 | `assocRegistered` | str[] | `["jpg","png","webp","gif","bmp","tif","heic","avif"]` | 按钮（设为默认） | **RO**（真值在注册表） |
| 33 | 文件关联 | 右键菜单 | `explorerContextMenu` | bool | `true` | 开关 | RW |
| 34 | 文件关联 | 文件夹缩略图 | `folderThumbnail` | bool | `true` | 开关 | RW |
| 35 | 扩展功能 | 截图工具 | `screenshotTool` | bool | `true` | 开关 | RW |
| 36 | 扩展功能 | 截图后 | `afterShot` | enum | `"copy"` | 分段 | RW |
| 37 | 扩展功能 | 默认保存位置 | `screenshotDir` | path | `%USERPROFILE%\Pictures\Screenshots` | 路径+按钮 | RW |
| 38 | 关于 | 检查更新 | `updateLastChecked` | isostr | `null` | 按钮（检查） | **RO**（写入时间戳） |
| 39 | 关于 | 参与体验计划 | `experienceProgram` | bool | `false` | 开关 | RW |

**枚举取值（wire 值必须与 UI 文案解耦，前端用映射表显示中文）**

```python
ENUMS = {
  "language":        ["system","zh-CN","zh-TW","en","ja"],           # 跟随系统/简体中文/繁體中文/English/日本語
  "theme":           ["system","dark","light"],                       # 跟随系统/深色/浅色(本期禁用)
  "closeAction":     ["quit","tray","ask"],                           # 退出程序/最小化到托盘/每次询问
  "canvasBackground":["black","charcoal","dominant"],                 # 深黑/炭灰/取图片主色
  "scaleAlgorithm":  ["nearest","bilinear","bicubic","lanczos"],      # 最近邻/双线性/双三次/Lanczos
  "colorManagement": ["off","display","srgb","p3"],                   # 关闭/跟随显示器/强制 sRGB/强制 Display P3
  "doubleClickCanvas":["toggleFitActual","fullscreen","none"],
  "dropBehavior":    ["replace","append","newWindow"],                # 替换当前/追加到列表/新建窗口打开
  "clickBlankArea":  ["none","backToGallery","closeImage"],
  "afterShot":       ["copy","save","both"],                          # 复制到剪贴板/保存到文件/两者都做
}
```

**校验规则**：未知 key 丢弃并记 warn；枚举越界回落默认；int 超范围 clamp；path 目录不存在 → 返回 `applyFailed` 且回滚；`schemaVersion` 不匹配走 `migrate()`。

### 4.4 `Annotation`（截图标注）

坐标系：**相对选区左上角，单位是覆盖层逻辑 CSS px**（Python 拿到后统一 `× scale` 换算到物理像素再绘制）。相机无关，纯 2D。

```jsonc
{
  "id": "a_7",                                  // 前端生成，用于撤销/重做定位
  "type": "rect",                               // rect|ellipse|line|arrow|marker|mosaic|text|number|zoom|crop
  "points": [[12.0, 30.5], [180.0, 96.0]],      // 见下表：每种类型的点语义
  "color": "#F0B429",                           // 默认琥珀；文字/马赛克可不同
  "width": 2.0,                                 // 线宽（px，逻辑）
  "opacity": 1.0,                               // 0–1
  "fill": false,                                // 仅 rect/ellipse
  "text": null,                                 // 仅 text
  "fontSize": 14,                               // 仅 text
  "value": null,                                // 仅 number：1,2,3…
  "extra": {}                                   // 预留：mosaic.blockSize / arrow.headSize
}
```

| type | points 语义 | 必填字段 | 绘制规则（Pillow） |
|---|---|---|---|
| `rect` | `[[x1,y1],[x2,y2]]` 对角 | width, fill | `ImageDraw.rectangle`，`width=max(1,round(width*scale))` |
| `ellipse` | `[[x1,y1],[x2,y2]]` 外接框 | width, fill | `ellipse` 同上 |
| `line` | `[[x1,y1],[x2,y2]]` | width | `line`，`joint="curve"` |
| `arrow` | `[[x1,y1],[x2,y2]]` 尾→头 | width | 线 + 两条 30° 翼线，head = `max(8, width*4)` |
| `marker` | 折线点列（≥2） | width=24, opacity=.40 | 先画到 RGBA 图层再 `alpha_composite`，`line` + 圆头 |
| `mosaic` | 笔刷中心点列 | extra.blockSize=10 | 逐点取对应区域 → `resize(1/block)` → `resize(原尺寸, NEAREST)`，圆形蒙版贴回 |
| `text` | `[[x,y]]` 左上基线 | text, fontSize, color | `textbbox` 量宽 → 先画 30% 黑影底 → `text` |
| `number` | `[[x,y]]` 圆心 | value | 实心琥珀圆 r=12 + 深色数字（等宽字体） |
| `zoom` | `[[x,y]]` 圆心 + `extra.radius` | extra.zoom=2 | 取圆内区域 `resize(2×, LANCZOS)` 贴回，外描 1.5px 琥珀环 |
| `crop` | 不落盘 | — | **不参与栅格化**：在 commit 前改变 `rect`（只保留最后一次） |

**撤销栈**：前端存 `Annotation[][]` 快照数组，上限 **50**（§7.4），`R` 重置编号计数。Python 不参与撤销。

### 4.5 `ShotState`（Python 侧，仅用于导出）

```python
@dataclass
class ShotState:
    virtual_rect: Rect          # 物理像素，虚拟屏原点（可为负）
    scale: float                # 偏移量 = devicePixelRatio
    selection_logical: Rect     # 覆盖层逻辑 px
    selection_physical: Rect    # = selection_logical * scale（round）
    bg_luma: float              # 0–1，采样 8 点均值
    toolbar_theme: str          # "dark" | "light"
    annotations: list[Annotation]
    action: str                 # copy | save | pin
    save_path: str | None
```

### 4.6 `Rect`

```python
@dataclass(slots=True)
class Rect:
    x: int; y: int; w: int; h: int
    def to_wire(self) -> dict: return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}
```

---

## 5. 关键流程时序

> 图源同时写入 `docs/sequence-diagram.mermaid`。

### 5.1 启动 → 空状态 → 打开文件 → 显示图片

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant Q as QApplication/shell
    participant W as MainWindow
    participant H as WebHost(viewer)
    participant J as viewer.js
    participant B as ViewerBridge
    participant S as ImageService

    U->>Q: 双击 乐图.exe / 带文件参数
    Q->>Q: setHighDpiScaleFactorRoundingPolicy(PassThrough)
    Q->>Q: 单实例检测(QLocalServer) → 首实例继续
    Q->>W: 构造(读 settings.json + windowState)
    W->>H: 建 profile+view, setWebChannel(装 app/viewer 对象), load file://ui/viewer/viewer.html
    H-->>H: loadFinished → 发 py.app.ready
    W->>W: show()（loadFinished 后再 show，避免白闪）
    J->>B: Py.call('viewer','init',{restoreSession})
    B->>S: 恢复上次文件/索引（若开启）
    S-->>B: image|None
    B-->>J: {image:null,...} → 渲染空状态（插画/标题/格式徽章/主按钮/提示）
    U->>J: 点「打开图片」
    J->>J: Py.call('app','pickFiles')
    J->>B: Py.call('viewer','openPaths',{paths,mode:'replace'})
    B->>S: 扫描同级目录 + 建 ImageItem 列表 + 排序
    B-->>J: 信号 itemsChanged {items,index,folder}
    B-->>J: 信号 imageChanged {image,index,total}
    J->>J: 切到「看图」态，插占位(低清/纯色)，启动闲置计时
    J->>B: Py.call('viewer','getImageData',{path,maxEdge:视口×dpr×1.2})
    B->>S: 异步解码(QThreadPool, token)
    S-->>B: PIL.Image(已按 EXIF 方向转正)
    S->>S: 存临时 PNG(cacheDir/tmp) → file:// URL
    B-->>J: 信号 imageDataReady {token,url,...}
    J->>J: <img src=url> onload → 计算 fit 缩放 → 首帧淡入(.45s --ease)
    J->>B: setViewState(去抖400ms) + preloadNeighbors
```

### 5.2 缩放链路（滚轮 / 滑杆 / 按钮 / 键盘 / JSPY 同步）

缩放**在 JS 内完成**（Python 只存会话状态），因为视口尺寸与 `object-fit` 只有渲染层知道。

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant J as viewer.js(ZoomCtl)
    participant D as dock DOM
    participant B as ViewerBridge

    Note over J: 状态 {mode:fit|actual|free, zoom:1.0, anchor:{x,y}}
    U->>J: 滚轮 (wheel, deltaY)
    J->>J: 命中"滚轮切换图片"设置? 否→缩放<br/>zoom *= (1 ± 0.1)^n, clamp[0.05,8.0]
    J->>J: mode='free', 记录锚点在图片坐标系<br/>换 transform: translate(tx,ty) scale(z)
    J->>D: 更新标签 100%→115%（tabular-nums，不抖动）
    J->>D: 滑杆 value = mapZoomToSlider(z)  // 25%–800% 对数刻度
    J->>J: idle.bump() + busy++（有动画）→ transitionend 后 busy--
    J->>B: setViewState(去抖 400ms)

    U->>J: 拖动滑杆 / 点 − 100% + / 按 +− 键 / 按 1 或 0 / Space
    J->>J: 同一 applyZoom(z, anchor=图片中心)
    J->>D: 同步标签 + 滑杆位置 + "适应/1:1"按钮激活态
    J->>B: setViewState(去抖)

    U->>J: 按 Space（fit ⇄ actual）
    J->>J: mode = (mode==='fit') ? 'actual' : 'fit'
    J->>J: fit → zoom = min(vw/iw, vh/ih)；actual → zoom = 1/dpr
    J->>D: 重置按钮激活态、动画 240ms

    Note over J,B: Python→JS 只有两条路径：<br/>① 切图后 imageChanged → 重置为 fit<br/>② 会话恢复 viewState → 首帧应用
    B-->>J: imageChanged → resetZoom('fit')
```

**缩放范围两处数字不一致，按此处理**：滑杆/百分比显示 **25%–800%**（PRD）；滚轮与 `+/-` 键 clamp **5%–800%**（§5.4）。即允许滑杆区间外的自由缩放，滑杆把手吸附在端点。已在 §10 待明确中记录。

### 5.3 截图全流程

```mermaid
sequenceDiagram
    autonumber
    participant HK as Hotkey(RegisterHotKey)
    participant W as MainWindow
    participant O as OverlayWindow
    participant S as ShotService(mss)
    participant J as shot.js
    participant A as AnnotateService
    participant C as Clipboard

    HK->>W: Ctrl+Shift+S（或托盘/工具条）
    W->>W: 记住当前路由 + hide()
    W->>O: 建覆盖层(虚拟屏 geometry, Tool|OnTop)
    O->>O: load shot.html（同一 profile，新 channel: app+shot）
    J->>J: py.app.ready
    J->>J: Py.call('shot','beginSession')
    S->>S: mss.grab(全部显示器) → 拼虚拟屏位图（物理像素）
    S->>S: 写临时 PNG → file:// URL；采样 8 点亮度
    S-->>J: {imageUrl, virtualRect, scale, monitors}
    J->>J: <img> 铺满 + 蒙版；显示"按住拖拽框选"

    U->>J: 拖拽 → create/move/resize（pointer events, shot-core.js 逻辑）
    J->>J: hasSel=true；四角括号 + 三等分线 + 尺寸标签(1760×1060)
    J->>J: 工具条避让：下方→上方→选区内右下→边缘内缩8
    J->>J: 本地采样外圈亮度(取底图 canvas 像素) → toolbarTheme
    J->>J: pointerup → Py.call('shot','updateSelection',{x,y,w,h})

    alt 收起态直接复制
      U->>J: 点「复制」(琥珀主按钮)
      J->>J: Py.call('shot','commit',{action:'copy',rect,annotations:[],scale})
      S->>A: 无标注 → 直接 crop 物理像素
      A->>C: QClipboard.setImage
      A-->>J: committed {action:'copy'}
      J->>J: Toast「已复制到剪贴板」→ 250ms 后 sessionEnded
    else 展开态标注后完成
      U->>J: 点「标注」→ bar.expanded（圆角 999→12，位置不跳）
      U->>J: 选矩形/箭头/画笔/文字/高亮/马赛克 → 在 canvas 层绘制
      J->>J: 每次落笔 push 快照（≤50）；撤销/重做弹栈
      U->>J: 点「完成」(唯一琥珀主按钮)
      J->>J: Py.call('shot','commit',{action:'copy',rect,annotations,scale})
      S->>S: crop 物理像素底图
      S->>A: rasterize(annotations, scale)
      A-->>S: 合成图
      S->>C: 写剪贴板
      A-->>J: committed
    end
    O->>W: sessionEnded → 销毁覆盖层 → W.show() 恢复路由
```

**坐标换算法则（必须只此一套）**

1. `mss` 返回的是**物理像素**，虚拟屏左上可能是负坐标（副屏在左/上）。
2. 覆盖层窗口 geometry 用**逻辑像素**：`logical = physical / screen.devicePixelRatio()`，按**选区中心所在显示器**的 scale 换算（单一窗口跨混合 DPI 时唯一可行方案）。
3. 页面内 CSS px = 覆盖层逻辑 px（页面无缩放）。因此 `selection_logical` 直接来自 DOM。
4. `commit` 时 Python 用**同一个 `scale`**（`updateSelection` 返回的那个）算物理矩形：`px = round(logical * scale) + monitorOffset`。
5. 页面绝不自行把逻辑 px 乘 scale 后当物理像素用；Python 也绝不用第二套 scale 重算。

### 5.4 设置变更 → 持久化 → 即时生效

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant J as settings.js
    participant B as SettingsBridge
    participant S as SettingsService
    participant F as settings.json
    participant V as viewer.js
    participant SH as shell(Tray/Hotkey/Window)

    U->>J: 点开关 / 选下拉 / 拖滑杆
    J->>J: 乐观更新 DOM（不等后端）
    J->>B: Py.call('settings','set',{key:'overlayOpacity',value:78,origin:'ui'})
    B->>S: set(key,value)
    S->>S: 校验 + clamp + 记录 changed
    S->>F: 写盘（300ms 去抖，退出时 flush）
    S-->>B: {key,value,effects:['overlayOpacity']}
    B->>SH: 按 effects 派发（本例：前端 CSS 变量）
    B-->>J: {key,value,effects}
    J->>J: 应用 effects（CSS 变量 --glass-bg alpha / 重渲染）
    alt 影响其它页面/系统
      S->>V: 信号 valuesChanged({changedKeys,origin:'external'})（经各 WebHost 广播）
      S->>SH: theme→DWM+托盘图标；hotkey→重新注册；autoHide→viewer 读取
    end
    alt 生效失败
      B-->>J: applyFailed {key,code,message} → 该行回滚 + 行内红字
    end
```

**effects → 动作映射表**

| effect | Python 侧动作 | JS 侧动作 |
|---|---|---|
| `theme` | DWM 边框色、托盘图标、广播 `app.themeChanged` | 换 `<html data-theme>`；浅色项置灰提示 |
| `overlayOpacity` | — | 设 `--glass-alpha` 变量（78→.78） |
| `canvasBg` | — | 换舞台底色（`--canvas` 或主色模式） |
| `autoHide` | — | `idle.enabled = value` |
| `hotkey` | 注销/重注册 RegisterHotKey，冲突则回滚并 `hotkeyRecordFailed` | 更新键帽显示 |
| `viewerReload` | 广播 `valuesChanged` | viewer 重读 `imageBorder/imageRounded/exif` |
| `afterShot` / `cacheDir` | 更新 shot/cache service 配置 | 提示文案 |
| `tray` | 托盘菜单勾选状态 | — |
| `restartHint` | — | 该行下方出现"重启后生效"灰字（v1 仅 `language` 用到） |

---

## Part B · 任务分解与实施约定

> §6 任务列表 → §7 共享约定 → §8 令牌映射 → §9 打包 → §10 风险 → §11 验收

## 6. 任务列表

**上限 5 个任务**，每个 ≥3 文件，按依赖排序。T02/T03/T04 在 T01 完成后**可并行**（这是排期关键）。

### T01 · 项目骨架、设计令牌与无边框外壳　`P0`

- **涉及文件**：`main.py`、`requirements.txt`、`app/__init__.py`、`app/config.py`、`app/paths.py`、`app/logging_setup.py`、`app/models.py`（先落 `BridgeError`/`Rect`/`ImageItem` 骨架）、`app/shell/frameless_window.py`、`app/shell/main_window.py`、`app/bridge/decorator.py`、`app/bridge/web_host.py`、`app/bridge/app_bridge.py`、`ui/common/tokens.css`、`ui/common/base.css`、`ui/common/vendor/qwebchannel.js`、`ui/common/bridge.js`、`ui/common/icons.js`、`ui/common/components.js`、`ui/viewer/viewer.html`（只做标题栏+空状态骨架）、`ui/viewer/viewer.css`（只做外壳+空状态）、`build/letu.spec`（骨架）
- **依赖**：无
- **验收标准**
  1. `python main.py` 出 1280×800 深色窗口：DWM 圆角 13、双层阴影、1px 6% 白内描边；**无白色闪屏**（loadFinished 后再 show，`page.setBackgroundColor(#17191B)`）。
  2. 标题栏：左键拖动窗口（`startSystemMove`）、双击最大化/还原（`doubleClickTitlebarMaximize` 生效时）、三键 hover/active 与 §4.2/§4.10 一致、关闭键整块变红无渐变。
  3. 窗口四边/四角 6px 内可拖拽缩放（`startSystemResize`），光标形状正确；最大化后不再有 8px 溢出（`changeEvent` 修正），且 `minimumSize` 生效（760×520）。
  4. `tokens.css` 与 §10.4 完全一致（含 `--ease`、`--sh-win`、`--glass-*`）；`:focus-visible` 外环 2px `rgba(240,180,41,.55)` offset 2px；`prefers-reduced-motion` 分支存在。
  5. `Py.call / Py.on / Py.ready` 可用：空状态点「打开图片」能拿到 `pickFiles` 返回的路径数组（先只 `console.log`）。
  6. `paths.resource_path()` 在开发态与模拟 frozen（`sys.frozen=True` + 假 `_MEIPASS`）下都能定位 `ui/viewer/viewer.html`。
  7. 异常不崩：桥方法抛异常 → JS 收到 `{ok:false,error}`，日志有堆栈。
  8. `F12` 仅开发态开 devtools。

### T02 · 看图主链路（打开/显示/缩放/切换/图库）　`P0`

- **涉及文件**：`app/models.py`（补全 `ImageItem/FolderInfo/ImageInfo`）、`app/service/image_service.py`、`app/service/folder_service.py`、`app/service/thumbnail_service.py`、`app/bridge/viewer_bridge.py`、`app/shell/drop_webview.py`、`ui/common/idle.js`、`ui/viewer/viewer.html`、`ui/viewer/viewer.css`、`ui/viewer/viewer.js`
- **依赖**：T01
- **验收标准**
  1. 四种入口都能打开：按钮/`Ctrl+O`、命令行参数、拖放文件夹/多文件、图库点选。列表按设置排序，索引正确显示 `03 / 128`。
  2. 空状态五步顺序（插画 66×66 r15 → 23px 标题 → 格式徽章 → h38 主按钮 → 提示含 kbd）与原型一致；拖放悬停有高亮态。
  3. 缩放：滚轮（锚点不跳）、滑杆（hover 才展开 78px）、`+ −`（10% 步进）、`1/0`、`Space`、`适应/1:1` 按钮全部生效且互相同步；`30.23% → 30.2%` 用 `tabular-nums` 不抖。
  4. `R/Shift+R/F` 旋转翻转即时可见（CSS transform，不写回文件）；切图后重置为 fit。
  5. 闲置隐藏：满足 §5.2 五条件才淡出（2.6s + 350ms）；mousemove/滚轮/按键/聚焦按钮/浮层打开/动画中都会唤回并重置；`autoHideToolbar=false` 时常显。
  6. 图库：chips 筛选、网格尺寸、列数按 `floor((w-60+14)/(168+14))` clamp[2,8]、hover 上移 3px + 琥珀描边、`T` 键进出。
  7. 右键菜单 6 项 + 主题子菜单（圆点琥珀 + 8px 光晕），边界翻转（右缘左弹、底缘上弹）。
  8. 100MP 图片不卡死：解码在 worker，先出低清占位；连续快速翻 20 张不崩、不串图（token 校验）。
  9. HEIC 可开（`pillow_heif.register_heif_opener()`），EXIF 方向正确（竖拍不出横图）。
  10. `Ctrl+C` 复制当前图（含旋转），Toast「已复制」。

### T03 · 设置界面（8 页 39 项 + 持久化即时生效）　`P0`

- **涉及文件**：`app/service/settings_service.py`、`app/bridge/settings_bridge.py`、`ui/settings/schema.js`、`ui/settings/settings.html`、`ui/settings/settings.css`、`ui/settings/settings.js`、`app/shell/dialogs.py`（原生目录/确认对话框封装）
- **依赖**：T01
- **验收标准**
  1. 左导航 3 组 8 页（偏好 5 / 系统 2 / 其他 1），导航项 h34 r6 左内距 9 gap 9，激活项左侧 2px 琥珀竖条上下各缩进 7px；分组标签 9.5px 大写 `.10em`；"关于"带版本徽章。
  2. 39 项全部渲染，键名/默认值/控件类型与 §4.3 表**逐项对齐**；每行三段式（12.5px 标题 → 11px 描述上距 3 → 右侧控件），min-h 56、内距 13/15、gap 18；最后一行去底边框。
  3. 粘性标题（19px + 11.5px 描述 + 1px 分隔线，滚动吸顶并叠 `#17191B`→透明渐变）。
  4. 搜索：`Ctrl+K` 聚焦、即时过滤导航项、无结果原位显示「未找到匹配项」+「清除搜索」、`Esc` 清空、`↓` 进列表。**只匹配页面名与设置项标题，不匹配描述**。
  5. 7 种控件可用：开关(38×21/knob15/位移18/240ms)、下拉(h32 min-w112 右内距26)、分段(外h30内h26)、滑杆+数值(轨道h2)、路径+按钮、键帽组、文字/危险按钮。
  6. 所有改动即时生效：改主题立刻换肤、改不透明度立刻变、改快捷键立刻重注册；左栏底部常驻「● 所有更改即时生效」。
  7. `settings.json` 落盘正确（去抖 300ms，退出 flush），重启后全部保持；`%APPDATA%\Letu\settings.json` 手工删掉后能回默认值不报错。
  8. 快捷键录制：点键帽进入录制态 → 按键 → 生效并保存；与系统冲突 → 该行红字「该快捷键已被占用」且回滚原值。
  9. 危险项（清空缓存 / 恢复默认）先弹原生确认；确认后执行并刷新「当前占用」。
  10. 切到设置路由时窗口变 1080×740（min 720×500），返回看图恢复原尺寸；两路由尺寸各自记忆。

### T04 · 截图与标注（两态工具条 / 框选 / 标注栈 / 导出）　`P1`

- **涉及文件**：`app/service/shot_service.py`、`app/service/annotate_service.py`、`app/service/clipboard_service.py`、`app/bridge/shot_bridge.py`、`app/shell/overlay_window.py`、`app/shell/hotkey.py`、`ui/shot/shot.html`、`ui/shot/shot.css`、`ui/shot/shot.js`
- **依赖**：T01；读取 `afterShot`/`screenshotDir`/`screenshotTool` 三项设置（T03）
- **验收标准**
  1. `Ctrl+Shift+S` 全局唤起（可在设置里改/关）；主窗口 hide → 全屏覆盖层盖住**所有**显示器 → 底图为当前真实画面（含其它应用窗口），无黑屏、无主窗口残影。
  2. 框选：拖拽建立（最小 8×8，小于视为点击并回到待选）、选区拖动移位、四角括号缩放（12×12 / 1.5px / 偏移 −2）、三等分辅助线 1px 白 `.16`（hover `.22`）、**没有四边中点把手**。
  3. 尺寸标签：等宽 `tabular-nums`、选中时实时 1px 级更新不跳宽、距选区 8px、高度 <40px 时移到右侧、与工具条争位时标签优先跟随指针。
  4. 工具条避让四条规则（下→上→选区内右下 10px→边缘内缩 8）全部命中；任何选区位置都完整可见。
  5. 两态：收起态 h40 r999 p4 四键（保存/标注/复制/取消）且「复制」是唯一琥珀主按钮；展开态 r12、16 键分三段、**只有「完成」一个琥珀主按钮**（不出现两个）；展开/收起位置不跳、圆角 250ms 过渡。
  6. 自动反色：`bgLuma>0.60` 深色玻璃、`<0.40` 浅色玻璃白底深字、中间调不切；纯白桌面与纯黑照片上都看得清边界。
  7. 标注 6 类可用（矩形/箭头/画笔/文字/高亮/马赛克），`Shift` 约束正方形与水平垂直；撤销栈 ≤50、重做可用；编号连续自增、`R` 重置。
  8. 「复制」与「完成」都写剪贴板且**像素正确**（物理分辨率，非逻辑分辨率）；贴到画图里尺寸 = 尺寸标签显示值（±1px）。
  9. 「保存」按 `afterShot`/`screenshotDir` 落盘，文件名 `Screenshot_YYYYMMDD_HHMMSS.png`；已存在不覆盖。
  10. 有标注时 `Esc`/取消 → 二次确认；纯框选未标注 `Esc` 直接退出。
  11. 125% / 150% / 200% 缩放下，选中 400×300 逻辑区域，导出图片为 500×375 / 600×450 / 800×600（各 ±1px）。

### T05 · 系统能力整合、联调与打包　`P1`

- **涉及文件**：`app/shell/tray.py`、`app/shell/single_instance.py`、`app/shell/window_state.py`、`app/service/cache_service.py`、`app/service/image_service.py`（接缓存）、`app/application.py`、`resources/icon.ico`、`resources/logo.svg`、`resources/fonts/*`、`build/letu.spec`、`build/build.ps1`、`build/version_info.txt`、`README.md`
- **依赖**：T01, T02, T03, T04
- **验收标准**
  1. 单实例：启动第二个 → 第一个窗口置前并打开传入文件，第二个退出（无残留进程）。
  2. 托盘：图标常在；菜单「显示主窗口/开始截图/设置/退出」可用；`closeAction=tray` 时关窗进托盘并可恢复；`quit` 时真退出（无隐形进程）。
  3. 窗口状态记忆：位置/大小/最大化/最后路由/上次文件索引，重启后一致；跨 DPI 显示器恢复不跑到屏幕外（clamp 到可用区）。
  4. 主题跟随：切系统主题 → 应用实时跟随（非启动读一次）。
  5. 缓存：缩略图落 `%APPDATA%\Letu\Cache`，超上限按 mtime 清最旧，「当前占用」数字与实际目录一致（±1MB）。
  6. 打包：`build\build.ps1` 一条命令产出 `乐图_v3.1.1\乐图.exe`；双击运行**无控制台窗口**；冷启动 <3s（SSD）；EXE 属性面板显示 3.1.1 与图标。
  7. 产物自检：干净机器（无 Python）可运行；HEIC/AVIF/大图/GIF 均能打开；截图全流程可用；设置能落盘到 `%APPDATA%\Letu`。
  8. 崩溃兜底：`faulthandler` 写 `crash.log`；任何桥异常不导致白屏（有错误 Toast 或行内提示）。
  9. README 写清开发态运行、构建、目录结构、已知限制。

### 任务依赖图

```mermaid
graph TD
    T01["T01 骨架/令牌/外壳 P0"] --> T02["T02 看图主链路 P0"]
    T01 --> T03["T03 设置 39 项 P0"]
    T01 --> T04["T04 截图与标注 P1"]
    T03 -.读取 afterShot/screenshotDir.-> T04
    T02 --> T05["T05 系统整合与打包 P1"]
    T03 --> T05
    T04 --> T05
```

**与工程师分工的对应**：Engineer 任务 #2 = T01 + T02；#3 = T03 + T04；#4 验证 = T05 的验收 1–5；#5 QA/打包 = T05 的验收 6–9。

---

## 7. 共享约定

### 7.1 命名

| 位置 | 规则 | 例 |
|---|---|---|
| Python 模块/函数/变量 | `snake_case` | `get_image_data`, `virtual_rect` |
| Python 类 | `PascalCase` | `ViewerBridge`, `ImageService` |
| wire JSON 键 | `camelCase` | `sizeBytes`, `imageUrl`, `toolbarTheme` |
| bridge 方法 | 动词开头，无前缀 | `openPaths` `getImageData` `commit` |
| bridge 信号 | 过去式/完成态 | `imageChanged` `committed` `sessionEnded` |
| CSS 变量 | `--kebab-case`，与规范同名 | `--accent`, `--r-float`, `--sh-win` |
| CSS 类 | 沿用原型（不重命名） | `.dock` `.dk` `.win` `.bar` `.tb` |
| DOM id | `kebab-case` | `pane-viewer`, `zoom-val` |
| 图标名 | `动词-名词` / 形状名词 | `chevron-left`, `grid-size`, `rect` |

### 7.2 错误处理

1. **桥不抛异常**：`@bridge_method` 捕获一切 → 返回 `{ok:false,error:{code,message,detail}}`，`detail` 只写日志不回前端（避免泄露路径）。
2. **分三级**：可恢复（解码失败 → 该格子占位 + 行内错误，流程继续）/ 需用户处理（目录不可写 → 停留式 `confirm/notify`，不用 Toast）/ 致命（WebEngine 进程崩溃 → 重建 View 一次，再崩则提示重启）。
3. **图片解码失败绝不重试**超过 1 次，并在 `ImageItem.ok=false` 上记忆，避免反复卡顿。
4. **JS 全局兜底**：`window.onerror` / `unhandledrejection` → `py.app.log`，并在开发态 console 打印。
5. **危险操作**（清空缓存、恢复默认、丢弃标注）必须原生确认，且确认按钮是**实心红**（规范：实心红只留给确认对话框）。

### 7.3 日志

```python
# app/logging_setup.py
%APPDATA%\Letu\logs\letu.log      # RotatingFileHandler, 1MB × 3, INFO
%APPDATA%\Letu\logs\crash.log     # faulthandler.enable(file=...)
```
- 每条桥调用记一行：`[bridge] viewer.openPaths bytes=132 ms=18 ok=True`
- 解码记：`[image] decode path=... src=6016x4016 dst=1920x1280 ms=412 heic=True token=t7`
- 截图记：`[shot] grab physical=5120x1440 scale=1.5 sel=400x300 -> 600x450 ms=...`
- 发布版不记文件全路径（只记文件名 + 目录 hash），避免隐私泄露。

### 7.4 资源路径解析

```python
def resource_path(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel
```
- 开发态根 = `letu3/`；frozen = `_MEIPASS`（onedir 下即 `_internal`）。
- **UI 必须用 `file://` 绝对 URL**：`QUrl.fromLocalFile(str(resource_path("ui/viewer/viewer.html")))`；并设 `settings.setAttribute(LocalContentCanAccessFileUrls, True)`、`LocalContentCanAccessRemoteUrls = False`（断网也能跑，且禁止外链）。
- **禁止 ES module**（file:// 下 CORS 拦截）：全部传统 `<script>` + IIFE + `window.Letu.*` 命名空间。
- `qwebchannel.js` 从 PySide6 安装目录拷到 `ui/common/vendor/`（`python -c "import PySide6,os;print(os.path.dirname(PySide6.__file__))"` 下找 `Qt/resources` 或从任意 QWebEngineView 页面 `qrc:///qtwebchannel/qwebchannel.js` 另存）。**不用 CDN、不依赖 qrc**（PyInstaller 场景更稳）。
- 用户数据：`%APPDATA%\Letu\{settings.json, logs, Cache, webengine, tmp}`，首次启动 `ensure_dirs()`。
- 临时截图 PNG 放 `%APPDATA%\Letu\tmp\shot_<uuid>.png`，会话结束即删，启动时清空该目录。

### 7.5 DPI 与缩放策略

```python
# main.py —— 必须在 QApplication 之前
QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
```
- WebEngine 会按 `devicePixelRatio` 自动渲染，CSS px 即逻辑 px，SVG 图标任意缩放不糊。
- 1px 描边在 150% 下渲染为 1.5 物理像素 —— **按规范不修正**（§8.3：不要用 0.5px 去"修正"，100% 屏会消失）；仅当 `dpr>=1.5` 时可把分隔线改 `0.5px`（可选开关，v1 不做）。
- 监听 `QWindow.screenChanged` + `screen().logicalDotsPerInchChanged` → emit `app.dprChanged` → JS 重算 `devicePixelRatio` 相关的 1:1 缩放（`zoom = 1/dpr` 才是真正的 1 物理像素 1 图片像素）。
- 全屏/最大化：舞台内边距 34 → 24（§8.3），由 `body.is-fullscreen` 类驱动。

### 7.6 字体

- 主字族（**与原型完全一致，不得改顺序**）：
  `"Sora","Noto Sans SC","HarmonyOS Sans SC","PingFang SC","Microsoft YaHei",sans-serif`
- 等宽：`"JetBrains Mono",ui-monospace,"SFMono-Regular",Menlo,monospace`，所有数字位开 `font-variant-numeric: tabular-nums`（尺寸标签、序号、快捷键）。
- **离线可用**：`resources/fonts/` 内置 `Sora-400/500.woff2`、`JetBrainsMono-400.woff2`、`NotoSansSC-Subset.woff2`（GB2312 常用字 + 标点，约 1.2MB）；`@font-face` 用 `font-display:block` + `rel=preload` 避免 FOUT。
- **降级链**：Sora/Noto 缺字 → HarmonyOS Sans SC → PingFang SC（mac 不涉及）→ **Microsoft YaHei（Windows 必装，最终兜底）**。中文标点与全角字符必须落在中文字族上，否则 Sora 会显示方框——CSS 里西文在前、中文在后即可（浏览器按字形回退）。
- 字号全部取自 `--fs-*` 九档，禁止裸写 `font-size: 14px`。

### 7.7 其它硬约定

- 设计令牌**只能**在 `tokens.css` 定义；组件里出现裸 `#` 色值（图标 path 除外）视为不合格。
- 一屏琥珀 ≤3 处。
- 阴影只允许出现在：窗口、菜单、工具条、下拉浮层。卡片/控件禁阴影。
- 所有可点击元素热区 ≥28×28（平板模式 32×32）；图标按钮固定 40×32。
- 快捷键映射**单一来源**：`ui/common/keys.js`（前端）与 `app/shell/hotkey.py`（全局）共同读 `settings` 的 4 个键；不许两处各写一套（§9.1 明确要求）。

---

## 8. 设计令牌 → 用途 → 出现位置

> 数值全部原样引用 `10-design-spec.html` §02 与 §10.4，未做任何改写。

### 8.1 色板

| 令牌 | 值 | 用途 | 出现位置 |
|---|---|---|---|
| `--canvas` | `#0E0F10` | 图片舞台 / 截图底层 | viewer 画布、信息条渐变起点 |
| `--bg` | `#17191B` | 窗口主体 | `.win`、粘性标题遮罩、DWM 边框色 |
| `--surface` | `#1B1E21` | 卡片/分组/输入框 | 设置分组卡片、搜索框、图库格子底 |
| `--surface-2` | `#26292D` | 按钮/下拉/hover | 次按钮、`.sel`、`.num`、路径框、kbd |
| `--surface-3` | `#31353A` | 按下/强制 hover | 次按钮 hover、分段选中项 |
| `--accent` | `#F0B429` | **唯一强调色=当前生效** | 主按钮、开关 on、导航竖条、滑杆已选段、截图选中工具 |
| `--accent-dim` | `rgba(240,180,41,.14)` | 激活态底色 | 工具条按钮 active、chip on、截图工具 active |
| `--accent-ink` | `#241A02` | 琥珀底上的字/滑块 | 主按钮文字、开关 on 滑块、编号数字 |
| `--danger` | `#E5484D` | 关闭悬停 / 危险操作 | 关闭键 hover、危险按钮描边、截图取消键 |
| `--ok` | `#3CCB7F` | 仅状态点 | 「● 所有更改即时生效」绿点 |
| `--tx-1` | `#F1F3F4` | 标题/正文 | 页面标题、菜单项 |
| `--tx-2` | `#9BA1A7` | 次级说明/静默图标 | 行描述备选、空状态说明、元信息 |
| `--tx-3` | `#6A7075` | **仅 ≤11px 辅助文字** | 版本号、序号、快捷键标注、占位符 |
| `--line` | `rgba(255,255,255,.075)` | 分隔线/卡片描边/行分割 | 设置行下边框、分组外框、标题栏底边 |
| `--line-strong` | `rgba(255,255,255,.14)` | 控件描边/工具条分隔线 | `.sel` 边框、`.dk-sep`、`.bdiv` |

**注**：设置页行描述实际用 `#7B8187`（在 `--surface` 上 4.6:1，AA 下限，仅 11px 行描述可用）；不要用 `--tx-3` 承载描述。

### 8.2 字阶

| 令牌 | 字号/行高 | 字重 | 字距 | 用途 |
|---|---|---|---|---|
| `--fs-display` | 23px / 1.25 | 500 | −0.012em | 空状态主标题「拖入图片到这里」 |
| `--fs-h1` | 19px / 1.3 | 500 | −0.012em | 设置页页面标题、粘性标题 |
| `--fs-h2` | 17px / 1.35 | 500 | −0.010em | 图库「图片库」 |
| `--fs-body` | 13px / 1.55 | 400 | 0 | 正文、主按钮、空状态说明 |
| `--fs-label` | 12.5px / 1.4 | 400–500 | +0.005em | 行标题、导航项、菜单项、文件名 |
| `--fs-meta` | 11.5px / 1.5 | 400 | +0.01em | 工具条标签、chips、副标题、小按钮 |
| `--fs-meta-s` | 11px / 1.55 | 400 | +0.005em | 行描述、尺寸/序号元信息 |
| `--fs-micro` | 10.5px / 1.4 | 500 | +0.09em | 分组标题(大写)、快捷键、徽章 |
| `--fs-nano` | 9.5px / 1.4 | 500 | +0.10em | 导航分组标签(大写) |

### 8.3 间距

| 令牌 | 值 | 典型用途 |
|---|---|---|
| `--sp-1` | 2px | 工具条按钮 gap、分段 gap |
| `--sp-2` | 4px | 菜单/工具条内边距、徽章内距 |
| `--sp-3` | 6px | 窗口控件与边缘距、图标与文字距 |
| `--sp-4` | 9px | 导航项/菜单项左右内距 |
| `--sp-5` | 13px | 设置行上下内距、卡片标题上距 |
| `--sp-6` | 18px | 行与控件水平间距、信息条内距 |
| `--sp-7` | 26px | 图库页内边距、设置标题上距 |
| `--sp-8` | 34px | 看图舞台内边距 |
| `--sp-9` | 64px | 设置内容区底部留白 |

### 8.4 圆角 / 阴影 / 玻璃 / 动效

| 令牌 | 值 | 用途 |
|---|---|---|
| `--r-xs` 4px | kbd、徽章、尺寸标签 |
| `--r-sm` 6px | 按钮、输入框、下拉、导航项、菜单项 |
| `--r-md` 9px | 卡片、设置分组、图库格子 |
| `--r-float` 12px | **菜单、工具条、下拉浮层**（文档已把菜单 11px 统一为 12px） |
| `--r-lg` 13px | 窗口、空状态插画框 |
| `--r-pill` 999px | chips、搜索框、截图尺寸标签、**收起态工具条** |
| `--sh-win` | `0 0 0 1px rgba(255,255,255,.06), 0 3px 8px rgba(10,12,14,.25), 0 40px 80px -24px rgba(10,12,14,.60)` | 窗口 |
| `--sh-float` | `inset 0 1px 0 rgba(255,255,255,.07), 0 16px 44px -10px rgba(0,0,0,.85)` | 看图工具条 |
| `--sh-menu` | `inset 0 1px 0 rgba(255,255,255,.05), 0 22px 54px -10px rgba(0,0,0,.85)` | 菜单、下拉 |
| `--sh-photo` | `0 2px 4px rgba(0,0,0,.40), 0 24px 60px -12px rgba(0,0,0,.75), 0 0 0 1px rgba(255,255,255,.08)` | 图片本体 |
| `--glass` | `rgba(24,26,28,.90)` + `blur(26px) saturate(170%)` + `1px rgba(255,255,255,.13)` | 菜单/工具条/截图条基配方 |
| 工具条专用玻璃 | `rgba(28,31,34,.78)` + `blur(24px) saturate(160%)` + `1px rgba(255,255,255,.10)` | 看图底部工具条 |
| 菜单专用玻璃 | `rgba(32,35,38,.94)` + `blur(30px) saturate(180%)` | 右键菜单（小字多，需更不透明） |
| `--ease` | `cubic-bezier(.32,.72,0,1)` | 全局唯一缓动 |
| `--t-color` 140ms | 颜色/背景/描边 |
| `--t-move` 240ms | 位移/缩放、开关滑块 |
| `--t-fade` 300ms | 透明度、闲置淡出 350ms |
| `--tb-h` 46px / `--ctl-h` 32px | 标题栏高 / 控件标准高 |

### 8.5 关键结构尺寸（不可漂移）

| 元素 | 尺寸 |
|---|---|
| 窗口 | 看图 1280×800 / min 760×520；设置 1080×740 / min 720×500 |
| 标题栏 | h46，左内距 13，三键 40×32，中段 100% 拖动区 |
| 看图舞台 | 内边距 34/34/34/**96**（底部让位工具条）；全屏收 24 |
| 顶部信息条 | h64，仅 `#0E0F10`→透明线性渐变 |
| 切换箭头 | 40×40 圆，距边 16，`rgba(30,33,36,.70)` + 14px 模糊，hover 1.06 |
| 底部工具条 | 距底 22（窄屏 14）、h42、r12、按钮 h32 min-w32 r7 gap2、分隔线 1×18 左右各 4 |
| 图库网格 | 内边距 26/30/40、gap 14、最小格宽 168、列数 `floor((w-60+14)/(168+14))` clamp[2,8] |
| 设置左导航 | 宽 242（<900px 收 206，<640 隐藏） |
| 设置内容区 | 左右内距 32、最大宽 760 |
| 设置行 | min-h 56、内距 13/15、gap 18 |
| 截图工具条 | h40、p4、按钮 32×32 r7、收起 r999 / 展开 r12、距选区外 14 |

---

## 9. 打包与运行时

### 9.1 依赖清单

```
- PySide6==6.12.0            # 外壳 + WebEngine（Essentials+Addons 已含 QtWebEngineWidgets）
- Pillow==13.0.0             # 解码/缩放/绘制标注
- pillow-heif==1.9.0         # HEIC/HEIF（import 时 register_heif_opener()）
- mss==10.2.0                # 多显示器抓屏
- pyinstaller==6.22.3        # onedir 打包
- numpy（可选）              # 亮度采样/马赛克加速；不用则纯 Pillow 实现，体积更小
```

### 9.2 PyInstaller 要点（`build/letu.spec`）

```python
datas = [("ui","ui"), ("resources","resources"),
         ("ui/common/vendor/qwebchannel.js","ui/common/vendor")]
hiddenimports = ["pillow_heif","PIL._tkinter_finder"]     # tkinter 不装则去掉
binaries = collect_dynamic_libs("pillow_heif") + collect_dynamic_libs("PySide6")
exe = EXE(..., console=False, icon="resources/icon.ico", version="build/version_info.txt")
coll = COLLECT(exe, a.binaries, a.datas, name="乐图")
```
- **必须 onedir**：WebEngine 的 `QtWebEngineProcess.exe`、`resources/*.pak`、`icudtl.dat` 在 onefile 下解包极慢且易被杀软误杀。
- `--collect-all PySide6.QtWebEngineCore` 保险；产物目录改名 `乐图_v3.1.1`。
- 排除：`PySide6.Qt3D*`、`QtQuick*`、`QtMultimedia`、`QtDesigner` 可减 150MB+。

### 9.3 启动顺序（`main.py`）

```
1. QGuiApplication.setHighDpiScaleFactorRoundingPolicy(PassThrough)
2. QCoreApplication.setAttribute(AA_ShareOpenGLContexts)   # WebEngine 需要
3. from PySide6 import QtWebEngineWidgets                  # 必须在 QApplication 之前 import
4. logging_setup.install()（含 excepthook + faulthandler）
5. QApplication(argv)
6. paths.ensure_dirs()
7. SingleInstance.try_lock() → 失败则转发 argv 并 exit(0)
8. SettingsService.load()   WindowState.load()
9. MainWindow(settings, state).show()
10. Tray/Hotkey 初始化（按 screenshotTool / keyScreenshot）
11. app.exec()
```

---

## 10. 风险与待明确事项

### 10.1 最容易翻车的 5 个点

| # | 风险 | 症状 | 规避方案 |
|---|---|---|---|
| **R1** | **WebEngine 白闪与透明背景** | 启动瞬间白屏 200ms；页面圆角处露出白底 | ① `page.setBackgroundColor(QColor("#17191B"))`；② **`loadFinished` 之后再 `show()`**（或用 `WA_DontShowOnScreen` 预热后再 show）；③ 窗口不设 `WA_TranslucentBackground`（会丢 DWM 阴影与 Snap），圆角交给 DWM；④ `body` 背景设 `--bg`，不要留白 |
| **R2** | **无边框的 Aero Snap / DWM 圆角 / 最大化溢出** | 拖到屏幕顶不吸附、最大化多出 8px、圆角被裁成直角 | ① 用 `windowHandle().startSystemMove()` / `startSystemResize(edges)`（Qt6 在 Windows 原生支持，**不要手写 move**）；② `DwmSetWindowAttribute(hwnd, 33(DWMWA_WINDOW_CORNER_PREFERENCE), 2(DWMWCP_ROUND))`；③ `changeEvent` 里 `WindowStateChange` 时 `setContentsMargins(0,0,0,0)`，还原时恢复；④ Snap Layouts 悬停面板需 `WM_NCHITTEST` 返回 `HTMAXBUTTON`，但 webview 是子 HWND 收不到 → **本期放弃该悬停面板**（拖拽吸附仍正常），或用 2px 原生顶条兜底（可选） |
| **R3** | **截图坐标换算（DPI≠100%/多屏/负原点）** | 选区 400×300 导出成 400×300（应为 600×450）；副屏截图偏 100px | ① `mss` = 物理像素，覆盖层 geometry = 逻辑像素，**只用一个 `scale`（选区中心所在屏的 dpr）**；② 虚拟屏原点用 `min(monitor.left)`，可能是负数，`QRect` 允许负坐标；③ **换算只在 Python 一处做**（`ShotService.to_physical()`），JS 绝不乘 scale；④ 混合 DPI 下选区跨屏会在边界处差 1–2px —— 文档化为已知限制，并在 `updateSelection` 里用中心屏 scale 一致地算 |
| **R4** | **HEIC/大图解码耗时 + GIL** | 翻页卡 0.5s、连按 10 次方向键内存飙 2GB | ① 解码全部在 `QThreadPool`（max=4），**token 机制**：新请求让旧 token 失效，结果回来时校验；② 先出 `getImageData(kind='preview', maxEdge=视口×dpr×1.2)` 再按需 `kind='full'`；③ 全图缓存**只留 3 张**（当前 ±1），其余丢弃；④ 解码前 `Image.draft()`（JPEG）+ `thumbnail(reducing_gap=2)`；⑤ 限制解码最大边 4096，超出先缩；⑥ PyInstaller 必须 `collect_dynamic_libs("pillow_heif")`，否则 frozen 下抛 `HeifError` |
| **R5** | **工具条闲置隐藏的计时器冲突** | 正在拖滑杆，控件突然消失；菜单打开着工具条也没了；键盘翻图时控件闪烁 | ① **单一 `IdleController`**，所有事件（pointermove/wheel/keydown/focusin/动画开始）只调 `bump()`；② 五条件用**计数器**而非布尔：`layers`（打开中的浮层数）、`busy`（进行中的动画/加载数）、`focusInside`、`pointerInHotZone`；③ 动画结束用 `transitionend/animationend` 减 `busy`，**不要用 setTimeout 猜时长**；④ `prefers-reduced-motion` → 改为 40% 半透明常显，不隐藏；⑤ 计时器统一 2600ms + 350ms 淡出，切图/换路由必 `bump()` |

### 10.2 另外 3 个次要但会咬人的点

| # | 风险 | 规避 |
|---|---|---|
| R6 | **QWebChannel 大字符串阻塞主线程** | 整屏 PNG base64 可达 15–30MB → 界面冻结数百 ms。**改传 `file://` 临时 PNG URL**（Python 落盘、JS `<img src>` 直接加载，浏览器自己解码）。只有**缩略图**（≤40 个 × ~8KB）走 base64 dataUrl |
| R7 | **QWebChannel 注入时序** | 必须 `view.page().setWebChannel(channel)` **早于** `view.load(url)`；`qwebchannel.js` 用本地 vendored 文件；JS 侧 `Py.ready` 是唯一初始化入口，禁止在 `<body>` 顶部直接调 `py.*` |
| R8 | **设置写盘抖动 / 半写文件** | 300ms 去抖 + 原子写（写 `.tmp` → `os.replace`）；退出时 `flush()`；JSON 解析失败 → 备份为 `settings.bad.json` 并用默认值启动（不弹错） |

### 10.3 待明确（需产品/主理人确认，已按最保守方案预置）

| # | 问题 | 我方预置决策 |
|---|---|---|
| Q1 | **缩放范围两处不一致**：PRD 写滑杆 25%–800%，规范 §5.4 写 `+/-` 步进 10% 范围 **5%–800%** | 滑杆与百分比映射 25%–800%；滚轮/键盘允许到 5%–800%，滑杆把手吸附端点。若要求统一，改 §5.2 常量一处即可 |
| Q2 | **浅色主题本期是否实现**（规范 §10.3-3 建议不做） | **不做**：菜单「浅色」与设置「主题-浅色」置灰 + 提示「即将支持」；`theme=light` 若被写入则回落到 dark |
| Q3 | **截图自动反色是否做**（§7.6 标注"建议项·待确认"） | **做**（阈值 0.60/0.40），因为纯黑照片上深色工具条确实会糊；成本仅一次 8 点采样。若砍掉，则描边提到 `rgba(255,255,255,.22)` + 1px 内高光保底 |
| Q4 | **1:1 是否隐藏图片圆角/描边**（§10.3-1 建议隐藏） | **隐藏**（`body.is-actual img{border-radius:0;box-shadow:none}`），保证像素对齐 |
| Q5 | **39 项里 2 项只读**（当前占用、检查更新时间）算不算"设置项" | 计入 39（与规范 §6.2 表一致），但不进 `values` 持久化，由 bridge 实时计算 |
| Q6 | **贴图（pin）是否本期做**（规范 §7.4 列为编辑段工具） | **做但简版**：一个置顶无边框窗口显示合成图，可拖动、可缩放、Esc 关；不做透明度调节 |
| Q7 | **RAW 支持范围**（设置写"20 余种"） | 本期仅 Pillow + `rawpy` 可选路径：**未装 rawpy 时 RAW 开关置灰**并提示；CR3/NEF/ARW 走 `rawpy`（若打包含体积则本期先只显示"不支持"占位） |
| Q8 | **AVIF 解码** | Pillow 13 自带 AVIF（libavif）时直接可用；否则与 RAW 同策略置灰 |
| Q9 | **设置导入导出**（§10.3-4 建议加） | 做，schema = `{schemaVersion, values}`，导入前校验版本，不匹配则只在同版本内允许 |
| Q10 | **语言切换** | 本期只存值不切换文案（UI 文案硬编码中文）；`language` 项标注"重启后生效"。全量 i18n 需产品给文案表，不在本期 |

---

## 11. 验收总清单（对应规范 §10.5，交付前逐条打勾）

- [ ] 一屏琥珀 ≤3 处，且每处都表示「当前生效」
- [ ] 30 个图标均 24 viewBox / 1.4 描边（按尺寸补偿）/ round 端点 / `fill:none`，无填充图标混入
- [ ] 卡片与控件无阴影；阴影只在窗口、菜单、工具条、下拉
- [ ] 代码里搜不到裸 `#` 色值（图标 path 与 `tokens.css` 除外）
- [ ] Tab 走完整页面，焦点环始终可见且顺序符合 §9.2（标题栏三键是**最后**一组）
- [ ] 窗口拖到 760×520：工具条不换行、不溢出、主按钮不隐藏
- [ ] 闲置 2.6s 淡出；移动鼠标立即恢复；聚焦按钮时不淡出；浮层打开时不淡出
- [ ] 150% 缩放不模糊，SVG 边缘锐利
- [ ] `prefers-reduced-motion` 下无位移动画
- [ ] 截图在纯白桌面与纯黑照片上工具条边界都清晰
- [ ] 39 项设置逐项可改、可存、重启保持
- [ ] 干净机器（无 Python/无 WebView2 之外依赖）双击 exe 可用

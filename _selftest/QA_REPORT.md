# 乐图 3.0 · 独立 QA 验证报告

- 验证人：Edward（独立 QA）
- 验证日期：2026-12-03
- 被测：源码态 `python main.py` + 打包版 `dist/乐图_v3.0.0/乐图.exe`
- 原则：**未修改任何产品源码**；未把工程师自测脚本当结论，全部用自研用例从新角度验证
- 自研脚本（均在 `_selftest/`）：`qa_independent.py`、`qa_diag.py`、`qa_theme_retest.py`、
  `qa_menu_probe.py`、`qa_c2_retest.py`、`qa_smoke_retest.py`、`qa_smoke_fix.py`、
  `qa_light_scan.py`、`qa_exe_exit.py`、`qa_maximize_check.py`、`qa_js_bridge_path.py`

---

## 结论：**NO — 不建议交付**

阻塞项：**BUG-1（浅色主题下右键菜单主题子菜单的选中项标签为白字白底，完全不可见）**。
次级项：BUG-2（图库选中 chip 的琥珀文字对比度约 1.5:1）。两者都在本次「新增浅色主题」改动范围内。

---

## A. 主题切换边界

| 项 | 结论 | 证据 |
|---|---|---|
| A1 `resolve_theme('system')` 跟随 Windows 注册表 | **PASS** | 实测改 `AppsUseLightTheme`：reg=0→`dark`，reg=1→`light`；Qt palette.lightness=240（也是 light）。改后已还原注册表 |
| A1 运行中改系统主题，应用是否跟随 | **PASS（如实记录限制）** | reg 0→1 后 DOM 仍 `dark`→`dark`。**应用没有系统主题监听器**，需重启才生效。按任务说明不算 bug |
| A2 浅色在两页即时生效 | **PASS** | viewer=`light`，settings=`light`；`getEnvInfo.resolved=light` |
| A2 截图覆盖层 luma 反色不受全局主题带偏 | **PASS** | 全局 light 时 `data-theme=light`、`Letu.shot.theme()='dark'`；全局切 dark 后 `data-theme=dark`、shot.theme 仍 `dark`。日志：`luma=0.861 theme=dark`、`luma=0.993 theme=dark`、`luma=0.000 theme=light`（旧日志），证明 luma 独立驱动 |
| A2 覆盖层 `--shot-*` 令牌深浅一致 | **PASS** | 两主题下 `--shot-base:#030507`、`--shot-panel:rgba(12,14,16,.90)`、`--shot-bar-dark:rgba(24,26,28,.90)`、`--shot-ink:#C2C8CD` 完全相同；截图导出 PNG 由屏幕像素+标注生成，不依赖主题令牌。实测导出成功 9361 字节 |
| A3 设置页 150% 下切主题 | **PASS（功能）** | zoomFactor=1.50；dark→`dark`、light→`light`；令牌正确（`--tx-2:#53595F`, `--accent-fg:#9A6B00`）；无残留深色硬编码区域 |
| A4 快速切换 dark→light→system→light 持久化 | **PASS** | 真实 `settings.json` 最终 `values.theme=light`；两页 DOM 与 `getEnvInfo.resolved` 均 light，无竞态 |
| A5 浅色逐页扫查 | **FAIL** | 见 BUG-1 / BUG-2 / 观察项 OBS-1。截图收起/展开态对比度扫描 0 个低对比元素（PASS） |

### A5 扫描方法与覆盖
自研真实 DOM 全量对比度扫描器（合成祖先背景后按 WCAG 计算），覆盖：
看图空状态 / 有图 / 信息面板 / 图库 / 右键菜单 / 主题子菜单；设置 8 页
（general/look/img/perf/act/link/ext/about）；截图覆盖层收起与展开。
证据截图：`qa-light-menu-theme-open.png`、`qa-light-gallery-real.png`、
`qa-light-settings-general-real.png`、`qa-scan-light-*.png`、
`qa-scan-light-overlay-collapsed.png`、`qa-scan-light-overlay-expanded.png`。

---

## B. 设置页缩放边界

| 项 | 结论 | 证据 |
|---|---|---|
| B4 Ctrl+= 连按 16 次上限 | **PASS** | 序列 `1.1→...→1.9→2.0`，之后保持 2.0，无越界无报错 |
| B4 Ctrl+- 连按 24 次下限 | **PASS** | 序列 `1.9→...→0.5`，之后保持 0.5 |
| B1 50% 搜索/录制/危险确认可用 | **PASS** | viewport 2160×1480，搜索框在视口内且可输入 `QA搜索`，无横向溢出；危险确认框返回 `confirmed=True` |
| B1 200% 同上 | **PASS** | viewport 540×370，搜索框 89×17 在视口内可输入；`bodyScrollW == clientW`（无溢出）；危险确认 `confirmed=True` |
| B2 最小化/最大化/还原后缩放保持 | **PASS** | 1.50 → min 1.50 / max 1.50 / restore 1.50；布局 overflow=0 |
| B3 跨路由隔离 | **PASS** | 设置 150% → 看图 → 回设置：设置仍 1.50；viewer 全程 1.00 |

---

## C. 看图缩放性能与契约（浅色主题下重测）

| 项 | 结论 | 证据 |
|---|---|---|
| C1 48MP 60 帧滚轮 applyZoom | **PASS** | 浅色主题；60 个样本；P50=0.800ms，**P95=1.400ms**，max=2.000ms（阈值 8ms） |
| C2 716px 预览 → 清晰图升级、zoom/pan 不跳 | **PASS** | 逐帧采样 121 帧抓住升级瞬间：`716px→4096px`，`Δzoom=0.00000`，`Δpan=(0.000,0.000)`，token `t1→t2`。320ms 防抖 + 解码总延迟约 1382ms。日志有 decode：`dst=716x537` 与 `dst=3674x2756` |
| C3 快速连续切图 token 保护 | **PASS** | 连按 12 次导航后 `imgPath == 当前 item.path`，无错位 |

> 首轮 C2 曾判 FAIL，经核查是**我的测试缺陷**（人为 applyZoom 0.3→1.0 后比较首尾 zoom）。已用逐帧法重写并通过。

---

## D. 原有功能冒烟

| 项 | 结论 | 证据 |
|---|---|---|
| D1 打开/加载 | **PASS** | items=11，预览 716px |
| D2 上一张/下一张 | **PASS** | idx 8→9→8 |
| D3 旋转/翻转 | **PASS** | rotation=90，flipped=True，DOM 同步 |
| D4 图库进出 | **PASS** | pane gallery→viewer |
| D5 EXIF / 信息面板 | **PASS** | getInfo.ok=True，面板 `info-panel open`，含 ISO |
| D6 右键菜单/子菜单 | **PASS** | `menu open`，10 个菜单项，1 个子菜单 |
| D7 剪贴板 | **PASS** | copyCurrent.ok=True，clipboard.hasImage=True |
| D8 截图导出 PNG | **PASS** | 新文件 `乐图截图-20261203-141038.png`，9361 字节 |
| D10 全局热键 Ctrl+Shift+S | **PASS** | `PostThreadMessage(WM_HOTKEY)` → 覆盖层出现，日志 `hotkey fired action=screenshot` |
| D11 打包 exe 退出洁净 | **PASS** | `exitCode=0`，本次窗口 `Traceback=0`，`ok=False=0` |
| D11 进程内日志 | **PASS** | 修正测试调用后本次会话 `Traceback=0, ok=False=0`（唯一一次 `ok=False` 是我把 `exportAs` 参数传成对象导致，非产品问题） |

---

## 改动 1（设置页最大化）补充验证

- **PASS** `clamp(500×400)`：settings→720×500，viewer→860×560（按 route 取 min_size）
- **PASS** 恢复窗口后几何 720×500，达到设置页最小尺寸
- **PASS** Python 侧 showMaximized/showNormal 时，设置页 btnMax 标题正确切换 `向下还原 / 最大化`（`_on_window_state_changed` 补发 `settings_app_bridge.emit_window_state()` 生效）
- **观察项 OBS-2**：用合成 `dblclick` 事件触发 `#sideFoot` 时窗口确实最大化，但 5 秒后 btnMax 标题仍为空；直接 `Py.call('app','windowControl')` 与 Python 直调桥都正常。疑似合成事件路径特有，**建议用真实鼠标复核**，不作为确认 bug。

---

## 发现的 Bug

### BUG-1（阻塞）浅色主题：右键菜单主题子菜单的选中项「白字白底」，标签完全不可见

- **复现步骤**
  1. 主题设为「浅色」
  2. 看图页点右上角菜单按钮（或右键）打开菜单
  3. 悬停/展开「主题」子菜单
  4. 观察当前选中项「浅色」
- **期望**：选中项标签清晰可读（浅色底上应用 `--accent-fg:#9A6B00` 或 `--tx-1`）
- **实际**：只能看到一个琥珀色圆点，**"浅色" 文字完全看不见**
- **实测数据**：`submenuBg=rgba(255,255,255,0.9)`，`onColor=rgb(255,255,255)`，`onBg=rgba(0,0,0,0)`，对比度 **1.0:1**
- **证据截图**：`_selftest/qa-light-menu-theme-open.png`（x≈776–934, y≈125–161 只有圆点）
- **涉及文件**：`ui/common/base.css:524-525`（`.submenu .mi.on { color: var(--tx-inverse); }`）；
  `ui/common/tokens.css:182`（浅色下 `--tx-inverse` 仍为 `#FFFFFF`）
- **建议方向**：浅色下把该规则改为 `--accent-fg` / `--tx-1`，或让选中项带琥珀填充再用 `--fg-on-accent`

### BUG-2（非阻塞，中）浅色主题：图库选中 chip 文字对比度约 1.5:1

- **复现步骤**：浅色主题下进入图库，看筛选栏选中的「全部」chip
- **期望**：白底上的琥珀文字使用 `--accent-fg:#9A6B00`（对比度 ≥4.5:1）
- **实际**：`color=rgb(240,180,41)` 即 `--accent`，背景 `rgba(240,180,41,0.2)`，对比度约 **1.5:1**，文字发虚
- **证据截图**：`_selftest/qa-light-gallery-real.png`
- **涉及文件**：`ui/common/base.css:383-387`（`.chip.on { color: var(--accent); }`）
- **备注**：这正是 tokens.css 注释里强调的「白底上的琥珀文字必须走 --accent-fg」的反例；同一问题在设置页 `.chip.on` 规则也存在

### 观察项 OBS-1（非本轮回归）浅色 `--tx-3` 小字 WCAG AA 不足

- 设置 8 页共扫描出 85 个低对比元素，全部是 `--tx-3:#767C82` 的 9.5–11px 辅助文字
  （`Ctrl K` 3.87:1、`nav-label` 4.22:1、`点击录制` 3.87:1、badge 3.5:1）
- 暗色主题 `--tx-3:#6A7075` 对比度同样约 3.5:1，**属既有设计而非本轮回归**，故不计为 bug

### 观察项 OBS-2

- 见上文「改动 1 补充验证」，合成 dblclick 下 btnMax 图标未更新；建议真人鼠标复核

---

## 关于「重跑工程师脚本」的说明

**没有把工程师脚本当独立测试**。本轮所有结论来自我新写的 11 个脚本，采用新角度：
真实 DOM 全量对比度扫描、注册表实改仿真、快捷键连按极限逐帧记录、快速切换竞态、
逐帧抓清晰图升级瞬间、跨路由 zoomFactor 对比、WM_HOTKEY 等价路径。
仅 `CONTRAST_JS` 扫描器在 `qa_light_scan.py` 中被复用（我自己在 `qa_independent.py` 里写的）。
工程师脚本 `probe.py` / `t05c_exe_check.py` 只用于学习调用约定，**未作为证据来源**。

首轮脚本自身有 5 处测试缺陷（stub 掉 save 却断言磁盘值、裸字符串 JSON 解析、
showPage 只调隐藏 WebHost 导致截错窗口、用未导出的 nextImage/rotate、
`exportAs` 参数传成对象），均已在复测脚本中修正；这些**不是产品 bug**。

---

## 交付判定

**NO**。阻塞项为 BUG-1（浅色主题主题子菜单选中项不可读），建议一并修 BUG-2。
修复后我只需回归 A5 子菜单与图库 chip 两项即可放行；其余 A/B/C/D 全部通过。

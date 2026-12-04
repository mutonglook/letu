# 乐图 3.0 · 两 Bug 修复定向回归（QA_REPORT.md 后续）

日期 2026-12-03。仅回归 BUG-1 / BUG-2，未重跑 A1-A4/B/C/D，未改产品源码。
脚本：`_selftest/qa_regress_2bugs.py`（复用首轮 CONTRAST_JS 的合成背景 + WCAG 算法）。

## 结论：NO — BUG-1 已修好，BUG-2 未达标（3.85:1 < 4.5:1）

| 项 | 结论 | 实测 |
|---|---|---|
| BUG-1 浅色子菜单选中项 | **PASS** | `浅色` color=rgb(154,107,0)=`--accent-fg`；submenuBg=rgba(255,255,255,.9)；有效底 rgb(255,255,255)；**对比度 4.69:1**（≥4.5） |
| BUG-2 浅色图库 chip「全部」 | **FAIL** | color 已改为 rgb(154,107,0)=`--accent-fg`，但背景 `rgba(240,180,41,.20)` 合成后为 rgb(243,232,205)；**对比度仅 3.85:1**（<4.5） |
| 深色未受误伤 | **PASS** | 子菜单选中项仍 rgb(255,255,255)=`--tx-inverse`，对比 15.81:1；chip 仍 rgb(240,180,41)=`--accent`，对比 8.03:1 |
| CSS 只动两处 | **PASS** | 今日仅 `ui/common/base.css`（14:20）变更；tokens.css 仍为 12-02 原版，`--tx-inverse` 两主题仍 #FFFFFF；base.css 中仅 1 个 `[data-theme="light"]` 块、2 处 `color:var(--accent-fg)` 赋值 |
| 设置页 `.chip` 备注核实 | **工程师正确，我首轮备注有误** | 源码 ui/settings 无 chip 规则；运行时设置页 `chipNodes=0 / segItems=3 / nv=8`。设置页用 `.seg-item`/`.nv`，无 `.chip`，故原备注不成立 |
| `ui-light-shot.png` | **PASS** | 真·乐图截图覆盖层：选区 660×320、保存/标注/复制(琥珀高亮)工具条、整屏压暗。左上 "LETU 3.0 / LIGHT THEME CAPTURE TEST" 是刻意测试水印，下方方框属演示底图，无 WorkBuddy 窗口残留 |

## BUG-2 残留问题

- 复现：浅色主题 → 图库 → 看筛选栏选中的「全部」chip
- 期望：对比度 ≥4.5:1
- 实际：**3.85:1**（`#9A6B00` 叠在 `rgba(240,180,41,.2)` 合成底 rgb(243,232,205) 上）
- 根因：`--accent-fg:#9A6B00` 在**纯白底**上是 4.69:1（子菜单正是白底，所以 PASS）；但 `.chip.on` 的底是 `--accent-dim`（浅色 rgba(240,180,41,.20)），把有效底从白抬到 rgb(243,232,205)，把对比度压到 3.85:1。换 token 方向正确，但没把 chip 的底一起考虑。
- 涉及文件：`ui/common/base.css:383-389`（`.chip.on`，`color: var(--accent-fg)`）；`ui/common/tokens.css:170`（`--accent-fg:#9A6B00`）、`ui/common/tokens.css:167`（浅色 `--accent-dim: rgba(240,180,41,.20)`）
- 修复方向（择一）：① `.chip.on` 浅色下用更深的文字色（约 #7A5400 才够 4.5:1）；② 加深 `--accent-fg` 到约 #7A5400 并回归子菜单（会更暗）；③ 降低浅色 `--accent-dim` alpha 使 chip 底回到近白。

说明：3.85:1 相比修复前 ~1.5:1 已大幅改善、肉眼可读，但按本次明确的 ≥4.5:1 验收线判 FAIL。是否接受该数值由主理人决定。

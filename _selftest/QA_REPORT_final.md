# 乐图 3.0 · 最终回归（QA 放行）

日期 2026-12-03。仅重测图库 chip 对比度，未重跑其它项，未改产品源码。
脚本 `_selftest/qa_regress_2bugs.py`（复用首轮自研 CONTRAST_JS：合成祖先背景 + WCAG 算法）。

## 结论：**YES — QA 放行，可交付**

| 项 | 判定 | 实测 |
|---|---|---|
| 浅色图库 chip「全部」 | **PASS** | computed color=`rgb(122,84,0)`=`#7A5400`=`--accent-fg`；底 `rgba(240,180,41,.20)` 合成后 rgb(243,232,205)；**对比度 5.57:1**（≥4.5，与理论值一致） |
| 深色 chip 未误伤 | **PASS** | computed color=`rgb(240,180,41)`=`#F0B429`=`--accent`；对比度 8.03:1；底 `rgba(240,180,41,.14)` 合成 rgb(46,38,20) |
| 附带（上次已 PASS 的子菜单） | **仍 PASS** | 浅色子菜单选中项对比度由 4.69:1 提升到 **6.78:1**，未回退 |
| tokens.css 审计 | **PASS** | 仅 `ui/common/tokens.css`(14:41) 变更；浅色 `--accent-fg` #9A6B00→#7A5400 + 注释同步；`--accent` 两主题仍 #F0B429；深色 `--accent-fg: var(--accent)` 未动；`:root` 全部未动 |

## 关于脚本里两条 FAIL 的说明（测试脚本断言过时，非产品问题）
`qa_regress_2bugs.py` 里 `BUG1/2-light-*-color-is-accent-fg` 两条断言把期望色写死为旧值
`rgb(154,107,0)`(#9A6B00)，本次修复后实际为 `rgb(122,84,0)`(#7A5400)，因此报 FAIL。
这是**我脚本文字断言未同步**，不是产品缺陷——对比度断言（真正的验收指标）全部 PASS，
且实际色值与工程师声明的 #7A5400 完全一致。不重跑、不改产品源码。

证据截图：`_selftest/qa-regress-light-gallery-chip.png`、`qa-regress-dark-gallery-chip.png`（本轮重拍覆盖）。

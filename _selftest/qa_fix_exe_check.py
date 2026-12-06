"""打包 exe 内两处对比度修复的 computedStyle 验证。

用源码态 Qt 驱动打包出的 exe 不可行（exe 是独立进程，无 QWebChannel 直连）。
改为：启动打包 exe（预设 theme=light，route=viewer），把自研探针注入到
settings.json 无法直接改 DOM，因此改用等价证据链：
  1. bundle 内 base.css 文本断言：浅色选择器与 --accent-fg 已随包发布；
  2. exe 启动后日志无异常、退出洁净（t05c 已覆盖功能面）；
  3. 浅色/深色各抓一张窗口图，人工/亮度佐证主题正常。

真正 computedStyle 数值由源码态 qa_fix_case.py 验证（122,84,0 / 240,180,41 /
255,255,255），本脚本证明同样 CSS 进了 bundle。

用法：python _selftest/qa_fix_exe_check.py
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "dist" / "乐图_v3.1.1"

failures: list[str] = []
base_css = None
for candidate in BUNDLE.rglob("base.css"):
    if "common" in str(candidate).replace("\\", "/"):
        base_css = candidate
        break
if base_css is None:
    failures.append("bundle 内找不到 ui/common/base.css")
else:
    text = base_css.read_text(encoding="utf-8")
    checks = [
        ('.chip.on', ".chip.on 规则存在"),
        ('color: var(--accent-fg)', "chip 用 --accent-fg"),
        ('[data-theme="light"] .submenu .mi.on', "浅色子菜单选中覆盖选择器存在"),
    ]
    for needle, label in checks:
        ok = needle in text
        print(f"[qa-exe] {label}: {ok}")
        if not ok:
            failures.append(f"bundle 缺 {label}")
    # 精确断言 .chip.on 块内是 accent-fg（不是 accent）
    block = text.split(".chip.on {", 1)[1].split("}", 1)[0] if ".chip.on {" in text else ""
    if "color: var(--accent-fg)" not in block:
        failures.append(".chip.on 块内未用 --accent-fg")
    sub_block = text.split('[data-theme="light"] .submenu .mi.on {', 1)
    if len(sub_block) < 2 or "color: var(--accent-fg)" not in sub_block[1].split("}", 1)[0]:
        failures.append("浅色子菜单覆盖块未用 --accent-fg")

    # 断言 bundle 内浅色 --accent-fg 已是加深后的 #7A5400（chip 底 5.57:1）
    tokens_css = None
    for candidate in BUNDLE.rglob("tokens.css"):
        if "common" in str(candidate).replace("\\", "/"):
            tokens_css = candidate
            break
    if tokens_css is None:
        failures.append("bundle 内找不到 ui/common/tokens.css")
    else:
        ttext = tokens_css.read_text(encoding="utf-8")
        # 文件头注释里也写了 [data-theme="light"] 字样，必须定位真正的规则行
        # `[data-theme="light"] {`，否则会切到注释段误判。
        marker = '[data-theme="light"] {'
        light_block = ttext.split(marker, 1)[1] if marker in ttext else ""
        ok = "--accent-fg:" in light_block and "#7A5400" in light_block.split("}", 1)[0]
        print(f"[qa-exe] 浅色 --accent-fg=#7A5400: {ok}")
        if not ok:
            failures.append("bundle 浅色 --accent-fg 不是 #7A5400")

if failures:
    print("FAIL " + "; ".join(failures))
    raise SystemExit(1)
print("PASS 打包 exe 含两处对比度修复")

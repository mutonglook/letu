"""乐图 LeTu — 功能注册表（Design System 3.0 / v2.5.0）。

这是「所有功能」的**单一数据源**：分组菜单、托盘菜单、Ctrl+K 命令面板、
设置页的命令与快捷键清单，全部从这里读，不再各写一份手写列表。

之前有三处手工同步的老问题（托盘 16 项 / 菜单 16 项 / 快捷键表），
新增功能时漏一处就出现「有快捷键但界面上找不到」或反过来。现在一处登记即可。

设计约束（见 docs/架构设计.md ADR-035）：
- 常驻底栏只放 ≤5 个高频动作，其余按「创建 / 识别 / 编辑 / 输出 / 查看 / 系统」
  分组收进「更多」，符合渐进披露。
- 每条命令都带快捷键（能查到 = 功能存在），快捷键取自 settings.hotkeys（全局）
  或写字面串（窗口级），改键后菜单与面板自动跟着变，无需重建。
- 本模块只放**数据与查询**，不 import 任何 UI 模块，避免循环依赖；执行由
  MainWindow.dispatch() 负责。
"""
from __future__ import annotations

from dataclasses import dataclass

# 分组顺序即菜单顺序。设计稿给的是「创建 / 输出 / 查看 / 系统」四层，
# 这里把高频的「识别」「编辑」独立成层，避免它们被埋进十几条「查看」里。
GROUPS = ("创建", "识别", "编辑", "输出", "查看", "系统")


@dataclass(frozen=True)
class Command:
    id: str                 # 稳定标识：dispatch / 最近使用 / 配置都用它
    title: str              # 界面显示名
    group: str              # GROUPS 之一
    shortcut: str = ""      # "Ctrl+O" 字面值，或 "@hotkey:key" 引用全局快捷键
    icon: str = ""          # icons.glyph_icon 的名字，空则不画图标
    keywords: str = ""      # 搜索别名（空格分隔，支持拼音 / 英文 / 口语）
    needs_image: bool = False   # 需要当前有图片才可用（无图时置灰）
    description: str = ""   # 命令面板副标题，说明这条到底做什么


def H(key: str) -> str:
    """引用一条全局快捷键（值随用户在设置里改键自动变化）。"""
    return f"@hotkey:{key}"


def W(key: str) -> str:
    """引用一条窗口内快捷键（v2.5.2：改键后菜单 / 面板 / 托盘同步）。"""
    return f"@win:{key}"


# ---------------------------------------------------------------- 注册表
COMMANDS: tuple[Command, ...] = (
    # ---- 创建：从屏幕上取东西进来 ----
    Command("capture_region", "区域截图", "创建", H("capture_region"), "sq",
            "jieping screenshot quyu jietu 框选 截屏", False, "拖框选一块屏幕，进入标注"),
    Command("capture_window", "窗口截图", "创建", H("capture_window"), "sq",
            "window chuangkou 窗口 截屏", False, "自动识别鼠标下的窗口边框"),
    Command("capture_full", "全屏截图", "创建", H("capture_full"), "grid",
            "fullscreen quanping 全屏 截屏", False, "抓取整个虚拟桌面"),
    Command("capture_delay", "延时截图", "创建", H("capture_delay"), "sq",
            "delay yanshi 定时 3秒 截屏", False, "3 秒后抓屏，方便先摆好菜单"),
    Command("capture_scroll", "滚动长截图", "创建", H("capture_scroll"), "arrow",
            "scroll changtu 长图 滚动 拼接", False, "自动向下滚动并拼接长图"),
    Command("capture_record", "屏幕录制 / GIF", "创建", H("capture_record"), "circle",
            "record luping 录屏 gif 录像", False, "框选区域录制为 MP4 或 GIF"),
    Command("pin_clipboard", "贴图钉屏", "创建", H("pin_clipboard"), "pin",
            "tie tu ding 贴屏 置顶 剪贴板", False, "把剪贴板图片钉在屏幕最上层"),
    Command("color_picker", "屏幕取色", "创建", H("color_picker"), "pen",
            "qu se 吸管 颜色 色值 hex", False, "读取光标下的像素并复制色值"),
    Command("paste_image", "粘贴剪贴板图片", "创建", "Ctrl+V", "paste",
            "paste niantie 粘贴 剪贴板 图片 ctrl v", False, "打开剪贴板里的图片"),

    # ---- 识别：图片 / 屏幕 / 文字里的信息 ----
    Command("ocr_current", "识别当前图片文字", "识别", "", "ocr",
            "ocr shibie wenzi 文字识别 提取", True, "OCR 当前图片，结果可复制"),
    Command("ocr_screen", "屏幕文字识别", "识别", H("ocr_screen"), "ocr",
            "ocr shibie 屏幕 文字 提取", False, "框选屏幕后识别其中文字"),
    Command("translate_current", "翻译当前图片", "识别", "", "translate",
            "fanyi 图片翻译 识别并翻译", True, "OCR 整张图并翻译"),
    Command("translate_screen", "截图翻译", "识别", H("translate_screen"), "translate",
            "fanyi 截图 屏幕 翻译", False, "框选屏幕后识别并翻译"),
    Command("translate_selection", "划词翻译", "识别", H("translate_selection"), "translate",
            "huaci 选中 划词 翻译", False, "翻译其它程序里选中的文字"),
    Command("speak_selection", "朗读选中文字", "识别", H("speak_selection"), "speak",
            "langdu 朗读 语音 tts 真人", False, "用拟真音色朗读选中的文字"),
    Command("lookup_selection", "查词典", "识别", H("lookup_selection"), "book",
            "cidian 词典 单词 释义", False, "查选中单词的音标与释义"),
    Command("translate_doc", "文档翻译", "识别", H("translate_doc"), "book",
            "wendang 文档 文件 翻译 pdf", False, "翻译整份文档 / 图片文件"),
    Command("pick_text", "光标取字（复制图片文字）", "识别", "", "textpick",
            "quzi 取字 框选 复制 图片文字", True, "在图片上拖框，把文字复制进剪贴板"),
    Command("pick_translate", "复制后翻译", "识别", "", "translate",
            "fanyi 复制 剪贴板 翻译", False, "翻译刚取到的字 / 剪贴板文字"),

    # ---- 编辑：改动当前这张图 ----
    # v2.5.2：窗口内键位改为 W() 引用配置，改键后菜单 / 面板 / 托盘不再显示旧值
    Command("edit", "标记 / 裁剪 / 调色", "编辑", W("edit"), "edit",
            "bianji 标注 框选 裁剪 涂鸦 调色", True, "11 种标记与裁剪，结果另存"),
    Command("rotate", "顺时针旋转 90°", "编辑", W("rotate"), "rotate",
            "xuanzhuan 旋转 90", True, "只改显示，不写原文件"),
    Command("flip_h", "水平翻转", "编辑", "", "rotate",
            "jingxiang 镜像 水平 翻转", True, "左右镜像"),
    Command("flip_v", "垂直翻转", "编辑", "", "rotate",
            "jingxiang 镜像 垂直 翻转", True, "上下镜像"),
    Command("reset_rotation", "重置旋转与翻转", "编辑", "", "undo",
            "chongzhi 复位 旋转 翻转", True, "回到原始方向"),

    # ---- 输出：把图送出去 ----
    Command("print", "打印当前图片", "输出", W("print"), "print",
            "dayin 打印 打印机 纸张", True, "等比居中打印，可先预览"),
    Command("wallpaper", "设为桌面壁纸", "输出", "", "wallpaper",
            "bizhi 壁纸 桌面 背景", True, "可选填充 / 适应 / 拉伸 / 平铺 / 居中"),
    Command("copy_image", "复制图片到剪贴板", "输出", W("copy_image"), "copy",
            "fuzhi 复制 剪贴板 图片", True, "复制显示中的图（含旋转与编辑结果）"),
    Command("save_as", "图片另存为…", "输出", W("save_as"), "folder",
            "baocun 另存 导出 保存", True, "把当前显示结果另存为文件"),
    Command("open_save_dir", "打开截图目录", "输出", "", "folder_open",
            "mulu 目录 文件夹 截图", False, "在资源管理器里打开默认保存位置"),

    # ---- 查看：看图过程本身 ----
    Command("open_image", "打开图片…", "查看", W("open_image"), "folder_open",
            "dakai 打开 文件 浏览", False, "选一张图片或从文件夹继续翻页"),
    Command("prev_image", "上一张 / 上一页", "查看", W("prev_image"), "arrow",
            "shangyizhang 上一张 上一页 左", True, "多页文件先翻页，再翻文件"),
    Command("next_image", "下一张 / 下一页", "查看", W("next_image"), "arrow",
            "xiayizhang 下一张 下一页 右 空格", True, "多页文件先翻页，再翻文件"),
    Command("fit", "适应窗口", "查看", W("fit"), "fit",
            "shiying 适应 缩小 全图", True, "把整张图装进画布"),
    Command("actual_size", "实际大小 100%", "查看", W("actual_size"), "zoom_in",
            "yuanshi 原始 1:1 100%", True, "按原始像素显示"),
    Command("zoom_in", "放大", "查看", W("zoom_in"), "zoom_in",
            "fangda 放大 缩放 +", True, "以光标为中心放大 1.25 倍"),
    Command("zoom_out", "缩小", "查看", W("zoom_out"), "zoom_in",
            "suoxiao 缩小 缩放 -", True, "以光标为中心缩小"),
    Command("fit_window", "窗口适应图片", "查看", W("fit_window"), "fit",
            "chuangkou 窗口 自适应 尺寸", True, "一次性把窗口调到图片大小"),
    Command("fullscreen", "全屏 / 退出全屏", "查看", W("fullscreen"), "grid",
            "quanping 全屏 沉浸 F11", True, "双击图片也能进入全屏"),
    Command("slideshow", "幻灯片播放", "查看", W("slideshow"), "grid",
            "huandeng 幻灯片 自动播放", True, "按目录顺序自动翻页"),
    Command("info", "图片信息（EXIF）", "查看", "", "info",
            "exif 信息 属性 元数据", True, "尺寸、格式、拍摄参数"),
    Command("compare", "双图对比…", "查看", "", "compare",
            "duibi 对比 比较 两张", True, "并排或叠加比较两张图"),
    Command("frames", "GIF / 多页拆帧…", "查看", "", "grid",
            "chaifen 拆帧 gif 动图 分帧", True, "把动图每一帧导出成图片"),
    Command("batch", "批量处理…", "查看", "", "grid",
            "piliang 批量 转换 重命名", False, "批量转换格式 / 尺寸 / 命名"),
    Command("duplicates", "查找重复图片…", "查看", "", "compare",
            "chongfu 重复 查重 清理", False, "按感知哈希找出相似图"),
    Command("always_on_top", "窗口置顶", "查看", "", "pin",
            "zhiding 置顶 悬浮 挡住", False, "被其它窗口遮住时开启"),
    Command("quick_view", "打开看图窗口", "查看", H("quick_view"), "grid",
            "kantu 看图 窗口 呼出", False, "从托盘快速唤起"),
    Command("show_main", "呼出主窗口", "查看", H("show_main"), "grid",
            "zhuchuangkou 主窗口 显示 呼出", False, "把主窗口抬到最前"),

    # ---- 系统：应用自身 ----
    Command("command_palette", "搜索全部功能", "系统", W("command_palette"), "search",
            "mingling mianban 命令面板 搜索 快捷键 帮助", False,
            "忘了功能在哪 / 快捷键是什么，就按 Ctrl+K"),
    Command("settings", "设置", "系统", W("settings"), "sliders",
            "shezhi 设置 偏好 选项", False, "主题、磨玻璃、快捷键、翻译引擎"),
    Command("hotkeys_page", "快捷键设置", "系统", "", "sliders",
            "kuaijiejian 快捷键 改键 冲突", False, "打开设置并定位到快捷键页"),
    # v2.6.0：云端更新入口。旧 50 条 id 一个不改，只在系统组追加三条。
    Command("check_update", "检查更新", "系统", "", "update",
            "jiancha gengxin check update 新版本 升级", False,
            "后台检查静态 manifest；有新版本给出非模态提示"),
    Command("rollback_update", "回退到上一版本", "系统", "", "rollback",
            "huitui rollback 恢复 旧版本 还原", False,
            "只回退程序文件，不动 settings.json 与 library.db"),
    Command("open_update_log", "打开更新日志", "系统", "", "log",
            "rizi log 日志 排查 更新", False,
            "在资源管理器里打开 %APPDATA%\\LeTu\\update.log 所在目录"),
    Command("quit", "退出乐图", "系统", "", "close",
            "tuichu 退出 关闭 结束", False, "保存设置并退出"),
)

_BY_ID = {c.id: c for c in COMMANDS}

# 常驻底栏的高频动作（渐进披露：只露出这些，其余进「更多」）
PRIMARY_IDS = ("rotate", "edit", "ocr_current", "pick_text", "copy_image")


def all_commands() -> tuple[Command, ...]:
    return COMMANDS


def get(cmd_id: str) -> Command | None:
    return _BY_ID.get(cmd_id)


def by_group(group: str) -> list[Command]:
    """按注册顺序取某一组；顺序即菜单顺序。"""
    return [c for c in COMMANDS if c.group == group]


def shortcut_text(cmd: Command, hotkeys: dict | None = None) -> str:
    """把 @hotkey:xxx / @win:xxx 解析成用户当前设置的键位。

    v2.5.2：窗口内键位与全局键位是两份配置（全局必须是组合键），这里按
    前缀分别取，保证菜单 / 托盘 / 命令面板 / 设置页读到的都是同一份新值。
    """
    seq = cmd.shortcut
    if seq.startswith("@hotkey:") or seq.startswith("@win:"):
        is_window = seq.startswith("@win:")
        key = seq.split(":", 1)[1]
        if hotkeys is None:
            from .config import settings
            hotkeys = settings.window_hotkeys if is_window else settings.hotkeys
        return str(hotkeys.get(key, "") or "")
    return seq


def _subseq(needle: str, hay: str) -> bool:
    """英文 / 拼音的松散子序列匹配：'dy' 能命中 'dayin 打印'。"""
    it = iter(hay)
    return all(ch in it for ch in needle)


def search(query: str, hotkeys: dict | None = None, limit: int = 40) -> list[Command]:
    """模糊搜索：标题 > 别名 > 分组 > id > 快捷键，再按分组顺序稳定排序。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    scored: list[tuple[int, int, Command]] = []
    for i, c in enumerate(COMMANDS):
        title = c.title.lower()
        hay = " ".join((title, c.keywords.lower(), c.group, c.id.replace("_", " "),
                        c.description.lower(), shortcut_text(c, hotkeys).lower()))
        if q in title:
            score = 1000
        elif q in c.keywords.lower():
            score = 700
        elif q in hay:
            score = 500
        elif _subseq(q, hay.replace(" ", "")):
            score = 250
        else:
            continue
        # 同分时按注册表顺序，保证结果稳定
        scored.append((-score, i, c))
    scored.sort()
    return [c for _, _, c in scored[:limit]]


def group_label(group: str) -> str:
    hints = {
        "创建": "从屏幕上取东西进来",
        "识别": "把图片和文字里的信息读出来",
        "编辑": "改动当前这张图",
        "输出": "把图送出去",
        "查看": "看图过程本身",
        "系统": "应用自身",
    }
    return hints.get(group, group)

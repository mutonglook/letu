/* ============================================================================
   乐图 3.0 · 设置页 schema（8 页 39 项）
   来源：resources/settings-schema.json（8 页 39 项文案、分组、描述）
        + docs/architecture.md §4.3（逐项补 key / 控件类型 / 范围 / 单位）
   规则：
     * `key` 是 wire 键名（camelCase），与 app/config.py 的 DEFAULT_SETTINGS 一一对应；
     * `opts` 是 [wire 值, 中文标签] 二元组，显示与存储解耦（arch §4.3 枚举段）；
     * 只读项（cacheUsageBytes / assocRegistered / updateLastChecked）用 ctrl:'usage'|'button'；
     * 39 项之外的动作行（恢复默认、导出/导入配置）放在 `actions` 里，不计入 39。
   ========================================================================== */
(function () {
  'use strict';

  var GROUPS = [
    { name: '偏好', keys: ['general', 'look', 'img', 'perf', 'act'] },
    { name: '系统', keys: ['link', 'ext'] },
    { name: '其他', keys: ['about'] }
  ];

  var PAGES = {
    general: {
      id: 'general',
      icon: 'gear',
      label: '通用',
      title: '通用设置',
      desc: '语言、主题与启动行为。修改后立即生效，无需重启。',
      groups: [
        {
          name: '界面',
          rows: [
            {
              t: '语言',
              d: '界面显示语言，跟随系统可自动切换',
              key: 'language',
              ctrl: 'select',
              opts: [
                ['system', '跟随系统'],
                ['zh-CN', '简体中文'],
                ['zh-TW', '繁體中文'],
                ['en', 'English'],
                ['ja', '日本語']
              ]
            },
            {
              t: '主题',
              d: '应用整体配色方案',
              key: 'theme',
              ctrl: 'segment',
              opts: [
                ['system', '跟随系统'],
                ['dark', '深色'],
                ['light', '浅色']
              ]
            },
            {
              t: '无边框窗口',
              d: '隐藏系统标题栏，使用自绘控件',
              key: 'framelessWindow',
              ctrl: 'switch',
              effects: ['restartHint']
            },
            {
              t: '启动时恢复上次会话',
              d: '重新打开上次浏览的图片与窗口位置',
              key: 'restoreLastSession',
              ctrl: 'switch'
            }
          ]
        },
        {
          name: '行为',
          rows: [
            {
              t: '滚轮切换图片',
              d: '滚轮切换上/下一张；按住 Ctrl 滚轮缩放',
              key: 'wheelSwitchImage',
              ctrl: 'switch'
            },
            {
              t: '双击标题栏最大化',
              d: '遵循 Windows 默认行为',
              key: 'doubleClickTitlebarMaximize',
              ctrl: 'switch'
            },
            {
              t: '关闭主窗口时',
              d: '决定点击关闭按钮后的去向',
              key: 'closeAction',
              ctrl: 'select',
              opts: [
                ['quit', '退出程序'],
                ['tray', '最小化到托盘'],
                ['ask', '每次询问']
              ]
            }
          ]
        }
      ]
    },

    look: {
      id: 'look',
      icon: 'appearance',
      label: '外观',
      title: '外观',
      desc: '画布氛围、浮层与信息显示。此处只影响呈现，不改变图片数据。',
      groups: [
        {
          name: '画布',
          rows: [
            {
              t: '背景',
              d: '图片周围的底色，深黑更适合暗光环境',
              key: 'canvasBackground',
              ctrl: 'segment',
              opts: [
                ['black', '深黑'],
                ['charcoal', '炭灰'],
                ['dominant', '取图片主色']
              ]
            },
            {
              t: '图片描边',
              d: '在图片边缘绘制 1px 亮边，便于区分深色照片',
              key: 'imageBorder',
              ctrl: 'switch'
            },
            {
              t: '圆角预览',
              d: '为图片添加 3px 圆角',
              key: 'imageRounded',
              ctrl: 'switch'
            }
          ]
        },
        {
          name: '浮层',
          rows: [
            {
              t: '工具栏自动隐藏',
              d: '鼠标静止 2.6 秒后淡出控件',
              key: 'autoHideToolbar',
              ctrl: 'switch'
            },
            {
              t: '浮层不透明度',
              d: '影响底部工具栏与菜单的透明程度',
              key: 'overlayOpacity',
              ctrl: 'range',
              min: 20,
              max: 100,
              step: 1,
              unit: '%'
            },
            {
              t: '显示 EXIF 浮层',
              d: '在图片右上角显示拍摄参数',
              key: 'showExifOverlay',
              ctrl: 'switch'
            }
          ]
        }
      ]
    },

    img: {
      id: 'img',
      icon: 'image',
      label: '图片处理',
      title: '图片处理',
      desc: '解码器、缩放算法与色彩管理。RAW 与 HEIC 需对应的解码组件。',
      groups: [
        {
          name: '解码支持',
          rows: [
            {
              t: 'HEIC / HEIF',
              d: 'Apple 设备常用格式，由 pillow-heif 提供支持',
              key: 'heicEnabled',
              ctrl: 'switch'
            },
            {
              t: 'AVIF',
              d: '新一代高压缩比格式',
              key: 'avifEnabled',
              ctrl: 'switch'
            },
            {
              t: 'RAW',
              d: '支持 CR3 / NEF / ARW / RAF 等 20 余种',
              key: 'rawEnabled',
              ctrl: 'switch'
            },
            {
              t: 'PSD 分层预览',
              d: '以合成图方式显示，不解析图层',
              key: 'psdFlattened',
              ctrl: 'switch'
            }
          ]
        },
        {
          name: '画质',
          rows: [
            {
              t: '缩放算法',
              d: 'Lanczos 最锐利，速度略慢',
              key: 'scaleAlgorithm',
              ctrl: 'select',
              opts: [
                ['nearest', '最近邻'],
                ['bilinear', '双线性'],
                ['bicubic', '双三次'],
                ['lanczos', 'Lanczos']
              ]
            },
            {
              t: '色彩管理',
              d: '决定是否按 ICC 配置文件转换色彩',
              key: 'colorManagement',
              ctrl: 'select',
              opts: [
                ['off', '关闭'],
                ['display', '跟随显示器'],
                ['srgb', '强制 sRGB'],
                ['p3', '强制 Display P3']
              ]
            }
          ]
        }
      ]
    },

    perf: {
      id: 'perf',
      icon: 'performance',
      label: '性能',
      title: '性能',
      desc: '缓存、内存与 GPU 加速。数值过高可能影响低配置设备。',
      groups: [
        {
          name: '缓存',
          rows: [
            {
              t: '缓存位置',
              d: '缩略图与解码结果存放目录',
              key: 'cacheDir',
              ctrl: 'path'
            },
            {
              t: '磁盘占用上限',
              d: '超出后自动清理最旧的缓存',
              key: 'cacheLimitGB',
              ctrl: 'range',
              min: 1,
              max: 100,
              step: 1,
              unit: 'GB'
            },
            {
              t: '当前占用',
              d: '共 0 个缓存文件',
              key: 'cacheUsageBytes',
              ctrl: 'usage',
              readonly: true,
              action: 'clearCache'
            }
          ]
        },
        {
          name: '内存',
          rows: [
            {
              t: '硬件加速',
              d: '使用 GPU 完成缩放与合成',
              key: 'hardwareAcceleration',
              ctrl: 'switch',
              effects: ['restartHint']
            },
            {
              t: '预加载相邻图片',
              d: '提前解码前后各 N 张，翻页更顺滑',
              key: 'preloadNeighbors',
              ctrl: 'number',
              min: 0,
              max: 10,
              step: 1,
              unit: '张'
            }
          ]
        }
      ]
    },

    act: {
      id: 'act',
      icon: 'actions',
      label: '动作',
      title: '动作与交互',
      desc: '鼠标与键盘的操作映射。',
      groups: [
        {
          name: '鼠标',
          rows: [
            {
              t: '双击图片',
              d: '决定画布上的双击行为',
              key: 'doubleClickCanvas',
              ctrl: 'select',
              opts: [
                ['toggleFitActual', '适应窗口 / 原始尺寸 切换'],
                ['fullscreen', '进入全屏'],
                ['none', '无操作']
              ]
            },
            {
              t: '拖入文件时',
              d: '当前已打开图片的情况下',
              key: 'dropBehavior',
              ctrl: 'select',
              opts: [
                ['replace', '替换当前'],
                ['append', '追加到列表'],
                ['newWindow', '新建窗口打开']
              ]
            },
            {
              t: '单击空白区域',
              d: '在看图态点击图片以外的区域',
              key: 'clickBlankArea',
              ctrl: 'select',
              opts: [
                ['none', '无操作'],
                ['backToGallery', '返回浏览'],
                ['closeImage', '关闭图片']
              ]
            }
          ]
        },
        {
          name: '常用快捷键',
          rows: [
            { t: '打开图片', d: '点击键帽开始录制，Esc 取消', key: 'keyOpen', ctrl: 'keys' },
            { t: '上一张 / 下一张', d: '两个方向键，用 | 分隔', key: 'keyPrevNext', ctrl: 'keys' },
            { t: '适应窗口', d: '恢复到适应窗口缩放', key: 'keyFitWindow', ctrl: 'keys' },
            { t: '截图标注', d: '全局唤起截图工具', key: 'keyScreenshot', ctrl: 'keys' }
          ]
        }
      ]
    },

    link: {
      id: 'link',
      icon: 'link',
      label: '文件关联',
      title: '文件关联',
      desc: '让乐图成为默认看图工具，并在资源管理器中提供右键与缩略图。',
      groups: [
        {
          name: '系统集成',
          rows: [
            {
              t: '默认打开方式',
              d: '尚未关联任何格式',
              key: 'assocRegistered',
              ctrl: 'button',
              readonly: true,
              action: 'setDefaultApps',
              label: '设为默认'
            },
            {
              t: '右键菜单',
              d: '在资源管理器右键菜单中加入「用乐图打开」',
              key: 'explorerContextMenu',
              ctrl: 'switch'
            },
            {
              t: '文件夹缩略图',
              d: '在资源管理器中显示图片缩略图预览',
              key: 'folderThumbnail',
              ctrl: 'switch'
            }
          ]
        }
      ]
    },

    ext: {
      id: 'ext',
      icon: 'extensions',
      label: '扩展功能',
      title: '扩展功能',
      desc: '可选模块，按需启用。',
      groups: [
        {
          name: '截图',
          rows: [
            {
              t: '截图工具',
              d: '框选、标注、贴图与复制到剪贴板',
              key: 'screenshotTool',
              ctrl: 'switch'
            },
            {
              t: '截图后',
              d: '默认动作',
              key: 'afterShot',
              ctrl: 'segment',
              opts: [
                ['copy', '复制'],
                ['save', '保存'],
                ['both', '两者']
              ]
            },
            {
              t: '默认保存位置',
              d: '截图保存的目录',
              key: 'screenshotDir',
              ctrl: 'path'
            }
          ]
        }
      ]
    },

    about: {
      id: 'about',
      icon: 'info',
      label: '关于',
      title: '关于乐图',
      desc: '版本 {version} · 构建 {build}',
      groups: [
        {
          name: '版本',
          rows: [
            {
              t: '检查更新',
              d: '上次检查：从未',
              key: 'updateLastChecked',
              ctrl: 'button',
              readonly: true,
              action: 'checkUpdate',
              label: '检查'
            },
            {
              t: '参与体验计划',
              d: '提前获得测试版本',
              key: 'experienceProgram',
              ctrl: 'switch'
            }
          ]
        }
      ],
      actions: [
        {
          name: '维护',
          rows: [
            {
              t: '恢复默认设置',
              d: '把 39 项设置全部还原为出厂值，窗口位置不受影响',
              ctrl: 'button',
              action: 'reset',
              label: '恢复默认',
              danger: true
            },
            {
              t: '导出配置',
              d: '把当前设置导出为 JSON，便于备份或在其它设备导入',
              ctrl: 'button',
              action: 'exportConfig',
              label: '导出'
            },
            {
              t: '导入配置',
              d: '从 JSON 文件恢复设置，非法项会被忽略',
              ctrl: 'button',
              action: 'importConfig',
              label: '导入'
            }
          ]
        },
        {
          name: '许可',
          rows: [
            {
              t: '开源许可',
              d: 'PySide6 / Qt (LGPL-3.0) · Pillow (HPND) · pillow-heif (BSD-3-Clause) · mss (MIT)',
              ctrl: 'button',
              action: 'copyLicense',
              label: '复制'
            }
          ]
        }
      ]
    }
  };

  /** 统计渲染项数，供自检断言 39 项。 */
  function countRows() {
    var total = 0;
    Object.keys(PAGES).forEach(function (id) {
      PAGES[id].groups.forEach(function (group) {
        total += group.rows.length;
      });
    });
    return total;
  }

  /** 值 → 中文标签（下拉 / 分段 / 只读展示共用）。 */
  function optionLabel(row, value) {
    if (!row || !row.opts) {
      return value === null || value === undefined ? '' : String(value);
    }
    for (var i = 0; i < row.opts.length; i += 1) {
      if (row.opts[i][0] === value) {
        return row.opts[i][1];
      }
    }
    return value === null || value === undefined ? '' : String(value);
  }

  var Letu = (window.Letu = window.Letu || {});
  Letu.schema = {
    groups: GROUPS,
    pages: PAGES,
    pageIds: ['general', 'look', 'img', 'perf', 'act', 'link', 'ext', 'about'],
    countRows: countRows,
    optionLabel: optionLabel
  };
  Letu.schema.rowCount = countRows();
})();

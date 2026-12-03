/* ============================================================================
   乐图 3.0 · 图标系统
   24 viewBox / fill:none / round 端点 / currentColor，描边按显示尺寸自动补偿
   （规范 §3.1 描边补偿表）。
   路径来源：letu3/resources/icons.json（44 个），另补 1 个 titlebar 用的 menu。
   ========================================================================== */
(function () {
  'use strict';

  var PATHS = {
    'search': '<circle cx="11" cy="11" r="7"/><path d="M16.2 16.2L20 20"/>',
    'minimize': '<path d="M6 12h12"/>',
    'maximize': '<rect x="6.5" y="6.5" width="11" height="11" rx="1.6"/>',
    // 还原：与 maximize 同一几何语言的「双层方框」（Windows 标题栏惯例）
    'restore':
      '<path d="M9 9.5V7.6A1.6 1.6 0 0 1 10.6 6h6.8A1.6 1.6 0 0 1 19 7.6v6.8' +
      'a1.6 1.6 0 0 1-1.6 1.6H15.4"/><rect x="5" y="9.4" width="9.4" height="9.4" rx="1.6"/>',
    'close': '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    'chevron-right': '<path d="M9.5 6l6 6-6 6"/>',
    'chevron-left': '<path d="M14.5 6l-6 6 6 6"/>',
    'check': '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    'info': '<circle cx="12" cy="12" r="8.4"/><path d="M12 11v5.2M12 8.1v.1"/>',
    // 齿轮：菜单「设置」用（`general` 是设置滑块，16px 下不可辨，故单独补一枚）
    'gear':
      '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.9l.1.1a2 2 0 11-2.8 2.8l-.1-.1' +
      'a1.7 1.7 0 00-2.9 1.2 2 2 0 11-4 0 1.7 1.7 0 00-2.9-1.2l-.1.1a2 2 0 11-2.8-2.8l.1-.1A1.7 1.7 0 00' +
      '3.5 15a2 2 0 110-4 1.7 1.7 0 001.2-2.9l-.1-.1a2 2 0 112.8-2.8l.1.1A1.7 1.7 0 009.5 4.1a2 2 0 114 0 ' +
      '1.7 1.7 0 002.9 1.2l.1-.1a2 2 0 112.8 2.8l-.1.1A1.7 1.7 0 0020.5 11a2 2 0 110 4z"/>',
    'performance': '<path d="M13 3L5 13.5h5L10 21l8-10.5h-5L13 3z"/>',
    'appearance': '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4"/>',
    'image': '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><circle cx="8.5" cy="10" r="1.6"/><path d="M3.6 17l4.6-5 3.4 3.6 2.6-2.4 6.2 6"/>',
    'general': '<circle cx="12" cy="12" r="3"/><path d="M4 8h3M17 8h3M4 16h3M17 16h3"/><circle cx="12" cy="8" r="2"/><circle cx="12" cy="16" r="2"/>',
    'actions': '<rect x="3" y="6.5" width="18" height="12" rx="2"/><path d="M7 10h3M7 13h5M15.5 10.5h1.5M15.5 13h1.5"/>',
    'link': '<path d="M10 13.5a3.5 3.5 0 005 0l3-3a3.5 3.5 0 10-5-5l-1 1"/><path d="M14 10.5a3.5 3.5 0 00-5 0l-3 3a3.5 3.5 0 105 5l1-1"/>',
    'extensions': '<path d="M9 4H6a2 2 0 00-2 2v3M15 4h3a2 2 0 012 2v3M20 15v3a2 2 0 01-2 2h-3M9 20H6a2 2 0 01-2-2v-3"/><circle cx="12" cy="12" r="2.2"/>',
    'grid-size': '<rect x="3" y="3" width="7.5" height="7.5" rx="1.6"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.6"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.6"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.6"/>',
    'sort': '<path d="M4 7h16M6 12h12M9 17h6"/>',
    'save': '<path d="M12 4v10M12 14l-3.4-3.4M12 14l3.4-3.4"/><path d="M5 19h14"/>',
    'rect': '<rect x="4" y="5.5" width="16" height="13" rx="1.8"/>',
    'ellipse': '<ellipse cx="12" cy="12" rx="8" ry="6.4"/>',
    'arrow': '<path d="M5 19L18.5 5.5M18.5 5.5h-5.6M18.5 5.5v5.6"/>',
    'line': '<path d="M5 19L19 5"/>',
    // 马克笔：笔身 + 下划的一笔。原先是「笔尖 + 斜线」，16px 下和 ✗ 撞脸，
    // 客户确认时被当成删除键，所以换成「笔尖 + 底部涂痕」的写法。
    'marker':
      '<path d="M14.4 3.9l5.7 5.7-7.9 7.9H6.5v-5.7l7.9-7.9z"/>' +
      '<path d="M12.4 5.9l5.7 5.7"/><path d="M4 20.2h16"/>',
    'mosaic': '<rect x="4" y="4" width="4.6" height="4.6"/><rect x="9.7" y="9.7" width="4.6" height="4.6"/><rect x="15.4" y="4" width="4.6" height="4.6"/><rect x="4" y="15.4" width="4.6" height="4.6"/><rect x="15.4" y="15.4" width="4.6" height="4.6"/>',
    'text': '<path d="M5 6h14M12 6v13"/>',
    'number': '<circle cx="12" cy="12" r="8.2"/><path d="M11 9.6l1.5-.9v6.6"/>',
    'zoom-lens': '<circle cx="11" cy="11" r="6.2"/><path d="M15.6 15.6L20 20M11 8.4v5.2M8.4 11h5.2"/>',
    'crop': '<path d="M6 3v14a3 3 0 003 3h12"/><path d="M3 6h14a3 3 0 013 3v12"/>',
    'undo': '<path d="M4 9h6M4 9V3"/><path d="M4.6 9.2A8 8 0 1112 20"/>',
    'redo': '<path d="M20 9h-6M20 9V3"/><path d="M19.4 9.2A8 8 0 1012 20"/>',
    'pin': '<path d="M9.4 4h5.2l-1 5.6 4 3v2.2H6.4v-2.2l4-3L9.4 4z"/><path d="M12 15v5"/>',
    'prev': '<path d="M14.5 6l-6 6 6 6"/>',
    'next': '<path d="M9.5 6l6 6-6 6"/>',
    'zoom-out': '<path d="M5 12h14"/>',
    'zoom-in': '<path d="M12 5v14M5 12h14"/>',
    'fit': '<path d="M9 4H5.5A1.5 1.5 0 004 5.5V9M15 4h3.5A1.5 1.5 0 0120 5.5V9M20 15v3.5a1.5 1.5 0 01-1.5 1.5H15M9 20H5.5A1.5 1.5 0 014 18.5V15"/>',
    'actual': '<path d="M4 9V5.5A1.5 1.5 0 015.5 4H9M15 4h3.5A1.5 1.5 0 0120 5.5V9M20 15v3.5a1.5 1.5 0 01-1.5 1.5H15M9 20H5.5A1.5 1.5 0 014 18.5V15"/><circle cx="12" cy="12" r="2.2"/>',
    'rotate-left': '<path d="M4 9h6M4 9V3"/><path d="M4.6 9.2A8 8 0 1112 20"/>',
    'flip-h': '<path d="M12 3v18"/><path d="M8.5 7L4 12l4.5 5V7zM15.5 7L20 12l-4.5 5V7z"/>',
    'capture': '<path d="M4 8.5V6a2 2 0 012-2h2.5M15.5 4H18a2 2 0 012 2v2.5M20 15.5V18a2 2 0 01-2 2h-2.5M8.5 20H6a2 2 0 01-2-2v-2.5"/><circle cx="12" cy="12" r="3"/>',
    'fullscreen': '<path d="M4 9V4h5M20 15v5h-5M20 9V4h-5M4 15v5h5"/>',
    'pen': '<path d="M4 20l3.6-.9 11-11-2.7-2.7-11 11L4 20z"/><path d="M14.5 7.2l2.7 2.7"/>',
    'copy': '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    'x': '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    /* 标题栏菜单键：规范 30 图标清单未含，沿用原型的三横线 */
    'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>'
  };

  /**
   * 描边补偿（规范 §3.1 表）：
   *   13–14px  -> 1.6 / 1.5
   *   15–16px  -> 1.4
   *   17–18px  -> 1.6   （看图左右切换箭头）
   *   22–30px  -> 1.4 / 1.35
   *   其它     -> 1.4
   */
  function strokeFor(size) {
    if (size <= 13) return 1.6;
    if (size <= 14) return 1.5;
    if (size <= 16) return 1.4;
    if (size <= 18) return 1.6;
    if (size <= 26) return 1.4;
    if (size <= 30) return 1.35;
    return 1.4;
  }

  /**
   * 生成一个图标 SVG 字符串。
   * @param {string} name 图标名
   * @param {number} [size=16] 显示尺寸（px）
   * @param {number} [overrideStroke] 强制描边宽度
   */
  function icon(name, size, overrideStroke) {
    var path = PATHS[name];
    if (!path) {
      return '';
    }
    var px = size || 16;
    var stroke = overrideStroke || strokeFor(px);
    // 齿轮齿多，小尺寸按通用表会糊成一朵花，单独提到 1.5（规范 §3.1 允许的上限内）
    if (!overrideStroke && name === 'gear' && px <= 18) {
      stroke = 1.5;
    }
    return '<svg width="' + px + '" height="' + px + '" viewBox="0 0 24 24" fill="none" ' +
      'stroke="currentColor" stroke-width="' + stroke + '" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
      path + '</svg>';
  }

  /** 把页面里所有 [data-icon] 元素填上 SVG。 */
  function hydrateIcons(root) {
    var scope = root || document;
    var nodes = scope.querySelectorAll('[data-icon]');
    for (var i = 0; i < nodes.length; i += 1) {
      var node = nodes[i];
      var size = Number(node.getAttribute('data-icon-size')) || 16;
      node.innerHTML = icon(node.getAttribute('data-icon'), size);
    }
  }

  var Letu = (window.Letu = window.Letu || {});
  Letu.icon = icon;
  Letu.iconPaths = PATHS;
  Letu.strokeFor = strokeFor;
  Letu.hydrateIcons = hydrateIcons;
})();

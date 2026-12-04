/* ============================================================================
   乐图 3.0 · 设置页逻辑（T03）
   职责：
     1. 渲染 8 页 / 39 项（数据全部来自 ui/settings/schema.js，本文件不含文案）
     2. 8 类控件：switch / segment / select / range / number / path / keys / button
        （另含只读的 usage）
     3. 写入即生效：settings.set → 后端 300ms 去抖落盘 → valuesChanged 广播
     4. 搜索：同时过滤左侧导航与右侧行；Ctrl+K 聚焦、Esc 清空
     5. 快捷键录制：点击键帽进入录制，Esc 取消，冲突由后端 validate_combo 判定
     6. 危险操作（清空缓存 / 恢复默认 / 设为默认）全部过 app.confirm 二次确认
   约定：所有 HTML 都先经 esc() 转义；事件全部用委托，重渲染后无需重新绑定。
   ========================================================================== */
(function () {
  'use strict';

  var Letu = window.Letu;
  var Py = window.Py;
  var schema = Letu.schema;

  var HOTKEY_KEYS = ['keyOpen', 'keyPrevNext', 'keyFitWindow', 'keyScreenshot'];
  var CLEAR_ERROR_MS = 2600;
  var SLIDER_COMMIT_MS = 140;

  var el = {};
  var sliderTimers = {};

  var State = {
    values: {},
    meta: {},
    labels: {},
    cacheCount: 0,
    page: 'general',
    query: '',
    recording: null,
    loaded: false,
    errorTimers: {},
    zoomFactor: 1.0
  };

  /** QWebEngine 页面缩放的最后一个已确认值，回滚时回到这里。 */
  var zoomConfirmed = 1.0;

  /** QWebEngine 页面缩放：0.5–2.0，步长 0.1，只作用于设置页这一份 QWebEnginePage。 */
  function applyPageZoom(factor) {
    var value = Math.max(0.5, Math.min(2.0, Math.round(factor * 10) / 10));
    // 乐观更新：快速连点/连滚时下一次调用要基于最新值，不能等上一轮 Promise 回来。
    State.zoomFactor = value;
    Py.call('app', 'setPageZoom', { factor: value })
      .then(function (result) {
        var actual = result && typeof result.factor === 'number' ? result.factor : value;
        zoomConfirmed = actual;
        State.zoomFactor = actual;
        var percent = Math.round(actual * 100);
        Letu.toast('页面缩放 ' + percent + '%');
      })
      .catch(function () {
        // 只在自己的乐观值仍是当前值时回滚，避免覆盖后续成功的操作。
        if (State.zoomFactor === value) {
          State.zoomFactor = zoomConfirmed;
        }
      });
  }

  /* ======================================================================== */
  /*  工具                                                                     */
  /* ======================================================================== */
  function esc(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function clamp(value, min, max) {
    var number = Number(value);
    if (isNaN(number)) {
      number = Number(min) || 0;
    }
    return Math.min(Number(max), Math.max(Number(min), number));
  }

  function appInfo() {
    return (State.meta && State.meta.appInfo) || {};
  }

  function formatChecked(iso) {
    if (!iso) {
      return '从未';
    }
    var date = new Date(iso);
    if (isNaN(date.getTime())) {
      return String(iso);
    }
    return date.getFullYear() + '-' + Letu.pad2(date.getMonth() + 1) + '-' +
      Letu.pad2(date.getDate()) + ' ' + Letu.pad2(date.getHours()) + ':' +
      Letu.pad2(date.getMinutes());
  }

  function dirname(path) {
    var text = String(path || '').replace(/[\\/]+$/, '');
    var cut = Math.max(text.lastIndexOf('\\'), text.lastIndexOf('/'));
    return cut > 0 ? text.slice(0, cut) : text;
  }

  /* ======================================================================== */
  /*  搜索匹配                                                                 */
  /* ======================================================================== */
  function rowHaystack(row) {
    var parts = [row.t, row.d, row.key, row.ctrl, row.label, row.unit];
    if (row.opts) {
      row.opts.forEach(function (opt) {
        parts.push(opt[0]);
        parts.push(opt[1]);
      });
    }
    return parts.join(' ').toLowerCase();
  }

  function rowMatches(row, query) {
    if (!query) {
      return true;
    }
    return rowHaystack(row).indexOf(query) >= 0;
  }

  function pageMatches(page, query) {
    if (!query) {
      return true;
    }
    if (String(page.label + ' ' + page.title + ' ' + page.desc).toLowerCase().indexOf(query) >= 0) {
      return true;
    }
    return page.groups.some(function (group) {
      return group.rows.some(function (row) {
        return rowMatches(row, query);
      });
    });
  }

  /* ======================================================================== */
  /*  文案                                                                     */
  /* ======================================================================== */
  function rowDescText(row) {
    if (row.ctrl === 'usage') {
      return '共 ' + State.cacheCount + ' 个缓存文件';
    }
    if (row.key === 'assocRegistered') {
      var list = State.values.assocRegistered;
      if (!list || !list.length) {
        return '尚未关联任何格式';
      }
      return '已关联 ' + list.length + ' 种格式：' + list.join(' ');
    }
    if (row.key === 'updateLastChecked') {
      return '上次检查：' + formatChecked(State.values.updateLastChecked);
    }
    return row.d || '';
  }

  function pageDescText(page) {
    var info = appInfo();
    return String(page.desc || '')
      .replace('{version}', info.version || '3.1.0')
      .replace('{build}', info.build || '—');
  }

  function pageTitleText(page) {
    return page.title || page.label;
  }

  /* ======================================================================== */
  /*  HTML                                                                    */
  /* ======================================================================== */
  function heroHtml() {
    var info = appInfo();
    return '' +
      '<div class="hero">' +
      '  <div class="logo-lg"></div>' +
      '  <div class="meta">' +
      '    <div class="name">乐图 Letu</div>' +
      '    <div class="ver">版本 ' + esc(info.version || '3.1.0') +
      ' · 构建 ' + esc(info.build || '—') + '</div>' +
      '    <div class="copy">© 2026 乐图 Letu. 保留所有权利。</div>' +
      '  </div>' +
      '</div>';
  }

  function controlHtml(row) {
    switch (row.ctrl) {
      case 'switch':
        return '<button type="button" class="switch" role="switch" aria-checked="false" ' +
          'aria-label="' + esc(row.t) + '"><span class="knob"></span></button>';

      case 'segment':
        var items = (row.opts || []).map(function (opt) {
          var value = opt[0];
          var disabled = !!(row.disabled && row.disabled.indexOf(value) >= 0);
          var soon = !!(row.soon && row.soon.indexOf(value) >= 0);
          return '<button type="button" class="seg-item' + (disabled ? ' disabled' : '') + '" ' +
            'data-value="' + esc(value) + '"' + (disabled ? ' disabled' : '') + '>' +
            esc(opt[1]) +
            (soon ? '<span class="soon">' + esc(row.soonText || '即将支持') + '</span>' : '') +
            '</button>';
        }).join('');
        return '<div class="seg">' + items + '</div>';

      case 'select':
        var options = (row.opts || []).map(function (opt) {
          return '<option value="' + esc(opt[0]) + '">' + esc(opt[1]) + '</option>';
        }).join('');
        return '<select class="sel" aria-label="' + esc(row.t) + '">' + options + '</select>';

      case 'range':
        return '<div class="rng">' +
          '<input type="range" min="' + Number(row.min) + '" max="' + Number(row.max) +
          '" step="' + Number(row.step || 1) + '" aria-label="' + esc(row.t) + '">' +
          '<span class="v"></span></div>';

      case 'number':
        return '<div class="num">' +
          '<input type="number" min="' + Number(row.min) + '" max="' + Number(row.max) +
          '" step="' + Number(row.step || 1) + '" inputmode="numeric" ' +
          'aria-label="' + esc(row.t) + '">' +
          '<span class="u">' + esc(row.unit || '') + '</span></div>';

      case 'path':
        return '<div class="pathbox">' +
          '<span class="p"></span>' +
          '<button type="button" class="btn btn-secondary" data-act="pickPath">更改</button>' +
          '<button type="button" class="btn btn-secondary" data-act="clearPath">清除</button>' +
          '</div>';

      case 'keys':
        return '<div class="keys" role="button" tabindex="0" ' +
          'aria-label="录制快捷键 ' + esc(row.t) + '">' +
          '<span class="caps"></span><span class="hint">点击录制</span></div>';

      case 'usage':
        return '<div class="usage"><span class="v"></span>' +
          '<button type="button" class="btn btn-danger" data-act="clearCache">清空</button></div>';

      case 'button':
        return '<button type="button" class="' + (row.danger ? 'btn btn-danger' : 'btn btn-secondary') +
          '" data-act="' + esc(row.action || '') + '">' + esc(row.label || '执行') + '</button>';

      default:
        return '';
    }
  }

  function rowHtml(row) {
    var key = row.key || '';
    var desc = rowDescText(row);
    return '' +
      '<div class="row' + (row.disabled ? ' disabled' : '') + '"' +
      (key ? ' data-key="' + esc(key) + '"' : '') +
      ' data-ctrl="' + esc(row.ctrl) + '">' +
      '  <div class="txt">' +
      '    <div class="t">' + esc(row.t) + '</div>' +
      '    <div class="d">' + esc(desc) + '</div>' +
      '  </div>' +
      '  <div class="ctl">' + controlHtml(row) + '</div>' +
      '</div>';
  }

  function groupHtml(group, page, rows, titleText) {
    var list = rows || group.rows;
    return '' +
      '<div class="gwrap" data-page="' + esc(page.id) + '">' +
      '  <div class="gtitle">' + esc(titleText || group.name) + '</div>' +
      '  <div class="group">' + list.map(rowHtml).join('') + '</div>' +
      '</div>';
  }

  function bodyHtml(page) {
    var html = page.id === 'about' ? heroHtml() : '';
    page.groups.forEach(function (group) {
      html += groupHtml(group, page);
    });
    (page.actions || []).forEach(function (group) {
      html += groupHtml(group, page);
    });
    return html;
  }

  /* ======================================================================== */
  /*  渲染                                                                     */
  /* ======================================================================== */
  function renderNav() {
    var query = State.query;
    var html = '';
    schema.groups.forEach(function (group) {
      var pages = group.keys
        .map(function (id) { return schema.pages[id]; })
        .filter(function (page) { return page && pageMatches(page, query); });
      if (!pages.length) {
        return;
      }
      html += '<div class="nav-group"><div class="nav-label">' + esc(group.name) + '</div>';
      pages.forEach(function (page) {
        var on = (!query && page.id === State.page) ? ' on' : '';
        html += '<div class="nv' + on + '" data-page="' + esc(page.id) + '" ' +
          'role="button" tabindex="0">' +
          '<span class="ic">' + Letu.icon(page.icon, 15) + '</span>' +
          '<span>' + esc(page.label) + '</span>' +
          (page.id === 'about'
            ? '<span class="badge">' + esc(appInfo().version || '3.1.0') + '</span>'
            : '') +
          '</div>';
      });
      html += '</div>';
    });
    if (!html) {
      html = '<div class="nav-group"><div class="nav-label">搜索</div>' +
        '<div class="empty-hit">无匹配项</div></div>';
    }
    el.nav.innerHTML = html;
  }

  function measureHead() {
    var height = el.head ? el.head.offsetHeight : 0;
    if (height > 0) {
      el.inner.style.setProperty('--head-h', height + 'px');
    }
  }

  function hydrateDynamic() {
    Letu.hydrateIcons(el.body);
  }

  function animateIn() {
    el.inner.classList.remove('enter');
    /* 强制回流，连续切换页面时动画才会重放 */
    void el.inner.offsetWidth;
    el.inner.classList.add('enter');
  }

  function renderPage() {
    var page = schema.pages[State.page] || schema.pages.general;
    el.title.textContent = pageTitleText(page);
    el.desc.textContent = pageDescText(page);
    el.body.innerHTML = bodyHtml(page);
    hydrateDynamic();
    measureHead();
    syncControls();
    el.content.scrollTop = 0;
  }

  function renderSearch() {
    var query = State.query;
    if (!query) {
      renderPage();
      return;
    }
    var hits = [];
    var total = 0;
    schema.pageIds.forEach(function (id) {
      var page = schema.pages[id];
      page.groups.forEach(function (group) {
        var rows = group.rows.filter(function (row) { return rowMatches(row, query); });
        if (rows.length) {
          hits.push({ page: page, group: group, rows: rows });
          total += rows.length;
        }
      });
    });

    el.title.textContent = '搜索「' + query + '」';
    if (!total) {
      el.desc.textContent = '没有匹配的设置项，换个关键词试试';
      el.body.innerHTML = '<div class="empty-hit">没有找到包含 <b>' + esc(query) + '</b> 的设置项</div>';
      measureHead();
      return;
    }

    var pageCount = {};
    hits.forEach(function (hit) { pageCount[hit.page.id] = true; });
    el.desc.textContent = '在 ' + Object.keys(pageCount).length + ' 个页面找到 ' + total + ' 项设置';

    el.body.innerHTML = hits.map(function (hit) {
      return groupHtml(
        hit.group,
        hit.page,
        hit.rows,
        hit.page.label + ' · ' + hit.group.name
      );
    }).join('');
    hydrateDynamic();
    measureHead();
    syncControls();
    el.content.scrollTop = 0;
  }

  function setQuery(text) {
    State.query = String(text || '').trim().toLowerCase();
    renderNav();
    renderSearch();
  }

  function showPage(id, options) {
    var opts = options || {};
    if (!schema.pages[id]) {
      id = 'general';
    }
    State.page = id;
    if (State.query) {
      State.query = '';
      el.q.value = '';
    }
    renderNav();
    renderPage();
    if (opts.animate !== false) {
      animateIn();
    }
    if (id === 'perf') {
      refreshCacheUsage();
    }
  }

  /* ======================================================================== */
  /*  控件同步                                                                 */
  /* ======================================================================== */
  function rowFor(key) {
    return el.body.querySelector('.row[data-key="' + key + '"]');
  }

  // 滑块直径（px）。必须与 settings.css 里
  // `.rng input[type="range"]::-webkit-slider-thumb { width: 12px }` 一致。
  // 改 thumb 尺寸时，这里与 CSS 必须同步改，否则填充色带会再次错位。
  var RANGE_THUMB = 12;

  /**
   * 把「已填充段」画到滑杆上。
   *
   * 原生 `input[type=range]` 的滑块中心并不按 p×W 移动，而是
   * `T/2 + p×(W−T)`（T 是滑块直径）。若渐变按 p×W 画，琥珀段就恒比滑块中心
   * 短 `T/2×(1−p)`：p=0 差 6px、p=0.5 差 3px、p=1 对齐 —— 中低段能看见灰色缺口。
   *
   * 这里直接量元素的布局宽度，用**像素**端点画渐变（不用 calc()，
   * 因为部分 QtWebEngine 版本对渐变停靠点里的 calc() 支持不稳），
   * 端点 = 滑块中心 = `T/2 + p×(W−T)`。
   */
  function paintRange(input, row) {
    var min = Number(input.min) || 0;
    var max = Number(input.max) || 100;
    var value = Number(input.value);
    if (!isFinite(value)) {
      value = min;
    }
    var percent = max > min ? ((value - min) / (max - min)) : 0;
    percent = Math.max(0, Math.min(1, percent));
    var width = 0;
    var rect = input.getBoundingClientRect ? input.getBoundingClientRect() : null;
    if (rect && rect.width) {
      width = rect.width;                        // 亚像素宽度，比 clientWidth 准
    } else if (input.clientWidth) {
      width = input.clientWidth;
    }
    var thumb = RANGE_THUMB;
    if (!width) {
      // 所在页面还没显示（display:none）时量不到宽度，先用百分比兜底，
      // 页面切回来时 ResizeObserver 会按真实宽度重画一次。
      var pct = (percent * 100).toFixed(2) + '%';
      input.style.background = 'linear-gradient(90deg,' +
        'var(--accent) 0,var(--accent) ' + pct + ',' +
        'rgba(255,255,255,.10) ' + pct + ',' +
        'rgba(255,255,255,.10) 100%)';
    } else {
      var fill = width > thumb ? (thumb / 2 + (width - thumb) * percent) : width * percent;
      fill = Math.max(0, Math.min(width, fill));
      input.style.background = 'linear-gradient(90deg,' +
        'var(--accent) 0,var(--accent) ' + fill.toFixed(2) + 'px,' +
        'rgba(255,255,255,.10) ' + fill.toFixed(2) + 'px,' +
        'rgba(255,255,255,.10) 100%)';
    }
    var label = row.querySelector('.rng .v');
    if (label) {
      var meta = schemaRow(row.getAttribute('data-key')) || {};
      label.textContent = String(value) + (meta.unit || '');
    }
  }

  /** 宽度变了就重画所有滑杆（窗口缩放、侧栏收起、软渲染降级都会改宽度）。 */
  function repaintRanges() {
    var nodes = el.body ? el.body.querySelectorAll('.row input[type="range"]') : [];
    Array.prototype.forEach.call(nodes, function (input) {
      var rowNode = input.closest ? input.closest('.row') : null;
      if (rowNode) {
        paintRange(input, rowNode);
      }
    });
  }

  function keyCapsHtml(key) {
    var labels = State.labels && State.labels[key];
    if (!labels || !labels.length) {
      var raw = String(State.values[key] || '');
      labels = raw ? raw.split('|').map(function (part) { return part.trim(); })
        .filter(Boolean) : [];
    }
    if (!labels.length) {
      return '<kbd>—</kbd>';
    }
    return labels.map(function (combo) {
      return String(combo).split('+').map(function (token) {
        return '<kbd>' + esc(token) + '</kbd>';
      }).join('');
    }).join('<span class="or">/</span>');
  }

  function syncRow(node) {
    if (!node) {
      return;
    }
    var key = node.getAttribute('data-key');
    var ctrl = node.getAttribute('data-ctrl');
    var value = State.values[key];
    var descNode = node.querySelector('.txt .d');

    if (descNode) {
      descNode.textContent = rowDescText({
        ctrl: ctrl,
        key: key,
        d: (schemaRow(key) && schemaRow(key).d) || ''
      });
    }

    switch (ctrl) {
      case 'switch':
        var sw = node.querySelector('.switch');
        if (sw) {
          sw.setAttribute('aria-checked', value ? 'true' : 'false');
        }
        break;

      case 'segment':
        Array.prototype.forEach.call(node.querySelectorAll('.seg-item'), function (item) {
          item.classList.toggle('on', item.getAttribute('data-value') === String(value));
        });
        break;

      case 'select':
        var select = node.querySelector('.sel');
        if (select && value !== undefined && value !== null) {
          select.value = String(value);
        }
        break;

      case 'range':
        var range = node.querySelector('input[type="range"]');
        if (range) {
          range.value = String(value === undefined || value === null ? range.min : value);
          paintRange(range, node);
        }
        break;

      case 'number':
        var number = node.querySelector('input[type="number"]');
        if (number && document.activeElement !== number) {
          number.value = String(value === undefined || value === null ? '' : value);
        }
        break;

      case 'path':
        var pill = node.querySelector('.pathbox .p');
        if (pill) {
          var text = String(value || '');
          pill.textContent = text || '未设置';
          pill.title = text;
        }
        break;

      case 'keys':
        var caps = node.querySelector('.caps');
        if (caps && (!State.recording || State.recording.key !== key)) {
          caps.innerHTML = keyCapsHtml(key);
        }
        var hint = node.querySelector('.hint');
        if (hint && (!State.recording || State.recording.key !== key)) {
          hint.textContent = '点击录制';
        }
        break;

      case 'usage':
        var usage = node.querySelector('.usage .v');
        if (usage) {
          usage.textContent = Letu.formatBytes(Number(value) || 0);
        }
        break;

      default:
        break;
    }
  }

  function syncControls() {
    Array.prototype.forEach.call(el.body.querySelectorAll('.row[data-key]'), syncRow);
  }

  /* schema 里按 key 找行（只用于静态描述回填） */
  var rowIndex = null;

  function schemaRow(key) {
    if (!rowIndex) {
      rowIndex = {};
      schema.pageIds.forEach(function (id) {
        var page = schema.pages[id];
        page.groups.forEach(function (group) {
          group.rows.forEach(function (row) {
            if (row.key) {
              rowIndex[row.key] = row;
            }
          });
        });
      });
    }
    return rowIndex[key] || null;
  }

  /* ======================================================================== */
  /*  写入                                                                     */
  /* ======================================================================== */
  function markError(key, message) {
    var node = rowFor(key);
    if (!node) {
      Letu.toast(message || '写入失败', 'error');
      return;
    }
    node.classList.add('err');
    var desc = node.querySelector('.txt .d');
    if (desc) {
      desc.textContent = message || '写入失败';
    }
    if (State.errorTimers[key]) {
      clearTimeout(State.errorTimers[key]);
    }
    State.errorTimers[key] = setTimeout(function () {
      node.classList.remove('err');
      delete State.errorTimers[key];
      syncRow(node);
    }, CLEAR_ERROR_MS);
  }

  function handleEffects(effects, key) {
    var list = effects || [];
    if (list.indexOf('cacheDir') >= 0 || key === 'cacheDir') {
      refreshCacheUsage();
    }
    if (list.indexOf('restartHint') >= 0) {
      Letu.toast('该项需要重启乐图后生效');
    }
  }

  function setValue(key, value) {
    var node = rowFor(key);
    var previous = State.values[key];
    State.values[key] = value;
    syncRow(node);

    return Py.call('settings', 'set', { key: key, value: value, origin: 'ui' })
      .then(function (result) {
        State.values[key] = result.value;
        syncRow(node);
        handleEffects(result.effects, key);
        return result;
      })
      .catch(function (err) {
        State.values[key] = previous;
        syncRow(node);
        markError(key, (err && err.message) || '写入失败');
        return null;
      });
  }

  function commitSoon(key, value, delay) {
    if (sliderTimers[key]) {
      clearTimeout(sliderTimers[key]);
    }
    sliderTimers[key] = setTimeout(function () {
      delete sliderTimers[key];
      setValue(key, value);
    }, delay);
  }

  /* ======================================================================== */
  /*  会话级动作                                                               */
  /* ======================================================================== */
  function confirmDialog(options) {
    var opts = options || {};
    return Py.call('app', 'confirm', {
      title: opts.title || '确认',
      message: opts.message || '',
      confirmText: opts.confirmText || '确定',
      danger: !!opts.danger
    }).then(function (result) {
      return !!(result && result.confirmed);
    }).catch(function () {
      return false;
    });
  }

  function refreshCacheUsage() {
    return Py.call('settings', 'getCacheUsage').then(function (usage) {
      State.values.cacheUsageBytes = usage.bytes;
      State.cacheCount = usage.count || 0;
      syncRow(rowFor('cacheUsageBytes'));
    }).catch(function () {
      /* 统计失败不打断设置页 */
    });
  }

  function clearCache() {
    confirmDialog({
      title: '清空缓存',
      message: '将删除全部缩略图与解码缓存文件，图片本身不受影响。此操作不可撤销。',
      confirmText: '清空',
      danger: true
    }).then(function (ok) {
      if (!ok) {
        return null;
      }
      return Py.call('settings', 'clearCache').then(function (result) {
        State.values.cacheUsageBytes = result.bytes;
        State.cacheCount = result.count || 0;
        syncRow(rowFor('cacheUsageBytes'));
        Letu.toast('已清空缓存，释放 ' + Letu.formatBytes(result.freedBytes));
      });
    }).catch(function (err) {
      markError('cacheUsageBytes', (err && err.message) || '清空失败');
    });
  }

  function resetAll() {
    confirmDialog({
      title: '恢复默认设置',
      message: '把 39 项设置全部还原为出厂值；窗口位置与大小不受影响。此操作不可撤销。',
      confirmText: '恢复默认',
      danger: true
    }).then(function (ok) {
      if (!ok) {
        return null;
      }
      return Py.call('settings', 'reset', { scope: 'all' }).then(function (result) {
        State.values = result.values || State.values;
        return Py.call('settings', 'hotkeyLabels');
      }).then(function (labels) {
        State.labels = labels || {};
        renderPage();
        Letu.toast('已恢复默认设置');
      });
    }).catch(function (err) {
      Letu.toast((err && err.message) || '恢复失败', 'error');
    });
  }

  function exportConfig() {
    Py.call('settings', 'exportConfig', {}).then(function (result) {
      if (result && result.path) {
        Letu.toast('配置已导出');
      }
    }).catch(function (err) {
      Letu.toast((err && err.message) || '导出失败', 'error');
    });
  }

  function importConfig() {
    confirmDialog({
      title: '导入配置',
      message: '将用配置文件覆盖当前设置，非法项会被忽略。确定导入？',
      confirmText: '导入'
    }).then(function (ok) {
      if (!ok) {
        return null;
      }
      return Py.call('settings', 'importConfig', {}).then(function (result) {
        State.values = result.values || State.values;
        return Py.call('settings', 'hotkeyLabels');
      }).then(function (labels) {
        State.labels = labels || {};
        renderPage();
        Letu.toast('配置已导入');
      });
    }).catch(function (err) {
      Letu.toast((err && err.message) || '导入失败', 'error');
    });
  }

  function checkUpdate() {
    Py.call('settings', 'checkUpdate').then(function (result) {
      State.values.updateLastChecked = result.checkedAt;
      syncRow(rowFor('updateLastChecked'));
      Letu.toast(result.hasUpdate ? ('发现新版本 ' + result.latest) : '已是最新版本');
    }).catch(function (err) {
      Letu.toast((err && err.message) || '检查失败', 'error');
    });
  }

  function copyLicense() {
    var text = [
      '乐图 3.0 开源许可',
      'PySide6 / Qt — LGPL-3.0',
      'Pillow — HPND',
      'pillow-heif — BSD-3-Clause',
      'mss — MIT'
    ].join('\n');
    Py.call('app', 'copyText', { text: text }).then(function () {
      Letu.toast('许可信息已复制');
    }).catch(function () {
      Letu.toast('复制失败', 'error');
    });
  }

  function setDefaultApps() {
    confirmDialog({
      title: '设为默认打开方式',
      message: '将把 jpg / png / webp / gif / bmp / tif / heic / avif 关联到乐图。' +
        '写入当前用户注册表，无需管理员权限。',
      confirmText: '设为默认'
    }).then(function (ok) {
      if (!ok) {
        return null;
      }
      return Py.call('settings', 'setDefaultApps', { exts: [], enable: true }).then(function (result) {
        State.values.assocRegistered = result.registered || [];
        syncRow(rowFor('assocRegistered'));
        Letu.toast('已关联 ' + State.values.assocRegistered.length + ' 种格式');
      });
    }).catch(function (err) {
      markError('assocRegistered', (err && err.message) || '关联失败');
    });
  }

  /* ======================================================================== */
  /*  路径                                                                     */
  /* ======================================================================== */
  function pickPath(key) {
    var current = String(State.values[key] || '');
    var pending;
    if (key === 'screenshotDir') {
      /* Windows 没有"选目录并命名文件"的对话框：用 pickSave 选目标文件，取所在目录 */
      pending = Py.call('app', 'pickSave', {
        suggestedName: '乐图截图.png',
        startDir: current
      }).then(function (result) {
        return result && result.path ? dirname(result.path) : null;
      });
    } else {
      pending = Py.call('app', 'pickFolder', { startDir: current })
        .then(function (result) {
          return (result && result.path) || null;
        });
    }
    pending.then(function (chosen) {
      if (!chosen || chosen === current) {
        return null;
      }
      return setValue(key, chosen);
    }).catch(function (err) {
      markError(key, (err && err.message) || '选择目录失败');
    });
  }

  function clearPath(key) {
    var defaults = (State.meta && State.meta.defaults) || {};
    var paths = (State.meta && State.meta.paths) || {};
    var fallback = key === 'screenshotDir' ? paths.shotDir : paths.cacheDir;
    var target = String(defaults[key] || fallback || '');
    if (!target) {
      markError(key, '没有可用的默认目录');
      return;
    }
    confirmDialog({
      title: '恢复默认目录',
      message: '把「' + (schemaRow(key) ? schemaRow(key).t : key) + '」恢复为默认值：\n' + target,
      confirmText: '恢复'
    }).then(function (ok) {
      if (!ok) {
        return null;
      }
      return setValue(key, target).then(function (result) {
        if (result) {
          Letu.toast('已恢复默认目录');
        }
      });
    });
  }

  /* ======================================================================== */
  /*  快捷键录制                                                               */
  /* ======================================================================== */
  var KEY_NAMES = {
    ArrowLeft: 'Left',
    ArrowRight: 'Right',
    ArrowUp: 'Up',
    ArrowDown: 'Down',
    ' ': 'Space',
    Escape: 'Esc',
    Delete: 'Delete',
    Backspace: 'Backspace',
    Home: 'Home',
    End: 'End',
    PageUp: 'PageUp',
    PageDown: 'PageDown',
    Enter: 'Enter',
    Tab: 'Tab',
    Insert: 'Insert'
  };

  function isModifier(key) {
    return ['Control', 'Shift', 'Alt', 'Meta', 'CapsLock', 'Dead'].indexOf(key) >= 0;
  }

  function comboFromEvent(event) {
    var parts = [];
    if (event.ctrlKey) { parts.push('Ctrl'); }
    if (event.shiftKey) { parts.push('Shift'); }
    if (event.altKey) { parts.push('Alt'); }
    if (event.metaKey) { parts.push('Win'); }
    var key = event.key;
    var name = KEY_NAMES[key] || (String(key).length === 1 ? String(key).toUpperCase() : key);
    parts.push(name);
    return parts.join('+');
  }

  function startRecord(key, node) {
    if (State.recording) {
      stopRecord(true);
    }
    Py.call('settings', 'beginHotkeyRecord', { key: key }).then(function () {
      State.recording = { key: key, node: node };
      node.classList.add('recording');
      var caps = node.querySelector('.caps');
      if (caps) {
        caps.innerHTML = '<kbd>…</kbd>';
      }
      var hint = node.querySelector('.hint');
      if (hint) {
        hint.textContent = '按下按键 · Esc 取消';
      }
    }).catch(function (err) {
      Letu.toast((err && err.message) || '无法开始录制', 'error');
    });
  }

  function stopRecord(cancel) {
    if (!State.recording) {
      return;
    }
    var record = State.recording;
    State.recording = null;
    record.node.classList.remove('recording');
    syncRow(record.node);
    if (cancel) {
      Py.call('settings', 'cancelHotkeyRecord', {}).catch(function () {});
      Letu.toast('已取消录制');
    }
  }

  function finishRecord(combo) {
    if (!State.recording) {
      return;
    }
    var key = State.recording.key;
    var node = State.recording.node;
    State.recording = null;
    node.classList.remove('recording');
    syncRow(node);

    Py.call('settings', 'recordHotkey', { key: key, combo: combo })
      .then(function (result) {
        State.values[key] = result.combo;
        return Py.call('settings', 'hotkeyLabels');
      })
      .then(function (labels) {
        State.labels = labels || {};
        syncRow(rowFor(key));
        Letu.toast('快捷键已更新');
      })
      .catch(function (err) {
        syncRow(rowFor(key));
        markError(key, (err && err.message) || '快捷键冲突');
      });
  }

  /** 仅 Ctrl+滚轮缩放；裸滚轮留给列表正常滚动。 */
  function onWheel(event) {
    if (!(event.ctrlKey || event.metaKey)) {
      return;
    }
    event.preventDefault();
    applyPageZoom(State.zoomFactor + (event.deltaY < 0 ? 0.1 : -0.1));
  }

  /* ======================================================================== */
  /*  事件                                                                     */
  /* ======================================================================== */
  function bindTitlebar() {
    el.btnMin.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'minimize' }).catch(function () {});
    });
    if (el.btnZoomOut) {
      el.btnZoomOut.addEventListener('click', function () {
        applyPageZoom(State.zoomFactor - 0.1);
      });
    }
    if (el.btnZoomIn) {
      el.btnZoomIn.addEventListener('click', function () {
        applyPageZoom(State.zoomFactor + 0.1);
      });
    }
    el.btnMax.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'toggleMaximize' }).catch(function () {});
    });
    el.btnClose.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'close' }).catch(function () {});
    });
    el.btnBack.addEventListener('click', goBack);

    /* 左下角状态栏兼作最大化热区：只认双击，单击不动作，避免误触 */
    if (el.sideFoot) {
      el.sideFoot.addEventListener('dblclick', function () {
        Py.call('app', 'windowControl', { action: 'toggleMaximize' }).catch(function () {});
      });
    }

    el.tbDrag.addEventListener('pointerdown', function (event) {
      if (event.button !== 0) {
        return;
      }
      Py.call('app', 'startDrag', {}).catch(function () {});
    });

    el.titlebar.addEventListener('dblclick', function (event) {
      if (event.target.closest && event.target.closest('.ico-btn')) {
        return;
      }
      if (State.values.doubleClickTitlebarMaximize === false) {
        return;
      }
      Py.call('app', 'windowControl', { action: 'toggleMaximize' }).catch(function () {});
    });

    /* 无边框窗口：6px 边缘拖拽缩放（与看图页一致） */
    document.addEventListener('pointerdown', function (event) {
      if (event.button !== 0) {
        return;
      }
      var edges = edgeAt(event);
      if (!edges.length) {
        return;
      }
      event.preventDefault();
      Py.call('app', 'startResize', { edges: edges.join(',') }).catch(function () {});
    });
  }

  function edgeAt(event) {
    var band = 6;
    var width = window.innerWidth;
    var height = window.innerHeight;
    var edges = [];
    if (event.clientX <= band) { edges.push('left'); }
    if (event.clientX >= width - band) { edges.push('right'); }
    if (event.clientY <= band) { edges.push('top'); }
    if (event.clientY >= height - band) { edges.push('bottom'); }
    return edges;
  }

  function goBack() {
    if (State.recording) {
      stopRecord(true);
      return;
    }
    Py.call('app', 'openViewer', {}).catch(function () {});
  }

  function bindBody() {
    el.body.addEventListener('click', function (event) {
      var target = event.target;
      var rowNode = target.closest ? target.closest('.row') : null;
      var actionNode = target.closest ? target.closest('[data-act]') : null;

      /* 1) 行内动作按钮 */
      if (actionNode && actionNode.getAttribute('data-act')) {
        event.preventDefault();
        var action = actionNode.getAttribute('data-act');
        var key = rowNode ? rowNode.getAttribute('data-key') : '';
        if (action === 'pickPath') {
          pickPath(key);
        } else if (action === 'clearPath') {
          clearPath(key);
        } else {
          runAction(action, rowNode);
        }
        return;
      }

      if (!rowNode) {
        return;
      }
      var rowKey = rowNode.getAttribute('data-key');

      /* 2) 开关 */
      var sw = target.closest('.switch');
      if (sw && rowKey) {
        setValue(rowKey, !(State.values[rowKey] === true));
        return;
      }

      /* 3) 分段 */
      var segItem = target.closest('.seg-item');
      if (segItem && rowKey) {
        if (segItem.disabled || segItem.classList.contains('disabled')) {
          return;
        }
        setValue(rowKey, segItem.getAttribute('data-value'));
        return;
      }

      /* 4) 快捷键录制 */
      var keys = target.closest('.keys');
      if (keys && rowKey) {
        if (State.recording && State.recording.key === rowKey) {
          stopRecord(true);
        } else {
          startRecord(rowKey, keys);
        }
        return;
      }
    });

    el.body.addEventListener('change', function (event) {
      var target = event.target;
      var rowNode = target.closest ? target.closest('.row') : null;
      if (!rowNode) {
        return;
      }
      var key = rowNode.getAttribute('data-key');
      if (!key) {
        return;
      }
      if (target.classList.contains('sel')) {
        setValue(key, target.value);
        return;
      }
      if (target.type === 'number') {
        var schemaItem = schemaRow(key) || {};
        var value = clamp(target.value, schemaItem.min || 0, schemaItem.max || 100);
        target.value = String(value);
        if (State.values[key] !== value) {
          setValue(key, value);
        }
      }
    });

    el.body.addEventListener('input', function (event) {
      var target = event.target;
      var rowNode = target.closest ? target.closest('.row') : null;
      if (!rowNode || target.type !== 'range') {
        return;
      }
      var key = rowNode.getAttribute('data-key');
      paintRange(target, rowNode);
      var value = Number(target.value);
      State.values[key] = value;
      commitSoon(key, value, SLIDER_COMMIT_MS);
    });
  }

  function runAction(action, rowNode) {
    switch (action) {
      case 'clearCache':
        clearCache();
        break;
      case 'reset':
        resetAll();
        break;
      case 'exportConfig':
        exportConfig();
        break;
      case 'importConfig':
        importConfig();
        break;
      case 'checkUpdate':
        checkUpdate();
        break;
      case 'copyLicense':
        copyLicense();
        break;
      case 'setDefaultApps':
        setDefaultApps();
        break;
      default:
        Letu.toast('未实现的操作：' + action, 'error');
        break;
    }
  }

  function bindNav() {
    el.nav.addEventListener('click', function (event) {
      var item = event.target.closest ? event.target.closest('.nv') : null;
      if (!item) {
        return;
      }
      showPage(item.getAttribute('data-page'));
      var input = el.q;
      if (document.activeElement === input) {
        input.blur();
      }
    });

    el.nav.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' && event.key !== ' ') {
        return;
      }
      var item = event.target.closest ? event.target.closest('.nv') : null;
      if (!item) {
        return;
      }
      event.preventDefault();
      showPage(item.getAttribute('data-page'));
    });
  }

  function bindSearch() {
    el.q.addEventListener('input', function () {
      setQuery(el.q.value);
    });

    el.q.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        event.stopPropagation();
        if (el.q.value) {
          el.q.value = '';
          setQuery('');
        } else {
          el.q.blur();
        }
      }
    });
  }

  function onKeyDown(event) {
    /* 1) 录制态优先，任何键都不得冒泡到页面 */
    if (State.recording) {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === 'Escape') {
        stopRecord(true);
        return;
      }
      if (isModifier(event.key)) {
        return;
      }
      finishRecord(comboFromEvent(event));
      return;
    }

    /* 2) 页面缩放：Ctrl+= / Ctrl+- / Ctrl+0（与看图页图片缩放互不干扰） */
    var ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && (event.key === '=' || event.key === '+' || event.code === 'Equal')) {
      event.preventDefault();
      applyPageZoom(State.zoomFactor + 0.1);
      return;
    }
    if (ctrl && (event.key === '-' || event.key === '_' || event.code === 'Minus')) {
      event.preventDefault();
      applyPageZoom(State.zoomFactor - 0.1);
      return;
    }
    if (ctrl && (event.key === '0' || event.code === 'Digit0')) {
      event.preventDefault();
      applyPageZoom(1.0);
      return;
    }

    /* 3) Ctrl+K 聚焦搜索 */
    if (ctrl && String(event.key).toLowerCase() === 'k') {
      event.preventDefault();
      el.q.focus();
      el.q.select();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key === ',') {
      event.preventDefault();
      goBack();
      return;
    }

    /* 3) Esc：清搜索 → 返回看图 */
    if (event.key === 'Escape') {
      var inField = event.target && ['INPUT', 'SELECT', 'TEXTAREA'].indexOf(event.target.tagName) >= 0;
      if (inField) {
        return;
      }
      if (State.query) {
        el.q.value = '';
        setQuery('');
        return;
      }
      goBack();
    }
  }

  /* ======================================================================== */
  /*  信号                                                                     */
  /* ======================================================================== */
  function bindSignals() {
    Py.on('settings', 'valuesChanged', function (payload) {
      var values = (payload && payload.values) || {};
      Object.keys(values).forEach(function (key) {
        State.values[key] = values[key];
      });
      syncControls();
    });

    Py.on('settings', 'hotkeyRecorded', function (payload) {
      if (!payload || !payload.key) {
        return;
      }
      State.values[payload.key] = payload.combo;
      syncRow(rowFor(payload.key));
    });

    Py.on('settings', 'hotkeyRecordFailed', function (payload) {
      if (!payload || !payload.key) {
        return;
      }
      var reason = payload.reason === 'conflict' ? '该组合已被其它快捷键占用' : '该组合不可用';
      markError(payload.key, reason);
    });

    Py.on('settings', 'cacheChanged', function (payload) {
      if (!payload) {
        return;
      }
      State.values.cacheUsageBytes = payload.bytes;
      State.cacheCount = payload.count || 0;
      syncRow(rowFor('cacheUsageBytes'));
    });

    Py.on('settings', 'applyFailed', function (payload) {
      if (!payload || !payload.key) {
        return;
      }
      markError(payload.key, payload.message || '生效失败');
    });

    Py.on('app', 'themeChanged', function (payload) {
      var info = payload || {};
      document.documentElement.setAttribute(
        'data-theme', info.resolved === 'light' ? 'light' : 'dark'
      );
    });

    Py.on('app', 'windowStateChanged', function (payload) {
      var state = payload && payload.state;
      var icon = state === 'maximized' ? 'restore' : 'maximize';
      el.btnMax.innerHTML = Letu.icon(icon, 15);
      el.btnMax.title = state === 'maximized' ? '向下还原' : '最大化';
    });

    /* 路由：viewer 菜单「设置」可指定落到哪一页 */
    Py.on('app', 'routeChanged', function (payload) {
      if (!payload || payload.route !== 'settings') {
        return;
      }
      showPage(payload.page || 'general');
    });

    Py.on('app', 'toast', function (payload) {
      if (payload && payload.message) {
        Letu.toast(payload.message, payload.kind);
      }
    });
  }

  /* ======================================================================== */
  /*  启动                                                                     */
  /* ======================================================================== */
  function cacheElements() {
    el.win = document.getElementById('win');
    el.titlebar = document.getElementById('titlebar');
    el.tbDrag = document.getElementById('tbDrag');
    el.btnZoomOut = document.getElementById('btnZoomOut');
    el.btnZoomIn = document.getElementById('btnZoomIn');
    el.btnMin = document.getElementById('btnMin');
    el.btnMax = document.getElementById('btnMax');
    el.btnClose = document.getElementById('btnClose');
    el.btnBack = document.getElementById('btnBack');
    el.sideFoot = document.getElementById('sideFoot');
    el.q = document.getElementById('q');
    el.nav = document.getElementById('nav');
    el.content = document.getElementById('content');
    el.inner = document.getElementById('contentInner');
    el.head = document.getElementById('pageHead');
    el.title = document.getElementById('pageTitle');
    el.desc = document.getElementById('pageDesc');
    el.body = document.getElementById('pageBody');
  }

  function mergeMeta(meta, env) {
    var merged = meta || {};
    if (!merged.appInfo && env && env.appInfo) {
      merged.appInfo = env.appInfo;
    }
    return merged;
  }

  function boot() {
    cacheElements();
    renderNav();
    Letu.hydrateIcons(document);
    bindTitlebar();
    bindNav();
    bindSearch();
    bindBody();
    bindSignals();
    document.addEventListener('keydown', onKeyDown, true);
    document.addEventListener('wheel', onWheel, { passive: false });
    window.addEventListener('resize', function () {
      measureHead();
      repaintRanges();          // 宽度变了，滑杆填充端点要按新宽度重算
    });
    if (typeof ResizeObserver === 'function') {
      // 侧栏折叠 / 窗口变宽不改 window 尺寸时，用观察器兜住
      var observer = new ResizeObserver(function () {
        repaintRanges();
      });
      observer.observe(el.body);
    }

    Py.ready
      .then(function () {
        return Promise.all([
          Py.call('app', 'getEnvInfo', {}),
          Py.call('settings', 'load', {})
        ]);
      })
      .then(function (results) {
        var env = results[0] || {};
        var data = results[1] || {};
        document.documentElement.setAttribute(
          'data-theme', env.resolved === 'light' ? 'light' : 'dark'
        );
        if (env.softwareRender) {
          document.body.classList.add('swrender');
        }
        State.meta = mergeMeta(data.meta, env);
        State.values = data.values || {};
        State.cacheCount = 0;
        if (typeof env.pageZoom === 'number') {
          State.zoomFactor = env.pageZoom;
          zoomConfirmed = env.pageZoom;
        }
        if (env.page && schema.pages[env.page]) {
          State.page = env.page;
        }
        return Py.call('settings', 'hotkeyLabels', {});
      })
      .then(function (labels) {
        State.labels = labels || {};
        State.loaded = true;
        renderNav();
        renderPage();
        measureHead();
        el.win.classList.add('ui');
        requestAnimationFrame(makeVisible);
        /* 缓存文件数不在 values 里，进页面先统计一次，搜索态也能显示正确 */
        refreshCacheUsage();
      })
      .catch(function (err) {
        console.error('[settings] boot failed', err);
        el.win.classList.add('ui');
        Letu.toast((err && err.message) || '设置加载失败', 'error');
      });
  }

  function makeVisible() {
    document.body.classList.add('ready');
    el.win.classList.add('ui');
  }

  /* ======================================================================== */
  /*  自检（供 _selftest 使用）                                                */
  /* ======================================================================== */
  function selftest() {
    var host = document.createElement('div');
    host.style.cssText = 'position:fixed;left:-99999px;top:0;width:760px;';
    document.body.appendChild(host);

    var report = {
      pageCount: schema.pageIds.length,
      schemaRows: schema.countRows(),
      rows: 0,
      pages: [],
      keys: [],
      duplicates: [],
      missingKeys: []
    };
    var seen = {};

    schema.pageIds.forEach(function (id) {
      var page = schema.pages[id];
      host.innerHTML = bodyHtml(page);            /* 真实渲染一遍再数 */
      var nodes = host.querySelectorAll('.row[data-key]');
      report.pages.push({ id: id, label: page.label, rendered: nodes.length });
      report.rows += nodes.length;
      Array.prototype.forEach.call(nodes, function (node) {
        var key = node.getAttribute('data-key');
        if (seen[key]) {
          report.duplicates.push(key);
        }
        seen[key] = true;
        report.keys.push(key);
      });
      page.groups.forEach(function (group) {
        group.rows.forEach(function (row) {
          if (!row.key) {
            report.missingKeys.push(id + ':' + row.t);
          }
        });
      });
    });

    host.innerHTML = '';
    host.parentNode.removeChild(host);

    report.uniqueKeys = Object.keys(seen).length;
    report.pass = report.rows === 39 &&
      report.schemaRows === 39 &&
      report.pageCount === 8 &&
      report.duplicates.length === 0 &&
      report.missingKeys.length === 0;
    return report;
  }

  /* ======================================================================== */
  /*  对外（_selftest 通过 --after-js 调用）                                    */
  /* ======================================================================== */
  Letu.settings = {
    state: State,
    showPage: showPage,
    /* 自检用：同时把关键词写进搜索框，截图才和状态一致 */
    search: function (text) {
      el.q.value = String(text || '');
      setQuery(text);
    },
    selftest: selftest,
    refreshCacheUsage: refreshCacheUsage,
    currentPage: function () { return State.page; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

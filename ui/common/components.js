/* ============================================================================
   乐图 3.0 · 组件构造与状态机（三个页面共用）
   提供：toast / switch / segment / select / chips / menu / 数字格式化
   只操作 DOM，不含业务逻辑。
   ========================================================================== */
(function () {
  'use strict';

  var Letu = (window.Letu = window.Letu || {});

  /* ------------------------------------------------------------------ 格式化 */
  function formatBytes(bytes) {
    var value = Number(bytes) || 0;
    if (value <= 0) {
      return '0 B';
    }
    var units = ['B', 'KB', 'MB', 'GB', 'TB'];
    var index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value /= 1024;
      index += 1;
    }
    if (index === 0) {
      return Math.round(value) + ' ' + units[index];
    }
    return value.toFixed(1) + ' ' + units[index];
  }

  /** 缩放百分比：>=100 取整，<100 保留 1 位（30.23% -> 30.2%） */
  /** 缩放百分比：整数显示（设计稿口径）；只有小于 10% 时保留一位小数，
   *  否则 5%–9% 这一段会被 Math.round 抹平成一个数。 */
  function formatZoom(zoom) {
    var percent = (Number(zoom) || 0) * 100;
    var rounded = Math.round(percent * 10) / 10;
    if (rounded < 10) {
      return rounded.toFixed(1) + '%';
    }
    return Math.round(rounded) + '%';
  }

  function pad2(number) {
    var value = String(Math.max(0, Number(number) || 0));
    return value.length < 2 ? '0' + value : value;
  }

  /* --------------------------------------------------------------------- Toast */
  var toastTimer = null;

  function toast(message, kind) {
    var node = document.getElementById('toast');
    if (!node) {
      return;
    }
    node.textContent = String(message || '');
    node.classList.add('show');
    node.style.color = kind === 'error' ? 'var(--danger-ink)' : '';
    if (toastTimer) {
      clearTimeout(toastTimer);
    }
    toastTimer = setTimeout(function () {
      node.classList.remove('show');
      toastTimer = null;
    }, 2200);
  }

  /* -------------------------------------------------------------------- 开关 */
  function createSwitch(options) {
    var opts = options || {};
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'switch';
    button.setAttribute('role', 'switch');
    button.setAttribute('aria-checked', opts.value ? 'true' : 'false');
    var knob = document.createElement('span');
    knob.className = 'knob';
    button.appendChild(knob);
    if (opts.disabled) {
      button.disabled = true;
    }
    button.addEventListener('click', function () {
      var next = button.getAttribute('aria-checked') !== 'true';
      button.setAttribute('aria-checked', next ? 'true' : 'false');
      if (typeof opts.onChange === 'function') {
        opts.onChange(next);
      }
    });
    return button;
  }

  function setSwitch(element, value) {
    if (element) {
      element.setAttribute('aria-checked', value ? 'true' : 'false');
    }
  }

  /* -------------------------------------------------------------------- 分段 */
  function createSegment(options) {
    var opts = options || {};
    var wrap = document.createElement('div');
    wrap.className = 'seg';
    (opts.items || []).forEach(function (item) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'seg-item' + (item.value === opts.value ? ' on' : '');
      button.textContent = item.label;
      button.dataset.value = item.value;
      if (item.disabled) {
        button.disabled = true;
        button.classList.add('disabled');
      }
      button.addEventListener('click', function () {
        if (item.disabled) {
          return;
        }
        var nodes = wrap.querySelectorAll('.seg-item');
        for (var i = 0; i < nodes.length; i += 1) {
          nodes[i].classList.remove('on');
        }
        button.classList.add('on');
        if (typeof opts.onChange === 'function') {
          opts.onChange(item.value);
        }
      });
      wrap.appendChild(button);
    });
    return wrap;
  }

  /* -------------------------------------------------------------------- 下拉 */
  function createSelect(options) {
    var opts = options || {};
    var select = document.createElement('select');
    select.className = 'sel';
    (opts.items || []).forEach(function (item) {
      var option = document.createElement('option');
      option.value = item.value;
      option.textContent = item.label;
      if (item.disabled) {
        option.disabled = true;
      }
      select.appendChild(option);
    });
    if (opts.value !== undefined) {
      select.value = opts.value;
    }
    if (typeof opts.onChange === 'function') {
      select.addEventListener('change', function () {
        opts.onChange(select.value);
      });
    }
    return select;
  }

  /* -------------------------------------------------------------------- chips */
  function createChips(options) {
    var opts = options || {};
    var wrap = document.createElement('div');
    wrap.className = 'chips';
    (opts.items || []).forEach(function (item) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'chip' + (item.value === opts.value ? ' on' : '');
      button.dataset.value = item.value;
      if (item.icon) {
        button.insertAdjacentHTML('beforeend', Letu.icon(item.icon, 13));
      }
      var label = document.createElement('span');
      label.textContent = item.label;
      button.appendChild(label);
      button.addEventListener('click', function () {
        var nodes = wrap.querySelectorAll('.chip');
        for (var i = 0; i < nodes.length; i += 1) {
          nodes[i].classList.remove('on');
        }
        button.classList.add('on');
        if (typeof opts.onChange === 'function') {
          opts.onChange(item.value);
        }
      });
      wrap.appendChild(button);
    });
    return wrap;
  }

  /* --------------------------------------------------------------------- 菜单 */
  /**
   * 在画布内定位菜单，越界翻转（右缘左弹、底缘上弹）。
   * @param {HTMLElement} menu
   * @param {HTMLElement} container
   * @param {number} x 相对 container 的 client 坐标
   * @param {number} y
   */
  function placeMenu(menu, container, x, y) {
    if (!menu || !container) {
      return;
    }
    var bounds = container.getBoundingClientRect();
    menu.classList.add('open');
    var width = menu.offsetWidth || 238;
    var height = menu.offsetHeight || 300;
    var left = x;
    var top = y;
    if (left + width > bounds.width - 8) {
      left = Math.max(8, bounds.width - width - 8);
    }
    if (top + height > bounds.height - 8) {
      top = Math.max(8, bounds.height - height - 8);
    }
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
    menu.style.right = 'auto';

    var hasSub = menu.querySelector('.submenu');
    if (hasSub) {
      var flip = left + width + 180 > bounds.width;
      hasSub.classList.toggle('flip-left', flip);
    }
  }

  function closeMenu(menu) {
    if (menu) {
      menu.classList.remove('open');
    }
  }

  Letu.formatBytes = formatBytes;
  Letu.formatZoom = formatZoom;
  Letu.pad2 = pad2;
  Letu.toast = toast;
  Letu.createSwitch = createSwitch;
  Letu.setSwitch = setSwitch;
  Letu.createSegment = createSegment;
  Letu.createSelect = createSelect;
  Letu.createChips = createChips;
  Letu.placeMenu = placeMenu;
  Letu.closeMenu = closeMenu;
})();

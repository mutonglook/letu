/* ============================================================================
   乐图 3.0 · 看图页逻辑
   分层：Python 是唯一数据源（列表/索引/旋转），JS 只管视图状态
        （缩放、平移、闲置、浮层、图库筛选）。
   缩放链路严格按 arch §5.2：滚轮 / 滑杆 / +/- / 1,0 / Space / 按钮 全部走
        applyZoom() 一个入口，保证三种入口互相同步。
   ========================================================================== */
(function () {
  'use strict';

  var Letu = window.Letu;
  var Py = window.Py;

  /** 与 app/config.py 的 MAX_DECODE_EDGE 保持一致（解码上限）。 */
  var MAX_DECODE_EDGE = 4096;
  /** 滚轮/键盘允许的自由缩放范围（arch §5.4：5%–800%）。 */
  var ZOOM_MIN = 0.05;
  var ZOOM_MAX = 8.0;
  /** 滑杆与百分比映射区间（arch §5.2：25%–800%，对数刻度）。 */
  var ZOOM_SLIDER_MIN = 0.25;
  /**
   * 缩放滑杆的滑块直径（px），必须与 viewer.css 里
   * `.zoom-slot input::-webkit-slider-thumb { width: 10px }` 一致。
   * 填充色带端点按 `T/2 + p×(W−T)` 计算（见 syncZoomUi），改 thumb 要同步改这里。
   */
  var ZOOM_THUMB = 10;

  /* 缩放性能：滚轮按帧合并；滑杆宽度只在展开/resize 时量；预热按图去重 */
  var wheelRaf = 0;
  var wheelTarget = 0;
  var wheelAnchor = null;
  var zoomSliderWidth = 0;
  var lastZoomPercent = -1;
  var lastPreloadKey = '';
  /** 只写不读的轻量探针：自测脚本用它统计每次 applyZoom 的实际耗时。 */
  var ZOOM_PROFILE = [];

  /* ------------------------------------------------------------------ 元素 */
  var el = {};

  function cacheElements() {
    el.win = document.getElementById('win');
    el.titlebar = document.getElementById('titlebar');
    el.tbDrag = document.getElementById('tbDrag');
    el.btnMenu = document.getElementById('btnMenu');
    el.btnMin = document.getElementById('btnMin');
    el.btnMax = document.getElementById('btnMax');
    el.btnClose = document.getElementById('btnClose');
    el.canvas = document.getElementById('canvas');
    el.panes = {
      empty: document.getElementById('pane-empty'),
      viewer: document.getElementById('pane-viewer'),
      gallery: document.getElementById('pane-gallery')
    };
    el.openBtn = document.getElementById('openBtn');
    el.formats = document.getElementById('formats');
    el.dropHint = document.getElementById('dropHint');

    el.infoTop = document.getElementById('infoTop');
    el.fileName = document.getElementById('fileName');
    el.fileIdx = document.getElementById('fileIdx');
    el.fileDims = document.getElementById('fileDims');
    el.navPrev = document.getElementById('navPrev');
    el.navNext = document.getElementById('navNext');

    el.viewer = document.getElementById('viewer');
    el.photoWrap = document.getElementById('photoWrap');
    el.photo = document.getElementById('photo');
    el.photoError = document.getElementById('photoError');
    el.photoErrorText = document.getElementById('photoErrorText');

    el.dock = document.getElementById('dock');
    el.dkPrev = document.getElementById('dkPrev');
    el.dkNext = document.getElementById('dkNext');
    el.dkZoomOut = document.getElementById('dkZoomOut');
    el.dkZoomIn = document.getElementById('dkZoomIn');
    el.dkZoomVal = document.getElementById('dkZoomVal');
    el.zoomLabel = document.getElementById('zoomLabel');
    el.zoomSlider = document.getElementById('zoomSlider');
    el.dkFit = document.getElementById('dkFit');
    el.dkActual = document.getElementById('dkActual');
    el.dkRotate = document.getElementById('dkRotate');
    el.dkFlip = document.getElementById('dkFlip');
    el.dkCapture = document.getElementById('dkCapture');
    el.dkFull = document.getElementById('dkFull');
    el.dkGallery = document.getElementById('dkGallery');
    el.dkInfo = document.getElementById('dkInfo');

    el.gallery = document.getElementById('gallery');
    el.grid = document.getElementById('grid');
    el.galSub = document.getElementById('galSub');
    el.galTools = document.getElementById('galTools');

    el.menu = document.getElementById('ctxMenu');
    el.themeMenu = document.getElementById('themeMenu');

    el.infoPanel = document.getElementById('infoPanel');
    el.ipBody = document.getElementById('ipBody');
    el.ipClose = document.getElementById('ipClose');
    el.ipReveal = document.getElementById('ipReveal');

    el.toast = document.getElementById('toast');
  }

  /* ------------------------------------------------------------------- 状态 */
  var State = {
    pane: 'empty',
    items: [],
    index: 0,
    total: 0,
    folder: null,
    image: null,
    rotation: 0,
    flipped: false,
    /* 视图 */
    mode: 'fit',
    zoom: 1,
    panX: 0,
    panY: 0,
    displayW: 0,
    displayH: 0,
    naturalW: 0,
    naturalH: 0,
    token: '',
    requestedEdge: 0,
    /* 环境 */
    dpr: 1,
    resolvedTheme: 'dark',
    env: null,
    settings: {
      autoHideToolbar: true,
      wheelSwitchImage: true,
      imageBorder: false,
      imageRounded: true,
      showExifOverlay: true,
      doubleClickTitlebarMaximize: true,
      doubleClickCanvas: 'toggleFitActual',
      dropBehavior: 'append',
      clickBlankArea: 'none',
      canvasBackground: 'black',
      overlayOpacity: 78,
      preloadNeighbors: 3,
      keyOpen: 'Ctrl+O',
      keyPrevNext: 'Left|Right',
      keyFitWindow: '0',
      keyScreenshot: 'Ctrl+Shift+S',
      /* T04 截图三项：默认值必须与 config.DEFAULT_SETTINGS 一致，
         否则 applySettings 的白名单拷贝不到后端下发的 false。 */
      screenshotTool: true,
      afterShot: 'copy',
      screenshotDir: ''
    },
    /* 浮层 */
    menuOpen: false,
    infoOpen: false,
    galleryFilter: 'all',
    gallerySort: 'name',
    galleryMinCell: 168
  };

  /** 解码失败后的延时跳图句柄；用户导航或串图时立即取消。 */
  var decodeFailTimer = null;
  var decodeFailPath = null;

  function cancelDecodeFailJump() {
    if (decodeFailTimer) {
      clearTimeout(decodeFailTimer);
      decodeFailTimer = null;
    }
    decodeFailPath = null;
  }

  var idle = null;
  var viewStateTimer = null;
  var sharpTimer = null;
  var infoRequestId = 0;
  /** 会话恢复时暂存首帧的 viewState（zoom/pan/zoomMode），首帧 onload 后消费。 */
  var pendingViewState = null;
  var thumbsRequested = {};
  var cellMap = {};
  /** 图库分批：当前筛选/排序后的绝对索引序列，以及已建 cell 的数量。 */
  var galleryIndices = [];
  var galleryRendered = 0;
  var GALLERY_BATCH = 40;
  var menuLayer = false;
  var infoLayer = false;
  var dragCounter = 0;

  // 与原型 01-viewer-A.html 的 gal-tools 完全一致：全部 / RAW / HEIC
  var FILTERS = [
    { value: 'all', label: '全部' },
    { value: 'raw', label: 'RAW' },
    { value: 'heic', label: 'HEIC' }
  ];
  var SORTS = [
    { value: 'name', label: '名称' },
    { value: 'mtime', label: '时间' },
    { value: 'size', label: '大小' }
  ];
  var CELL_SIZES = [168, 132, 220];
  var FORMAT_BADGES = ['JPG', 'PNG', 'WEBP', 'HEIC', 'AVIF', 'TIFF', 'RAW', 'SVG', 'PSD'];
  var RAW_EXTS = ['cr2', 'cr3', 'nef', 'arw', 'dng', 'raf', 'orf', 'rw2', 'srw', 'pef', 'raw'];

  /* ====================================================================== */
  /*  启动                                                                   */
  /* ====================================================================== */
  function boot() {
    cacheElements();
    renderFormats();
    Letu.hydrateIcons();
    measureZoomSlider();
    bindUi();

    idle = new Letu.IdleController({
      target: el.win,
      className: 'ui',
      idleMs: 2600,
      enabled: State.settings.autoHideToolbar !== false
    });

    bindSignals();

    Py.ready.then(function () {
      return Py.call('app', 'getEnvInfo');
    }).then(function (env) {
      applyEnv(env);
      return Py.call('viewer', 'init', { restoreSession: true });
    }).then(function (data) {
      applyInit(data);
    }).catch(function (err) {
      console.error('[viewer] boot failed', err);
      Letu.toast((err && err.message) || '初始化失败');
    });
  }

  /** 玻璃底随主题 + overlayOpacity 生成，浅色绝不残留深色底。 */
  function applyGlass(alpha) {
    var a = Math.max(0.2, Math.min(1, Number(alpha) / 100 || 0.78));
    var light = State.resolvedTheme === 'light';
    var root = document.documentElement;
    root.style.setProperty('--glass-alpha', a.toFixed(2));
    root.style.setProperty('--glass-toolbar-bg', light
      ? 'rgba(255, 255, 255, ' + a.toFixed(2) + ')'
      : 'rgba(28, 31, 34, ' + a.toFixed(2) + ')');
    root.style.setProperty('--glass-menu-bg', light
      ? 'rgba(255, 255, 255, ' + Math.min(1, a + 0.12).toFixed(2) + ')'
      : 'rgba(32, 35, 38, ' + Math.min(1, a + 0.16).toFixed(2) + ')');
  }

  /** 主题落到根元素；令牌表在 tokens.css，JS 只切属性。 */
  function applyTheme(resolved, setting) {
    State.resolvedTheme = resolved === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', State.resolvedTheme);
    applyGlass(Number(State.settings.overlayOpacity) || 78);
    if (el.themeMenu && setting) {
      var nodes = el.themeMenu.querySelectorAll('.mi');
      for (var i = 0; i < nodes.length; i += 1) {
        nodes[i].classList.toggle('on', nodes[i].dataset.theme === setting);
      }
    }
  }

  function applyEnv(env) {
    State.env = env || {};
    State.dpr = Number(env && env.dpr) || 1;
    applyTheme(env && env.resolved, env && env.theme);

    if (env && env.softwareRender) {
      document.body.classList.add('swrender');
    }

    applySettings((env && env.settings) || {});
    el.win.classList.add('ui');
  }

  /**
   * 把设置值落到界面（启动快照与 settingsChanged 广播共用一份逻辑）。
   * 设置页改一项 → 这里立刻跑一遍 → 不需要重载页面（arch T03 验收 4）。
   */
  function applySettings(values) {
    var incoming = values || {};
    Object.keys(State.settings).forEach(function (key) {
      if (Object.prototype.hasOwnProperty.call(incoming, key)) {
        State.settings[key] = incoming[key];
      }
    });

    var alpha = Number(State.settings.overlayOpacity) || 78;
    applyGlass(alpha);

    document.body.classList.toggle('no-border', !State.settings.imageBorder);
    document.body.classList.toggle('no-round', !State.settings.imageRounded);

    var canvasBg = State.settings.canvasBackground;
    document.body.classList.toggle('bg-charcoal', canvasBg === 'charcoal');
    /* 「取图片主色」需要图片色彩分析（T05），v1 先回落炭灰 */
    document.body.classList.toggle('bg-dominant', canvasBg === 'dominant');

    if (idle) {
      idle.setEnabled(State.settings.autoHideToolbar !== false);
    }
    if (!State.settings.showExifOverlay && State.infoOpen) {
      toggleInfo(false);
    }
    updateHotkeyHints();
  }

  /** 工具条 tooltip 里的快捷键提示跟随设置走。 */
  function updateHotkeyHints() {
    if (!el.dkFit) {
      return;
    }
    el.dkFit.title = '适应窗口 (' + (State.settings.keyFitWindow || '0') + ')';
    el.dkActual.title = '原始尺寸 1:1 (1)';
    el.dkCapture.title = '截图 (' + (State.settings.keyScreenshot || 'Ctrl+Shift+S') + ')';
    var shotKey = document.getElementById('miShotKey');
    if (shotKey) {
      shotKey.textContent = State.settings.keyScreenshot || 'Ctrl+Shift+S';
    }
  }

  function applyInit(data) {
    var payload = data || {};
    var pendingPaths = payload.pendingPaths || [];
    if (pendingPaths.length) {
      // 命令行 / 单实例带入的文件：由页面自己打开，避免信号早于订阅而丢失
      Py.call('viewer', 'openPaths', { paths: pendingPaths, mode: 'replace' }).catch(function (err) {
        Letu.toast((err && err.message) || '打开失败', 'error');
      });
      return;
    }
    var incoming = payload.items || [];
    if (State.items.length > incoming.length) {
      // 页面已经把命令行/拖放的列表渲染出来了，忽略这次过期的 init 响应
      return;
    }
    State.items = incoming;
    State.total = payload.total || State.items.length;
    State.index = payload.index || 0;
    State.folder = payload.folder || null;

    if (payload.image) {
      State.image = payload.image;
      State.rotation = payload.rotation || 0;
      State.flipped = !!payload.flipped;
      setPane('viewer');
      var view = payload.viewState || {};
      State.mode = view.zoomMode === 'fit' ? 'fit' : (view.zoomMode || 'fit');
      // 保存整份视图状态：首帧只能恢复 zoomMode，缩放/平移要等 onload 后才有布局可算。
      pendingViewState = view;
      renderImageMeta();
      loadImage();
    } else {
      State.image = null;
      setPane('empty');
    }
    syncZoomUi();
  }

  /* ====================================================================== */
  /*  信号                                                                   */
  /* ====================================================================== */
  function bindSignals() {
    Py.on('app', 'themeChanged', function (payload) {
      var info = payload || {};
      applyTheme(info.resolved, info.theme);
    });

    Py.on('app', 'windowStateChanged', function (payload) {
      setWindowFlags(payload && payload.state);
    });

    Py.on('app', 'dprChanged', function (payload) {
      State.dpr = Number(payload && payload.dpr) || 1;
      if (State.mode === 'actual') {
        resetZoom('actual', true);
      } else {
        resetZoom(State.mode === 'free' ? 'fit' : State.mode, true);
      }
    });

    Py.on('app', 'filesDropped', function (payload) {
      clearDragState();
      var paths = (payload && payload.paths) || [];
      if (!paths.length) {
        return;
      }
      var behavior = State.settings.dropBehavior;
      var mode = behavior === 'replace' ? 'replace' : 'append';
      if (behavior === 'newWindow') {
        // 当前 Python 侧没有「新窗口打开」能力：按契约回退到追加，功能不丢。
        Letu.toast('已追加到当前列表（暂不支持新窗口）');
        mode = 'append';
      }
      if (State.items.length === 0) {
        mode = 'replace';
      }
      Py.call('viewer', 'openPaths', { paths: paths, mode: mode }).catch(function (err) {
        Letu.toast((err && err.message) || '打开失败');
      });
    });

    Py.on('app', 'dragState', function (payload) {
      var active = !!(payload && payload.active);
      document.body.classList.toggle('dragging', active);
    });

    Py.on('app', 'toast', function (payload) {
      if (payload && payload.message) {
        Letu.toast(payload.message, payload.kind);
      }
    });

    /* 设置页写入后立即生效（后端经 py.app.settingsChanged 下发） */
    Py.on('app', 'settingsChanged', function (payload) {
      applySettings((payload && payload.values) || {});
    });

    Py.on('viewer', 'itemsChanged', function (payload) {
      var data = payload || {};
      State.items = data.items || [];
      State.total = State.items.length;
      State.index = data.index || 0;
      State.folder = data.folder || State.folder;
      updateGallerySub();
      if (State.pane === 'gallery') {
        renderGallery();
      }
    });

    Py.on('viewer', 'imageChanged', function (payload) {
      var data = payload || {};
      pendingViewState = null;   // 用户导航后，过期的会话恢复状态不再生效
      cancelDecodeFailJump();    // 已经换图，失败延时跳转必须作废
      State.index = data.index || 0;
      State.total = data.total || State.total;
      State.image = data.image || null;
      State.rotation = data.rotation || 0;
      State.flipped = !!data.flipped;

      if (!State.image) {
        setPane('empty');
        return;
      }
      setPane('viewer');
      renderImageMeta();
      applyTransform(false);
      resetZoom('fit', false);
      loadImage();
      idle.bump();
    });

    Py.on('viewer', 'imageDataReady', function (payload) {
      onImageDataReady(payload);
    });

    Py.on('viewer', 'imageDataFailed', function (payload) {
      var data = payload || {};
      if (State.image && data.path && data.path !== State.image.path) {
        return;
      }
      cancelDecodeFailJump();
      el.photoWrap.classList.remove('loading');
      showImageError(data.message || '无法解码此文件');
      Letu.toast('这张图打不开，已跳到下一张', 'error');
      // 解码失败自动跳到下一张（拍板决策），但要能被用户导航取消。
      var failedIndex = State.index;
      var failedPath = State.image && State.image.path;
      var nextIndex = failedIndex + 1;
      if (nextIndex < State.total) {
        decodeFailPath = failedPath;
        decodeFailTimer = setTimeout(function () {
          decodeFailTimer = null;
          var path = decodeFailPath;
          decodeFailPath = null;
          // 复核：期间没换图、索引仍是原失败图，才执行跳转。
          if (!path || !State.image || State.image.path !== path ||
              State.index !== failedIndex) {
            return;
          }
          Py.call('viewer', 'goTo', { index: nextIndex }).catch(function () {});
        }, 600);
      }
    });

    Py.on('viewer', 'rotationChanged', function (payload) {
      var data = payload || {};
      State.rotation = data.rotation || 0;
      State.flipped = !!data.flipped;
      applyTransform(true);
      resetZoom(State.mode === 'free' ? 'free' : State.mode, true);
      idle.bump();
    });

    Py.on('viewer', 'infoReady', function (payload) {
      if (!State.infoOpen) {
        return;
      }
      renderInfoRows((payload && payload.info) || null);
    });

    Py.on('viewer', 'thumbsChunk', function (payload) {
      onThumbsChunk(payload);
    });

    Py.on('viewer', 'folderChanged', function (payload) {
      State.folder = (payload && payload.folder) || State.folder;
      updateGallerySub();
    });

    Py.on('viewer', 'busyChanged', function (payload) {
      if (payload && payload.busy) {
        idle.beginBusy();
        el.photoWrap.classList.add('loading');
      } else {
        idle.endBusy();
        el.photoWrap.classList.remove('loading');
      }
    });
  }

  function setWindowFlags(state) {
    var name = String(state || 'normal');
    var maximized = name === 'maximized' || name === 'fullscreen';
    document.body.classList.toggle('is-maximized', name === 'maximized');
    document.body.classList.toggle('is-fullscreen', name === 'fullscreen');
    if (el.btnMax) {
      // 最大化时换成「还原」图标（Windows 标题栏惯例）
      el.btnMax.setAttribute('data-icon', maximized ? 'restore' : 'maximize');
      el.btnMax.innerHTML = Letu.icon(maximized ? 'restore' : 'maximize', 15);
      el.btnMax.title = maximized ? '还原' : '最大化';
      el.btnMax.setAttribute('aria-label', el.btnMax.title);
    }
  }

  /* ====================================================================== */
  /*  渲染                                                                   */
  /* ====================================================================== */
  function renderFormats() {
    if (!el.formats) {
      return;
    }
    var html = '';
    FORMAT_BADGES.forEach(function (name) {
      html += '<span class="fmt">' + name + '</span>';
    });
    el.formats.innerHTML = html;
  }

  function setPane(name) {
    if (State.pane === name) {
      return;
    }
    State.pane = name;
    Object.keys(el.panes).forEach(function (key) {
      el.panes[key].classList.toggle('on', key === name);
    });
    if (name !== 'gallery') {
      resetThumbRequests();
    }
  }

  function renderImageMeta() {
    var image = State.image || {};
    el.fileName.textContent = image.name || '—';
    el.fileIdx.textContent = Letu.pad2(State.index + 1) + ' / ' + Letu.pad2(State.total || 0);

    var parts = [];
    if (image.width && image.height) {
      parts.push(image.width + ' × ' + image.height);
    } else if (State.naturalW) {
      parts.push(State.naturalW + ' × ' + State.naturalH);
    }
    if (image.sizeBytes) {
      parts.push(Letu.formatBytes(image.sizeBytes));
    }
    if (image.colorSpace) {
      parts.push(image.colorSpace);
    } else if (image.format) {
      parts.push(image.format);
    }
    el.fileDims.textContent = parts.join(' · ');

    el.navPrev.disabled = State.index <= 0;
    el.navNext.disabled = State.index >= State.total - 1;
    el.dkPrev.disabled = State.index <= 0;
    el.dkNext.disabled = State.index >= State.total - 1;
  }

  function showImageError(message) {
    State.displayW = 0;
    State.displayH = 0;
    el.photo.classList.remove('ready');
    el.photo.removeAttribute('src');
    el.photoWrap.classList.add('failed');
    el.photoErrorText.textContent = message || '无法解码此文件';
  }

  /* ====================================================================== */
  /*  加载图片                                                               */
  /* ====================================================================== */
  function loadImage() {
    if (!State.image) {
      return;
    }
    el.photoWrap.classList.remove('failed');
    el.photoWrap.classList.add('loading');
    el.photo.classList.remove('ready');
    State.requestedEdge = 0;
    requestImage(previewMaxEdge(), 'preview');
  }

  /** 预览需要的最大边：视口 × dpr × 1.2（arch §5.1）。窗口尚未布局时退化到窗口尺寸。 */
  function previewMaxEdge() {
    var width = el.photoWrap.clientWidth || (window.innerWidth - 68);
    var height = el.photoWrap.clientHeight || (window.innerHeight - 176);
    return Math.ceil(Math.max(width, height) * (State.dpr || 1) * 1.2);
  }

  function requestImage(maxEdge, kind) {
    if (!State.image) {
      return;
    }
    var edge = Math.round(maxEdge);
    if (edge <= (State.requestedEdge || 0)) {
      return;
    }
    State.requestedEdge = edge;
    Py.call('viewer', 'getImageData', {
      path: State.image.path,
      maxEdge: edge,
      kind: kind || 'preview'
    }).catch(function (err) {
      el.photoWrap.classList.remove('loading');
      showImageError((err && err.message) || '无法解码此文件');
    });
  }

  /** 放大后如果预览像素不够，静默换全图（只在明显不足时触发一次升级）。
   *
   * 需要的解码边长 = 原图边长 × zoom × dpr：
   * 视口只露出 stage 宽的一段，占整图的 stage/(zoom×natural) 比例，
   * 这段要在屏幕上铺满 stage×dpr 个物理像素，故位图边长需 ≥ natural×zoom×dpr。
   */
  function ensureSharp() {
    if (!State.displayW) {
      return;
    }
    var natural = Math.max(State.naturalW || 0, State.naturalH || 0);
    if (!natural) {
      return;
    }
    var need = Math.ceil(
      natural * Math.max(ZOOM_MIN, State.zoom) * (State.dpr || 1) * 1.15
    );
    need = Math.min(MAX_DECODE_EDGE, Math.min(natural, need));
    var current = Math.max(State.displayW, State.displayH);
    if (need > current * 1.35 && need > (State.requestedEdge || 0) * 1.1) {
      requestImage(need, 'full');
    }
  }

  function onImageDataReady(payload) {
    var data = payload || {};
    if (!State.image || (data.path && data.path !== State.image.path)) {
      return; // 串图保护（token 校验）
    }
    State.token = data.token || '';
    State.naturalW = Number(data.naturalWidth) || 0;
    State.naturalH = Number(data.naturalHeight) || 0;
    State.displayW = Number(data.displayWidth) || 0;
    State.displayH = Number(data.displayHeight) || 0;

    if (State.image && (!State.image.width || !State.image.height)) {
      State.image.width = State.naturalW;
      State.image.height = State.naturalH;
      renderImageMeta();
    }

    var pending = pendingViewState;
    var keepMode = State.mode;
    var keepZoom = State.zoom;
    var keepPanX = State.panX;
    var keepPanY = State.panY;
    if (pending) {
      // 会话恢复：zoomMode 之外还要还原缩放/平移；free 不能被降级成 fit。
      keepMode = pending.zoomMode === 'actual' || pending.zoomMode === 'free'
        ? pending.zoomMode : 'fit';
      if (typeof pending.zoom === 'number' && pending.zoom > 0) {
        keepZoom = pending.zoom;
      }
      if (typeof pending.panX === 'number') { keepPanX = pending.panX; }
      if (typeof pending.panY === 'number') { keepPanY = pending.panY; }
    }

    // 布局尺寸一律用原图尺寸：zoom 因此等价于「相对原图的百分比」，
    // 100% 才真的是 1 图像像素 : 1 CSS 像素（arch §5.2 / §7.5）。
    var layoutW = State.naturalW || State.displayW;
    var layoutH = State.naturalH || State.displayH;
    var img = el.photo;
    img.style.width = layoutW + 'px';
    img.style.height = layoutH + 'px';

    img.onload = function () {
      el.photoWrap.classList.remove('loading');
      img.classList.add('ready');
      if (pending) {
        // 首帧：整份视图状态（模式 + 缩放 + 平移）一次落位。
        pendingViewState = null;
        State.mode = keepMode;
        State.zoom = clampZoom(keepZoom);
        State.panX = keepPanX;
        State.panY = keepPanY;
        clampPan();
        applyTransform(false);
        syncZoomUi();
      } else if (keepMode === 'free' && keepZoom > 0) {
        // 分辨率升级时保持当前视图，不跳动
        State.zoom = clampZoom(keepZoom);
        State.panX = keepPanX;
        State.panY = keepPanY;
        clampPan();
        applyTransform(false);
        syncZoomUi();
      } else {
        resetZoom(keepMode === 'actual' ? 'actual' : 'fit', false);
      }
      afterImageReady();
    };
    img.onerror = function () {
      el.photoWrap.classList.remove('loading');
      showImageError('浏览器无法显示该图片');
    };
    img.src = data.url;
  }

  function afterImageReady() {
    idle.bump();
    scheduleViewState();
    preloadNeighbors();
    ensureSharp();
  }

  function preloadNeighbors() {
    if (!State.items.length || !State.image) {
      return;
    }
    // 清晰图升级会再次走 afterImageReady；同一张图不能重复发 4 个预热任务，
    // 否则和当前全图解码抢线程。切到别的图时 key 变化，预热能力保留。
    var key = String(State.image.path || '') + '#' + State.index;
    if (key === lastPreloadKey) {
      return;
    }
    lastPreloadKey = key;
    var count = Number(State.settings.preloadNeighbors) || 3;
    var paths = [];
    for (var delta = 1; delta <= count; delta += 1) {
      if (State.index + delta < State.items.length) {
        paths.push(State.items[State.index + delta].path);
      }
      if (State.index - delta >= 0) {
        paths.push(State.items[State.index - delta].path);
      }
    }
    if (paths.length) {
      Py.call('viewer', 'preloadNeighbors', { paths: paths }).catch(function () {});
    }
  }

  /* ====================================================================== */
  /*  缩放 / 平移                                                            */
  /* ====================================================================== */
  function stageSize() {
    return {
      w: el.photoWrap.clientWidth || 1,
      h: el.photoWrap.clientHeight || 1
    };
  }

  function effectiveSize() {
    var w = State.naturalW || State.displayW || 0;
    var h = State.naturalH || State.displayH || 0;
    if (State.rotation % 180 === 0) {
      return { w: w, h: h };
    }
    return { w: h, h: w };
  }

  function fitZoom() {
    var stage = stageSize();
    var size = effectiveSize();
    if (!size.w || !size.h) {
      return 1;
    }
    return Math.min(stage.w / size.w, stage.h / size.h);
  }

  function actualZoom() {
    return 1 / (State.dpr || 1);
  }

  function clampZoom(zoom) {
    return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom));
  }

  function clampPan() {
    var stage = stageSize();
    var size = effectiveSize();
    var maxX = Math.max(0, (size.w * State.zoom - stage.w) / 2);
    var maxY = Math.max(0, (size.h * State.zoom - stage.h) / 2);
    State.panX = Math.min(maxX, Math.max(-maxX, State.panX));
    State.panY = Math.min(maxY, Math.max(-maxY, State.panY));
  }

  /**
   * CSS transform: translate(pan) rotate(θ) scaleX(±1) scale(z)。
   * 锚点换算必须先逆旋转、逆翻转再除缩放，否则 R/F 后光标锚点会漂移。
   * 入参/出参均以「舞台中心 / 图片中心」为原点，单位 px。
   */
  function screenToImage(dx, dy) {
    var rad = (State.rotation || 0) * Math.PI / 180;
    var cos = Math.cos(rad);
    var sin = Math.sin(rad);
    var vx = dx - State.panX;
    var vy = dy - State.panY;
    var rx = vx * cos + vy * sin;         // 逆旋转
    var ry = -vx * sin + vy * cos;
    if (State.flipped) { rx = -rx; }      // 逆 scaleX（±1 自逆）
    return { x: rx, y: ry };              // 再除 zoom 才是图片坐标
  }

  function imageToScreen(ux, uy, zoom) {
    var rad = (State.rotation || 0) * Math.PI / 180;
    var cos = Math.cos(rad);
    var sin = Math.sin(rad);
    var fx = ux * zoom * (State.flipped ? -1 : 1);  // 正 scaleX + scale
    var fy = uy * zoom;
    return {
      x: fx * cos - fy * sin,             // 正旋转
      y: fx * sin + fy * cos
    };
  }

  /** 上一个 transform 动画的 busy 结清句柄（避免重复 beginBusy 泄漏）。 */
  var transformBusyDone = null;

  function applyTransform(animate) {
    var img = el.photo;
    if (!img) {
      return;
    }
    var transform = 'translate(-50%, -50%) translate(' + State.panX.toFixed(2) + 'px, ' +
      State.panY.toFixed(2) + 'px) rotate(' + State.rotation + 'deg) scaleX(' +
      (State.flipped ? -1 : 1) + ') scale(' + State.zoom.toFixed(4) + ')';

    if (transformBusyDone) {
      // 上一次动画还没结束：先结清 busy，再决定是否开新一轮。
      img.removeEventListener('transitionend', transformBusyDone);
      transformBusyDone = null;
      img.classList.remove('animating');
      idle.endBusy();
    }
    var changed = img.style.transform !== transform;
    var reduced = !!(window.Letu && Letu.prefersReducedMotion);
    if (animate && changed && !reduced) {
      idle.beginBusy();
      img.classList.add('animating');
      var done = function (event) {
        if (event && event.target !== img) {
          img.addEventListener('transitionend', done, { once: true });
          return;
        }
        if (event && event.propertyName && event.propertyName !== 'transform') {
          // once:true 已被这次非 transform 事件消费，重新挂上等真正的 transform。
          img.addEventListener('transitionend', done, { once: true });
          return;
        }
        img.removeEventListener('transitionend', done);
        img.classList.remove('animating');
        if (transformBusyDone === done) {
          transformBusyDone = null;
          idle.endBusy();
        }
      };
      transformBusyDone = done;
      img.addEventListener('transitionend', done, { once: true });
    } else {
      img.classList.remove('animating');
    }
    img.style.transform = transform;
  }

  /**
   * 唯一缩放入口。anchor 为 photo-wrap 内的 client 坐标。
   */
  function applyZoom(target, anchor, options) {
    var profileStart = performance.now();
    var opts = options || {};
    var stage = stageSize();
    var next = clampZoom(Number(target) || 1);
    var ax = anchor && typeof anchor.x === 'number' ? anchor.x : stage.w / 2;
    var ay = anchor && typeof anchor.y === 'number' ? anchor.y : stage.h / 2;
    var dx = ax - stage.w / 2;
    var dy = ay - stage.h / 2;
    var prev = State.zoom || 1;

    // 先逆旋转 / 逆翻转，再除旧 zoom，得到光标下的图片坐标。
    var base = screenToImage(dx, dy);
    var imgX = base.x / prev;
    var imgY = base.y / prev;

    State.zoom = next;
    // 新 pan 用同一组旋转 / 翻转正变换回去，锚点才不漂移。
    var placed = imageToScreen(imgX, imgY, next);
    State.panX = dx - placed.x;
    State.panY = dy - placed.y;
    if (opts.mode) {
      State.mode = opts.mode;
    } else if (!opts.keepMode) {
      State.mode = 'free';
    }
    clampPan();
    applyTransform(opts.animate !== false);
    syncZoomUi();
    scheduleViewState();
    scheduleSharp();
    idle.bump();
    ZOOM_PROFILE.push(performance.now() - profileStart);
    if (ZOOM_PROFILE.length > 240) {
      ZOOM_PROFILE.shift();
    }
  }

  function resetZoom(mode, animate) {
    State.mode = mode === 'actual' ? 'actual' : (mode === 'fit' ? 'fit' : 'free');
    if (State.mode === 'fit') {
      State.zoom = clampZoom(fitZoom());
      State.panX = 0;
      State.panY = 0;
    } else if (State.mode === 'actual') {
      State.zoom = clampZoom(actualZoom());
      State.panX = 0;
      State.panY = 0;
    }
    clampPan();
    applyTransform(!!animate);
    syncZoomUi();
    scheduleViewState();
    scheduleSharp();
    idle.bump();
  }

  function zoomToSlider(zoom) {
    var lo = Math.log(ZOOM_SLIDER_MIN);
    var hi = Math.log(ZOOM_MAX);
    var value = Math.log(clampZoom(zoom));
    return Math.min(100, Math.max(0, ((value - lo) / (hi - lo)) * 100));
  }

  function sliderToZoom(position) {
    var lo = Math.log(ZOOM_SLIDER_MIN);
    var hi = Math.log(ZOOM_MAX);
    var ratio = Math.min(100, Math.max(0, Number(position) || 0)) / 100;
    return Math.exp(lo + (hi - lo) * ratio);
  }

  /** 只在 dock hover / 窗口 resize 时量一次，滚轮路径绝不读布局。 */
  function measureZoomSlider() {
    if (!el.zoomSlider) {
      return;
    }
    var width = el.zoomSlider.offsetWidth;
    if (width > 0) {
      zoomSliderWidth = width;
    }
  }

  function syncZoomUi() {
    var percent = Math.round(State.zoom * 100);
    if (el.zoomLabel && percent !== lastZoomPercent) {
      el.zoomLabel.textContent = Letu.formatZoom(State.zoom);
      lastZoomPercent = percent;
    }
    // 滑杆收起（width:0）时连 value 都不必写：既看不见，又会触发样式重算。
    // 内联 width>0 是自检脚本强制展开的情形，不能靠 :hover 判断。
    var slot = el.zoomSlider ? el.zoomSlider.parentNode : null;
    var forcedOpen = !!(slot && slot.style && parseFloat(slot.style.width) > 0);
    var slotVisible = forcedOpen ||
      !!(el.dock && el.dock.matches && el.dock.matches(':hover'));
    if (el.zoomSlider && slotVisible) {
      var position = zoomToSlider(State.zoom);
      el.zoomSlider.value = position.toFixed(1);
      // 与 settings.js::paintRange 同一修法：滑块中心 = T/2 + p×(W−T)，
      // 直接用像素端点画渐变（不依赖 calc() 支持）。
      // viewer.css 里 .zoom-slot input::-webkit-slider-thumb 是 10px，
      // 改 thumb 尺寸必须同步改这里的 ZOOM_THUMB。
      var width = zoomSliderWidth || 70;
      var fill = width > ZOOM_THUMB
        ? (ZOOM_THUMB / 2 + (width - ZOOM_THUMB) * (position / 100))
        : width * (position / 100);
      fill = Math.max(0, Math.min(width, fill));
      el.zoomSlider.style.background =
        'linear-gradient(90deg, var(--accent) 0, var(--accent) ' + fill.toFixed(2) + 'px' +
        ', rgba(255,255,255,.16) ' + fill.toFixed(2) + 'px, rgba(255,255,255,.16) 100%)';
    }
    if (el.dkFit) {
      el.dkFit.classList.toggle('on', State.mode === 'fit');
    }
    if (el.dkActual) {
      el.dkActual.classList.toggle('on', State.mode === 'actual');
    }
    document.body.classList.toggle('is-actual', State.mode === 'actual');
    var pannable = State.zoom * Math.max(effectiveSize().w, effectiveSize().h) >
      Math.max(stageSize().w, stageSize().h) * 1.001;
    el.photoWrap.classList.toggle('pannable', pannable);
    el.photoWrap.style.cursor = pannable ? 'grab' : 'default';
  }

  function scheduleSharp() {
    if (sharpTimer) {
      clearTimeout(sharpTimer);
    }
    sharpTimer = setTimeout(function () {
      sharpTimer = null;
      ensureSharp();
    }, 320);
  }

  function scheduleViewState() {
    if (viewStateTimer) {
      clearTimeout(viewStateTimer);
    }
    viewStateTimer = setTimeout(function () {
      viewStateTimer = null;
      Py.call('viewer', 'setViewState', {
        zoomMode: State.mode,
        zoom: Number(State.zoom.toFixed(3)),
        panX: Number(State.panX.toFixed(1)),
        panY: Number(State.panY.toFixed(1))
      }).catch(function () {});
    }, 400);
  }

  /* ====================================================================== */
  /*  图库                                                                   */
  /* ====================================================================== */
  function filteredIndices() {
    var results = [];
    var filter = State.galleryFilter;
    State.items.forEach(function (item, index) {
      var ext = String(item.ext || '').toLowerCase();
      if (filter === 'all') {
        results.push(index);
      } else if (filter === 'raw') {
        if (RAW_EXTS.indexOf(ext) >= 0 || item.isRaw) {
          results.push(index);
        }
      } else if (ext === filter) {
        results.push(index);
      }
    });
    return results;
  }

  function sortedItems(indices) {
    var copy = indices.slice();
    var mode = State.gallerySort;
    copy.sort(function (a, b) {
      var itemA = State.items[a];
      var itemB = State.items[b];
      if (mode === 'mtime') {
        return (itemB.mtime || 0) - (itemA.mtime || 0);
      }
      if (mode === 'size') {
        return (itemB.sizeBytes || 0) - (itemA.sizeBytes || 0);
      }
      return String(itemA.name || '').localeCompare(String(itemB.name || ''), 'zh-CN', {
        numeric: true,
        sensitivity: 'base'
      });
    });
    return copy;
  }

  function buildGalleryTools() {
    el.galTools.innerHTML = '';

    var chips = Letu.createChips({
      items: FILTERS,
      value: State.galleryFilter,
      onChange: function (value) {
        State.galleryFilter = value;
        renderGallery();
        idle.bump();
      }
    });
    el.galTools.appendChild(chips);

    var sortChip = document.createElement('button');
    sortChip.type = 'button';
    sortChip.className = 'chip';
    sortChip.title = '排序';
    sortChip.innerHTML = Letu.icon('sort', 13) + '<span>' +
      (SORTS.filter(function (s) { return s.value === State.gallerySort; })[0] || SORTS[0]).label +
      '</span>';
    sortChip.addEventListener('click', function () {
      var current = State.gallerySort;
      var nextIndex = (SORTS.map(function (s) { return s.value; }).indexOf(current) + 1) % SORTS.length;
      State.gallerySort = SORTS[nextIndex].value;
      buildGalleryTools();
      renderGallery();
      idle.bump();
    });
    el.galTools.appendChild(sortChip);

    var sizeChip = document.createElement('button');
    sizeChip.type = 'button';
    sizeChip.className = 'chip';
    sizeChip.title = '网格大小';
    sizeChip.innerHTML = Letu.icon('grid-size', 13);
    sizeChip.addEventListener('click', function () {
      var current = CELL_SIZES.indexOf(State.galleryMinCell);
      State.galleryMinCell = CELL_SIZES[(current + 1) % CELL_SIZES.length];
      renderGallery();
      idle.bump();
    });
    el.galTools.appendChild(sizeChip);
  }

  function renderGallery() {
    if (!el.grid) {
      return;
    }
    if (!el.galTools.childElementCount) {
      buildGalleryTools();
    }
    updateGallerySub();

    el.grid.style.setProperty('--cell-min', State.galleryMinCell + 'px');
    el.grid.innerHTML = '';
    cellMap = {};
    resetThumbRequests();

    galleryIndices = sortedItems(filteredIndices());
    galleryRendered = 0;
    if (!galleryIndices.length) {
      var empty = document.createElement('div');
      empty.className = 'ip-empty';
      empty.textContent = '没有匹配的图片';
      el.grid.appendChild(empty);
      return;
    }
    appendGalleryBatch();
  }

  /** 当前筛选/排序后的完整路径序列；Python 按 offset 切片，indices 是这里的绝对位置。 */
  function galleryPaths() {
    return galleryIndices.map(function (index) {
      return (State.items[index] || {}).path;
    });
  }

  /** 追加一批 cell（默认 40 个）并为这批请求缩略图，返回是否真的追加。 */
  function appendGalleryBatch() {
    var from = galleryRendered;
    var to = Math.min(from + GALLERY_BATCH, galleryIndices.length);
    if (from >= to) {
      return false;
    }
    for (var i = from; i < to; i += 1) {
      var index = galleryIndices[i];
      var item = State.items[index] || {};
      var cell = document.createElement('div');
      cell.className = 'cell' + (index === State.index ? ' current' : '');
      cell.dataset.index = String(index);
      // 不加 title：Chromium 原生 tooltip 会和 .meta 条重复

      var img = document.createElement('img');
      img.alt = item.name || '';
      img.draggable = false;
      img.addEventListener('load', function () {
        img.classList.add('loaded');
      });
      cell.appendChild(img);

      var meta = document.createElement('div');
      meta.className = 'meta';
      var nameSpan = document.createElement('span');
      nameSpan.textContent = item.name || '';
      var sizeSpan = document.createElement('span');
      sizeSpan.textContent = Letu.formatBytes(item.sizeBytes || 0);
      meta.appendChild(nameSpan);
      meta.appendChild(sizeSpan);
      cell.appendChild(meta);

      el.grid.appendChild(cell);
      cellMap[item.path] = img;
    }
    galleryRendered = to;
    requestThumbs(galleryPaths(), from, to - from);
    return true;
  }

  function updateGallerySub() {
    if (!el.galSub) {
      return;
    }
    var folder = State.folder || {};
    var total = folder.total || State.items.length;
    var bytes = folder.totalBytes || 0;
    var sortLabel = (SORTS.filter(function (s) { return s.value === State.gallerySort; })[0] || SORTS[0]).label;
    el.galSub.textContent = (folder.name ? folder.name + ' · ' : '') +
      total + ' 个项目 · ' + Letu.formatBytes(bytes) + ' · 按' + sortLabel + '排序';
  }

  function resetThumbRequests() {
    thumbsRequested = {};
  }

  function requestThumbs(paths, offset, limit) {
    if (!paths || !paths.length) {
      return;
    }
    var key = String(offset);
    if (thumbsRequested[key]) {
      return;
    }
    thumbsRequested[key] = true;
    Py.call('viewer', 'getThumbnails', {
      paths: paths,
      size: 320,
      offset: offset,
      limit: limit || 40
    }).catch(function () {});
  }

  function onThumbsChunk(payload) {
    var data = payload || {};
    var thumbs = data.thumbs || [];
    var indices = Array.isArray(data.indices) ? data.indices : null;
    thumbs.forEach(function (thumb, i) {
      var img = null;
      // 优先按绝对索引回填（命中/未命中混排时不会错位），再退回 path。
      var position = indices && typeof indices[i] === 'number' ? indices[i] : -1;
      if (position >= 0 && galleryIndices[position] !== undefined) {
        var item = State.items[galleryIndices[position]] || {};
        img = cellMap[item.path];
      }
      if (!img && thumb.path) {
        img = cellMap[thumb.path];
      }
      if (!img) {
        return;
      }
      if (thumb.failed || !thumb.dataUrl) {
        img.parentElement.classList.add('failed');
        return;
      }
      img.src = thumb.dataUrl;
    });
  }

  function onGalleryScroll() {
    if (State.pane !== 'gallery') {
      return;
    }
    var node = el.gallery;
    if (node.scrollTop + node.clientHeight < node.scrollHeight - 360) {
      return;
    }
    // rendered 计数随「已建 cell / 已请求批次」推进，不再用 childElementCount。
    appendGalleryBatch();
  }

  function openGallery() {
    if (State.items.length === 0) {
      Letu.toast('还没有图片');
      return;
    }
    Py.call('viewer', 'enterGallery', {}).then(function (data) {
      if (data && data.folder) {
        State.folder = data.folder;
      }
      setPane('gallery');
      renderGallery();
      idle.bump();
    }).catch(function () {
      setPane('gallery');
      renderGallery();
    });
  }

  function backToViewer() {
    if (State.image) {
      setPane('viewer');
    } else {
      setPane('empty');
    }
    idle.bump();
  }

  /* ====================================================================== */
  /*  信息面板                                                               */
  /* ====================================================================== */
  function toggleInfo(force) {
    var next = typeof force === 'boolean' ? force : !State.infoOpen;
    State.infoOpen = next;
    el.infoPanel.classList.toggle('open', next);
    if (next) {
      if (!infoLayer) {
        infoLayer = true;
        idle.addLayer();
      }
      renderInfo();
    } else if (infoLayer) {
      infoLayer = false;
      idle.removeLayer();
    }
    idle.bump();
  }

  function renderInfo() {
    if (!State.image) {
      el.ipBody.innerHTML = '<div class="ip-empty">还没有打开图片</div>';
      return;
    }
    el.ipBody.innerHTML = '<div class="ip-empty">读取中…</div>';
    var requestId = ++infoRequestId;
    Py.call('viewer', 'getInfo', { path: State.image.path }).then(function (data) {
      if (requestId !== infoRequestId || !State.infoOpen) {
        return;
      }
      renderInfoRows((data && data.info) || null);
    }).catch(function () {
      if (requestId === infoRequestId) {
        el.ipBody.innerHTML = '<div class="ip-empty">读取失败</div>';
      }
    });
  }

  function addRow(label, value, mono) {
    if (value === null || value === undefined || value === '') {
      return '';
    }
    var text = escapeHtml(String(value));
    return '<div class="ip-row' + (mono ? ' mono' : '') + '"><span class="k">' + label +
      '</span><span class="v" title="' + text + '">' + text + '</span></div>';
  }

  function renderInfoRows(info) {
    if (!info) {
      el.ipBody.innerHTML = '<div class="ip-empty">读取失败</div>';
      return;
    }
    var exif = info.exif || {};
    var rows = '';
    rows += addRow('文件名', info.name);
    rows += addRow('尺寸', info.width && info.height ? info.width + ' × ' + info.height : null, true);
    rows += addRow('体积', Letu.formatBytes(info.sizeBytes), true);
    rows += addRow('格式', info.format);
    rows += addRow('色彩', info.colorSpace);
    rows += addRow('拍摄', exif.takenAt, true);
    rows += addRow('相机', exif.camera);
    rows += addRow('镜头', exif.lens);
    rows += addRow('ISO', exif.iso, true);
    rows += addRow('光圈', exif.aperture, true);
    rows += addRow('快门', exif.shutter, true);
    rows += addRow('焦距', exif.focal, true);
    rows += addRow('路径', info.path, true);
    el.ipBody.innerHTML = rows || '<div class="ip-empty">没有可用信息</div>';
  }

  function escapeHtml(text) {
    return text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  /* ====================================================================== */
  /*  菜单                                                                   */
  /* ====================================================================== */
  function openMenu(x, y) {
    Letu.placeMenu(el.menu, el.canvas, x, y);
    State.menuOpen = true;
    if (!menuLayer) {
      menuLayer = true;
      idle.addLayer();
    }
  }

  function closeMenu() {
    if (!State.menuOpen) {
      return;
    }
    Letu.closeMenu(el.menu);
    State.menuOpen = false;
    if (menuLayer) {
      menuLayer = false;
      idle.removeLayer();
    }
  }

  /* ====================================================================== */
  /*  截图                                                                   */
  /* ====================================================================== */
  function startScreenshot() {
    if (State.settings && State.settings.screenshotTool === false) {
      Letu.toast('截图功能已在设置中关闭');
      return;
    }
    Py.call('app', 'startScreenshot', { trigger: 'toolbar' }).catch(function (err) {
      Letu.toast((err && err.message) || '无法开始截图');
    });
  }

  function handleMenuAction(action) {
    closeMenu();
    switch (action) {
      case 'settings':
        Py.call('app', 'openSettings', { page: 'general' }).catch(function (err) {
          Letu.toast((err && err.message) || '无法打开设置');
        });
        break;
      case 'shot':
        startScreenshot();
        break;
      case 'update':
        Letu.toast('已是最新版本');
        break;
      case 'about':
        Letu.toast('乐图 3.1.1 · 本地看图工具');
        break;
      case 'quit':
        Py.call('app', 'windowControl', { action: 'close' }).catch(function () {});
        break;
      default:
        break;
    }
  }

  /* ====================================================================== */
  /*  拖放高亮                                                               */
  /* ====================================================================== */
  function clearDragState() {
    dragCounter = 0;
    document.body.classList.remove('dragging');
  }

  /* ====================================================================== */
  /*  事件绑定                                                               */
  /* ====================================================================== */
  function bindUi() {
    /* ---- 标题栏 ---- */
    el.titlebar.addEventListener('pointerdown', function (event) {
      if (event.button !== 0) {
        return;
      }
      var target = event.target;
      if (target && target.closest && target.closest('.ico-btn')) {
        return;
      }
      Py.call('app', 'startDrag', {}).catch(function () {});
    });

    el.titlebar.addEventListener('dblclick', function (event) {
      var target = event.target;
      if (target && target.closest && target.closest('.ico-btn')) {
        return;
      }
      if (!State.settings.doubleClickTitlebarMaximize) {
        return;
      }
      Py.call('app', 'windowControl', { action: 'toggleMaximize' }).catch(function () {});
    });

    el.btnMin.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'minimize' }).catch(function () {});
    });

    el.btnMax.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'toggleMaximize' }).catch(function () {});
    });

    el.btnClose.addEventListener('click', function () {
      Py.call('app', 'windowControl', { action: 'close' }).catch(function () {});
    });

    el.btnMenu.addEventListener('click', function (event) {
      event.stopPropagation();
      var bounds = el.canvas.getBoundingClientRect();
      openMenu(bounds.width - 246, 2);
    });

    /* ---- 空状态 ---- */
    el.openBtn.addEventListener('click', pickAndOpen);

    /* ---- 导航 ---- */
    el.navPrev.addEventListener('click', function () { navigate(-1); });
    el.navNext.addEventListener('click', function () { navigate(1); });
    el.dkPrev.addEventListener('click', function () { navigate(-1); });
    el.dkNext.addEventListener('click', function () { navigate(1); });

    /* ---- 缩放 ---- */
    el.dkZoomIn.addEventListener('click', function () {
      applyZoom(State.zoom * 1.1, null, { animate: true });
    });
    el.dkZoomOut.addEventListener('click', function () {
      applyZoom(State.zoom / 1.1, null, { animate: true });
    });
    el.dkZoomVal.addEventListener('click', function () {
      resetZoom(State.mode === 'fit' ? 'actual' : 'fit', true);
    });
    el.zoomSlider.addEventListener('input', function () {
      applyZoom(sliderToZoom(el.zoomSlider.value), null, { animate: false });
    });
    el.dkFit.addEventListener('click', function () { resetZoom('fit', true); });
    el.dkActual.addEventListener('click', function () { resetZoom('actual', true); });

    /* ---- 旋转 / 翻转 ---- */
    el.dkRotate.addEventListener('click', function () {
      Py.call('viewer', 'rotate', { dir: 'ccw' }).catch(function () {});
    });
    el.dkFlip.addEventListener('click', function () {
      Py.call('viewer', 'flip', {}).catch(function () {});
    });

    /* ---- 其它 ---- */
    el.dkCapture.addEventListener('click', function () {
      startScreenshot();
    });
    el.dkFull.addEventListener('click', function () {
      toggleFullscreen();
    });
    el.dkGallery.addEventListener('click', function () {
      if (State.pane === 'gallery') {
        backToViewer();
      } else {
        openGallery();
      }
    });
    el.dkInfo.addEventListener('click', function () { toggleInfo(); });
    el.ipClose.addEventListener('click', function () { toggleInfo(false); });
    el.ipReveal.addEventListener('click', function () {
      if (State.image) {
        Py.call('app', 'openPath', { path: State.image.path }).catch(function (err) {
          Letu.toast((err && err.message) || '无法打开');
        });
      }
    });

    /* ---- 滚轮：切图优先 / Ctrl 滚轮缩放（arch §5.2 + 设置项文案） ---- */
    el.viewer.addEventListener('wheel', function (event) {
      if (!State.image) {
        return;
      }
      event.preventDefault();
      var withCtrl = event.ctrlKey || event.metaKey;

      if (State.settings.wheelSwitchImage) {
        // 「滚轮切换图片」开着：裸滚轮切上/下一张，Ctrl+滚轮仍以光标为锚点缩放
        if (withCtrl) {
          zoomByWheel(event);
          return;
        }
        // 图片已放大且纵向可滚，先滚动，滚到端点再切图
        if (scrollVertically(event.deltaY)) {
          return;
        }
        navigate(event.deltaY > 0 ? 1 : -1);
        return;
      }

      // 「滚轮切换图片」关掉：只做缩放；Ctrl+滚轮不做事（不切图）
      if (withCtrl) {
        return;
      }
      zoomByWheel(event);
    }, { passive: false });

    /** 一帧内多次 wheel 只 apply 一次；锚点取最新的光标位置。 */
    function flushWheelZoom() {
      wheelRaf = 0;
      var target = wheelTarget;
      var anchor = wheelAnchor;
      wheelTarget = 0;
      wheelAnchor = null;
      if (target > 0) {
        applyZoom(target, anchor, { animate: false });
      }
    }

    /** 以光标为锚点缩放（滚轮的两种语义共用）。 */
    function zoomByWheel(event) {
      var factor = Math.pow(1.1, -event.deltaY / 120);
      var bounds = el.photoWrap.getBoundingClientRect();
      wheelTarget = (wheelTarget || State.zoom) * factor;
      wheelAnchor = {
        x: event.clientX - bounds.left,
        y: event.clientY - bounds.top
      };
      if (!wheelRaf) {
        wheelRaf = requestAnimationFrame(flushWheelZoom);
      }
    }

    /** 放大后可纵向滚动时先滚图；已在端点返回 false（交给切图）。 */
    function scrollVertically(delta) {
      var stage = stageSize();
      var size = effectiveSize();
      if (size.h * State.zoom - stage.h <= 1) {
        return false;
      }
      var before = State.panY;
      State.panY -= delta;
      clampPan();
      if (Math.abs(State.panY - before) < 0.5) {
        return false;
      }
      applyTransform(false);
      syncZoomUi();
      scheduleViewState();
      idle.bump();
      return true;
    }

    /* ---- 平移 ---- */
    var panning = false;
    var panStart = null;

    el.photoWrap.addEventListener('pointerdown', function (event) {
      if (event.button !== 0) {
        return;
      }
      if (!el.photoWrap.classList.contains('pannable')) {
        return;
      }
      panning = true;
      panStart = {
        x: event.clientX,
        y: event.clientY,
        panX: State.panX,
        panY: State.panY
      };
      el.photoWrap.classList.add('grabbing');
      el.photoWrap.setPointerCapture(event.pointerId);
      idle.bump();
    });

    el.photoWrap.addEventListener('pointermove', function (event) {
      if (!panning || !panStart) {
        return;
      }
      State.panX = panStart.panX + (event.clientX - panStart.x);
      State.panY = panStart.panY + (event.clientY - panStart.y);
      clampPan();
      applyTransform(false);
      idle.bump();
    });

    function endPan() {
      if (!panning) {
        return;
      }
      panning = false;
      panStart = null;
      el.photoWrap.classList.remove('grabbing');
      scheduleViewState();
    }

    el.photoWrap.addEventListener('pointerup', endPan);
    el.photoWrap.addEventListener('pointercancel', endPan);

    /* ---- 双击画布 ---- */
    el.photoWrap.addEventListener('dblclick', function () {
      if (!State.image) {
        return;
      }
      var behavior = State.settings.doubleClickCanvas;
      if (behavior === 'toggleFitActual') {
        resetZoom(State.mode === 'fit' ? 'actual' : 'fit', true);
      } else if (behavior === 'fullscreen') {
        toggleFullscreen();
      }
    });

    /* ---- 右键菜单 ---- */
    el.canvas.addEventListener('contextmenu', function (event) {
      event.preventDefault();
      var bounds = el.canvas.getBoundingClientRect();
      openMenu(event.clientX - bounds.left, event.clientY - bounds.top);
    });

    el.menu.addEventListener('click', function (event) {
      var node = event.target.closest('.mi');
      if (!node || node.classList.contains('disabled')) {
        return;
      }
      if (node.dataset.theme) {
        var choice = node.dataset.theme;
        var label = choice === 'dark' ? '深色' : (choice === 'light' ? '浅色' : '跟随系统');
        Py.call('app', 'setTheme', { value: choice }).then(function () {
          Letu.toast('主题已设为' + label);
        }).catch(function (err) {
          Letu.toast((err && err.message) || '主题切换失败');
        });
        closeMenu();
        return;
      }
      if (node.dataset.act) {
        handleMenuAction(node.dataset.act);
      }
    });

    document.addEventListener('pointerdown', function (event) {
      if (State.menuOpen && !event.target.closest('#ctxMenu')) {
        closeMenu();
      }
    });

    /* ---- 图库 ---- */
    el.gallery.addEventListener('scroll', onGalleryScroll);

    el.grid.addEventListener('click', function (event) {
      var cell = event.target.closest('.cell');
      if (!cell) {
        return;
      }
      var index = Number(cell.dataset.index);
      if (Number.isNaN(index)) {
        return;
      }
      cancelDecodeFailJump();
      Py.call('viewer', 'goTo', { index: index }).then(function () {
        setPane('viewer');
      }).catch(function () {});
    });

    /* ---- 窗口缩放边缘 ---- */
    bindResizeEdges();

    /* ---- 闲置：指针活动 ---- */
    var lastPointer = { x: 0, y: 0 };
    document.addEventListener('mousemove', function (event) {
      var dx = event.clientX - lastPointer.x;
      var dy = event.clientY - lastPointer.y;
      if (dx * dx + dy * dy < 4) {
        return;
      }
      lastPointer.x = event.clientX;
      lastPointer.y = event.clientY;
      idle.bump();
    });

    [el.dock, el.navPrev, el.navNext, el.infoTop, el.infoPanel].forEach(function (node) {
      node.addEventListener('pointerenter', function () { idle.setPointerHot(true); });
      node.addEventListener('pointerleave', function () { idle.setPointerHot(false); });
    });

    document.addEventListener('focusin', function (event) {
      if (event.target && event.target.closest && event.target.closest('.dock, .titlebar, .menu')) {
        idle.setFocusInside(true);
      }
    });

    document.addEventListener('focusout', function () {
      setTimeout(function () {
        var active = document.activeElement;
        var inside = active && active.closest && active.closest('.dock, .titlebar, .menu');
        idle.setFocusInside(!!inside);
      }, 0);
    });

    document.addEventListener('keydown', function () { idle.bump(); });

    document.addEventListener('mouseleave', function () {
      idle.setPointerInside(false);
      clearDragState();
    });

    document.addEventListener('mouseenter', function () {
      idle.setPointerInside(true);
    });

    /* ---- 键盘 ---- */
    document.addEventListener('keydown', onKeyDown);

    /* ---- HTML5 拖放高亮（原生 drop 由 DropWebView 处理） ---- */
    document.addEventListener('dragenter', function (event) {
      event.preventDefault();
      dragCounter += 1;
      document.body.classList.add('dragging');
    });
    document.addEventListener('dragover', function (event) {
      event.preventDefault();
    });
    document.addEventListener('dragleave', function () {
      dragCounter = Math.max(0, dragCounter - 1);
      if (dragCounter === 0) {
        document.body.classList.remove('dragging');
      }
    });
    document.addEventListener('drop', function (event) {
      event.preventDefault();
      clearDragState();
    });

    /* ---- 滑杆宽度缓存：只在展开和 resize 时量，滚轮热路径不读布局 ---- */
    if (el.dock) {
      el.dock.addEventListener('pointerenter', function () {
        measureZoomSlider();
        syncZoomUi();
      });
    }

    /* ---- 窗口尺寸变化 ---- */
    window.addEventListener('resize', function () {
      measureZoomSlider();
      if (State.mode === 'fit') {
        resetZoom('fit', false);
      } else {
        clampPan();
        applyTransform(false);
      }
      syncZoomUi();
      scheduleSharp();
    });
  }

  /* ------------------------------------------------------------------ 边缘缩放 */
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

  function cursorFor(edges) {
    var horizontal = edges.indexOf('left') >= 0 || edges.indexOf('right') >= 0;
    var vertical = edges.indexOf('top') >= 0 || edges.indexOf('bottom') >= 0;
    if (horizontal && vertical) {
      var sameDiagonal = (edges.indexOf('left') >= 0 && edges.indexOf('top') >= 0) ||
        (edges.indexOf('right') >= 0 && edges.indexOf('bottom') >= 0);
      return sameDiagonal ? 'nwse-resize' : 'nesw-resize';
    }
    if (horizontal) {
      return 'ew-resize';
    }
    return 'ns-resize';
  }

  function bindResizeEdges() {
    document.addEventListener('mousemove', function (event) {
      var edges = edgeAt(event);
      document.documentElement.style.cursor = edges.length ? cursorFor(edges) : '';
    });

    document.addEventListener('pointerdown', function (event) {
      if (event.button !== 0) {
        return;
      }
      var edges = edgeAt(event);
      if (!edges.length) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      Py.call('app', 'startResize', { edges: edges.join(',') }).catch(function () {});
    }, true);
  }

  /* ------------------------------------------------------------------ 键盘 */
  /* 可配置快捷键（设置页 keyOpen / keyPrevNext / keyFitWindow / keyScreenshot）。
     默认值与 config.DEFAULT_SETTINGS 一致，改动后由 settingsChanged 即时下发。 */
  var KEY_ALIASES = {
    arrowleft: 'left',
    arrowright: 'right',
    arrowup: 'up',
    arrowdown: 'down',
    ' ': 'space',
    spacebar: 'space',
    escape: 'esc',
    esc: 'esc',
    control: 'ctrl',
    delete: 'delete',
    backspace: 'backspace',
    enter: 'enter',
    tab: 'tab',
    home: 'home',
    end: 'end',
    pageup: 'pageup',
    pagedown: 'pagedown'
  };

  function comboMatches(event, combo) {
    var parts = String(combo || '').split('+').map(function (part) {
      return part.trim();
    }).filter(Boolean);
    if (!parts.length) {
      return false;
    }
    var main = parts.pop().toLowerCase();
    var mods = parts.map(function (part) { return part.toLowerCase(); });
    if (event.ctrlKey !== (mods.indexOf('ctrl') >= 0)) {
      return false;
    }
    if (event.shiftKey !== (mods.indexOf('shift') >= 0)) {
      return false;
    }
    if (event.altKey !== (mods.indexOf('alt') >= 0)) {
      return false;
    }
    if (event.metaKey !== (mods.indexOf('win') >= 0)) {
      return false;
    }
    var raw = String(event.key || '').toLowerCase();
    var name = KEY_ALIASES[raw] || raw;
    var wanted = KEY_ALIASES[main] || main;
    return name === wanted;
  }

  function matchesAnyCombo(event, value) {
    return String(value || '').split('|').some(function (part) {
      return comboMatches(event, part);
    });
  }

  function comboAt(value, index) {
    var parts = String(value || '').split('|');
    return parts.length > index ? parts[index] : (index === 0 ? parts[0] : '');
  }

  function hotkeyAction(event) {
    if (matchesAnyCombo(event, State.settings.keyOpen)) {
      return 'open';
    }
    if (matchesAnyCombo(event, State.settings.keyScreenshot)) {
      return 'shot';
    }
    if (matchesAnyCombo(event, State.settings.keyFitWindow)) {
      return 'fit';
    }
    if (comboMatches(event, comboAt(State.settings.keyPrevNext, 0))) {
      return 'prev';
    }
    if (comboMatches(event, comboAt(State.settings.keyPrevNext, 1))) {
      return 'next';
    }
    return null;
  }

  function onKeyDown(event) {
    var key = event.key;
    var lower = String(key || '').toLowerCase();
    var ctrl = event.ctrlKey || event.metaKey;

    var inField = event.target && event.target.tagName &&
      ['INPUT', 'SELECT', 'TEXTAREA'].indexOf(event.target.tagName) >= 0;

    /* 1) 先看用户自定义的 4 个快捷键 */
    var hotkey = inField && !ctrl ? null : hotkeyAction(event);
    if (hotkey) {
      event.preventDefault();
      if (hotkey === 'open') {
        pickAndOpen();
      } else if (hotkey === 'prev') {
        navigate(-1);
      } else if (hotkey === 'next') {
        navigate(1);
      } else if (hotkey === 'fit') {
        resetZoom('fit', true);
      } else if (hotkey === 'shot') {
        startScreenshot();
      }
      return;
    }

    if (ctrl && lower === 'c') {
      event.preventDefault();
      if (State.image) {
        Py.call('viewer', 'copyCurrent', {}).catch(function (err) {
          Letu.toast((err && err.message) || '复制失败', 'error');
        });
      }
      return;
    }
    if (ctrl && key === ',') {
      event.preventDefault();
      Py.call('app', 'openSettings', { page: 'general' }).catch(function () {});
      return;
    }

    switch (key) {
      case 'Escape':
        event.preventDefault();
        if (State.menuOpen) {
          closeMenu();
        } else if (State.infoOpen) {
          toggleInfo(false);
        } else if (document.body.classList.contains('is-fullscreen')) {
          Py.call('app', 'setFullscreen', { on: false }).catch(function () {});
        } else if (State.pane === 'gallery') {
          backToViewer();
        }
        return;
      /* 左右方向键不再写死：由设置项 keyPrevNext（默认 Left|Right）驱动 */
      case 'ArrowUp':
        if (inField) { return; }
        event.preventDefault();
        applyZoom(State.zoom * 1.1, null, { animate: true });
        return;
      case 'ArrowDown':
        if (inField) { return; }
        event.preventDefault();
        applyZoom(State.zoom / 1.1, null, { animate: true });
        return;
      case 'Home':
        event.preventDefault();
        goToIndex(0);
        return;
      case 'End':
        event.preventDefault();
        goToIndex(State.total - 1);
        return;
      case ' ':
        if (inField) { return; }
        event.preventDefault();
        if (State.image) {
          resetZoom(State.mode === 'fit' ? 'actual' : 'fit', true);
        }
        return;
      case 'F11':
        event.preventDefault();
        toggleFullscreen();
        return;
      case '+':
      case '=':
        event.preventDefault();
        applyZoom(State.zoom * 1.1, null, { animate: true });
        return;
      case '-':
      case '_':
        event.preventDefault();
        applyZoom(State.zoom / 1.1, null, { animate: true });
        return;
      default:
        break;
    }

    if (ctrl) {
      return;
    }

    if (key === '1') {
      event.preventDefault();
      resetZoom('actual', true);
    } else if (lower === 'r') {
      event.preventDefault();
      if (State.image) {
        Py.call('viewer', 'rotate', { dir: event.shiftKey ? 'ccw' : 'cw' }).catch(function () {});
      }
    } else if (lower === 'f') {
      event.preventDefault();
      if (State.image) {
        Py.call('viewer', 'flip', {}).catch(function () {});
      }
    } else if (lower === 't') {
      event.preventDefault();
      if (State.pane === 'gallery') {
        backToViewer();
      } else {
        openGallery();
      }
    } else if (lower === 'i') {
      event.preventDefault();
      if (State.settings.showExifOverlay !== false) {
        toggleInfo();
      }
    }
  }

  /* ------------------------------------------------------------------ 导航 */
  function navigate(delta) {
    if (!State.total) {
      return;
    }
    var next = State.index + delta;
    if (next < 0 || next >= State.total) {
      return;
    }
    goToIndex(next);
  }

  function goToIndex(index) {
    if (!State.total) {
      return;
    }
    cancelDecodeFailJump();   // 用户主动切图：取消失败图的延时跳转
    var bounded = Math.max(0, Math.min(index, State.total - 1));
    Py.call('viewer', 'goTo', { index: bounded }).catch(function (err) {
      Letu.toast((err && err.message) || '切换失败', 'error');
    });
  }

  function toggleFullscreen() {
    var on = !document.body.classList.contains('is-fullscreen');
    Py.call('app', 'setFullscreen', { on: on }).catch(function () {});
  }

  function pickAndOpen() {
    Py.call('app', 'pickFiles', { multi: true, startDir: null }).then(function (data) {
      var paths = (data && data.paths) || [];
      if (!paths.length) {
        return;
      }
      return Py.call('viewer', 'openPaths', { paths: paths, mode: 'replace' });
    }).catch(function (err) {
      if (err && err.code === 'EPARAM') {
        return;
      }
      Letu.toast((err && err.message) || '打开失败', 'error');
    });
  }

  /* ====================================================================== */
  /*  调试出口（自测脚本与 QA 用；不含业务逻辑）                              */
  /* ====================================================================== */
  window.__letu = {
    State: State,
    el: el,
    getIdle: function () { return idle; },
    applyZoom: applyZoom,
    resetZoom: resetZoom,
    zoomProfile: ZOOM_PROFILE,
    navigate: navigate,
    goToIndex: goToIndex,
    openGallery: openGallery,
    backToViewer: backToViewer,
    toggleInfo: toggleInfo,
    loadImage: loadImage
  };

  /* ====================================================================== */
  boot();
})();

/* ============================================================================
   乐图 3.0 · 截图覆盖层交互（改自 letu-redesign/shot-core.js，按 arch §5.3 重写）
   ----------------------------------------------------------------------------
   职责划分（arch §5.3 坐标法则）：
     * 本文件只用**覆盖层逻辑 px**，绝不乘 scale 当物理像素用；
     * 物理换算与裁剪在 Python（ShotService.to_physical）；
     * 尺寸标签显示的是**导出像素**（logical × scale），这样贴到画图里跟标签一致。
   ========================================================================== */
(function () {
  'use strict';

  var Py = window.Py;
  var Letu = window.Letu = window.Letu || {};

  var MIN_SIZE = 8;          // 最小选区（T04 验收 2）
  var HISTORY_LIMIT = 50;    // 撤销栈上限（§4.4）
  var BAR_GAP = 14;          // 工具条与选区的外间距
  var EDGE = 8;              // 工具条/标签贴边内缩
  var INSET = 10;            // 放进选区时的内缩
  var COLORS = ['#F0B429', '#E5484D', '#FFFFFF', '#0A0C0E'];

  var el = {};
  var S = {
    ready: false,
    imageReady: false,
    scale: 1,
    dpr: window.devicePixelRatio || 1,
    theme: 'dark',
    selection: null,          // {x,y,w,h} 逻辑 px
    drag: null,
    tool: null,
    color: COLORS[0],
    annotations: [],
    history: [[]],
    historyIndex: 0,
    counterSoFar: 0,          // 编号计数（进历史快照，随 undo/redo 回滚）
    trigger: 'hotkey',        // beginSession 的触发来源，由 getEnvInfo.shotTrigger 下发
    busy: false,
    srcRatio: 1,              // 底图 naturalWidth / clientWidth（惰性重算）
    afterShot: 'copy',
    textAnchor: null
  };

  /** 等待「丢弃标注」确认的新建选区意图；确认期间指针抬起/新按下即作废。 */
  var pendingCreate = null;

  /* ------------------------------------------------------------------ 工具 */
  function clamp(value, low, high) {
    return Math.max(low, Math.min(value, high));
  }

  /** 底图「自然像素 / CSS 像素」比例。窗口尺寸可能在图片加载后才定，所以每次现算。 */
  function srcRatio() {
    var css = el.base && el.base.clientWidth ? el.base.clientWidth : W();
    if (!css || !el.base || !el.base.naturalWidth) { return 1; }
    S.srcRatio = el.base.naturalWidth / css;
    return S.srcRatio;
  }

  function W() { return document.documentElement.clientWidth; }
  function H() { return document.documentElement.clientHeight; }

  function stageRect() {
    return { x: 0, y: 0, w: W(), h: H() };
  }

  function pointAt(event) {
    var box = el.shot.getBoundingClientRect();
    return {
      x: clamp(event.clientX - box.left, 0, box.width),
      y: clamp(event.clientY - box.top, 0, box.height)
    };
  }

  function relPoint(point) {
    return { x: point.x - S.selection.x, y: point.y - S.selection.y };
  }

  function inSelection(point) {
    if (!S.selection) { return false; }
    var sel = S.selection;
    return point.x >= sel.x && point.x <= sel.x + sel.w &&
      point.y >= sel.y && point.y <= sel.y + sel.h;
  }

  function uid() {
    uid.seq = (uid.seq || 0) + 1;
    return 'a_' + uid.seq;
  }

  /* ---------------------------------------------------------------- 渲染 */
  function render() {
    renderSelection();
    drawSurface();
  }

  function renderSelection() {
    var sel = S.selection;
    if (!sel) {
      el.sel.hidden = true;
      el.dims.hidden = true;
      el.bar.hidden = true;
      el.hint.hidden = false;
      resizeSurface();
      drawSurface();
      return;
    }
    el.hint.hidden = true;
    el.sel.hidden = false;
    el.dims.hidden = false;
    el.bar.hidden = false;

    el.sel.style.left = sel.x + 'px';
    el.sel.style.top = sel.y + 'px';
    el.sel.style.width = sel.w + 'px';
    el.sel.style.height = sel.h + 'px';

    resizeSurface();
    drawSurface();
    placeDims();
    placeBar();
    placeSwatches();
  }

  /** 整屏 canvas 的 backing store 跟着窗口与 dpr 走（CSS px 坐标不变）。 */
  function resizeSurface() {
    if (!el.surface) { return; }
    var dpr = S.dpr || 1;
    var w = Math.max(1, Math.round(W() * dpr));
    var h = Math.max(1, Math.round(H() * dpr));
    if (el.surface.width !== w || el.surface.height !== h) {
      el.surface.width = w;
      el.surface.height = h;
    }
  }

  /** 蒙版（四块拼成挖洞）+ 标注，一次画完。 */
  function drawSurface() {
    if (!el.surface) { return; }
    var ctx = el.surface.getContext('2d');
    var dpr = S.dpr || 1;
    var w = W();
    var h = H();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, el.surface.width, el.surface.height);
    ctx.scale(dpr, dpr);

    var sel = S.selection;
    ctx.fillStyle = 'rgba(3,5,7,.76)';
    if (!sel) {
      ctx.fillRect(0, 0, w, h);
      return;
    }
    ctx.fillRect(0, 0, w, sel.y);
    ctx.fillRect(0, sel.y + sel.h, w, Math.max(0, h - sel.y - sel.h));
    ctx.fillRect(0, sel.y, sel.x, sel.h);
    ctx.fillRect(sel.x + sel.w, sel.y, Math.max(0, w - sel.x - sel.w), sel.h);

    // 标注裁在选区里，坐标以选区左上角为原点（§4.4）
    ctx.save();
    ctx.beginPath();
    ctx.rect(sel.x, sel.y, sel.w, sel.h);
    ctx.clip();
    ctx.translate(sel.x, sel.y);
    var list = S.annotations.slice();
    if (S.drag && S.drag.preview) { list.push(S.drag.preview); }
    for (var i = 0; i < list.length; i += 1) {
      try {
        drawAnnotation(ctx, list[i]);
      } catch (err) {
        console.warn('[shot] draw failed', list[i] && list[i].type, err);
      }
    }
    ctx.restore();
  }

  /** 尺寸标签：默认在选区上方 8px 居中；高度 <40 时移到右侧垂直居中。 */
  function placeDims() {
    var sel = S.selection;
    var label = dimsText();
    el.dims.textContent = label;
    var labelW = el.dims.offsetWidth || 64;
    var labelH = el.dims.offsetHeight || 18;
    var short = sel.h < 40;

    if (short) {
      // 移到右侧：整段贴着选区右边 8px，垂直居中
      var rightX = sel.x + sel.w + EDGE;
      if (rightX + labelW > W() - EDGE) {
        // 右边放不下 → 放到左侧
        rightX = sel.x - labelW - EDGE;
      }
      rightX = clamp(rightX, EDGE, Math.max(EDGE, W() - labelW - EDGE));
      var rightY = clamp(sel.y + sel.h / 2 - labelH / 2, EDGE, H() - labelH - EDGE);
      el.dims.classList.add('side');
      el.dims.style.left = rightX + 'px';
      el.dims.style.top = rightY + 'px';
      return;
    }

    el.dims.classList.remove('side');
    var x = clamp(sel.x + sel.w / 2 - labelW / 2, EDGE, Math.max(EDGE, W() - labelW - EDGE));
    var y = sel.y - labelH - EDGE;
    if (y < EDGE) {
      y = sel.y + EDGE;      // 顶到屏幕上沿就放进选区里
    }
    el.dims.style.left = x + 'px';
    el.dims.style.top = y + 'px';
  }

  function dimsText() {
    var sel = S.selection;
    if (!sel) { return '0 × 0'; }
    var ratio = S.scale || 1;
    var w = Math.round(sel.w * ratio);
    var h = Math.round(sel.h * ratio);
    return w + ' × ' + h;
  }

  /** 工具条四段避让：右下外侧 → 上侧 → 选区内右下 → 贴边内缩。 */
  function placeBar() {
    var sel = S.selection;
    if (!sel) { return; }
    var bw = el.bar.offsetWidth;
    var bh = el.bar.offsetHeight;
    var minX = EDGE;
    var maxX = Math.max(EDGE, W() - bw - EDGE);

    // ① 先按「工具条右缘对齐选区右缘」算
    var x = sel.x + sel.w - bw;
    // ② 工具条比选区宽时右对齐必然越过左边界 —— 改成在选区上水平居中。
    //    （之前只 clamp，展开态直接贴到 x=8/0，和选区彻底脱节）
    if (x < minX) {
      x = sel.x + sel.w / 2 - bw / 2;
    }
    // ③ 选区本身贴着屏幕左边、居中后仍越界 → 退到左对齐选区左缘
    if (x < minX && sel.x >= minX) {
      x = sel.x;
    }

    var y = sel.y + sel.h + BAR_GAP;

    // ④ 下方放不下 → 放到选区上方
    if (y + bh > H() - EDGE) {
      y = sel.y - bh - BAR_GAP;
    }

    // ⑤ 上方也放不下 → 塞进选区内部右下角（内缩 10px）
    if (y < EDGE) {
      y = sel.y + sel.h - bh - INSET;
      if (y < sel.y + INSET) {
        y = sel.y + INSET;
      }
    }

    // ⑥ 最后整体夹回窗口（8px 内缩）
    x = clamp(x, minX, maxX);
    y = clamp(y, EDGE, Math.max(EDGE, H() - bh - EDGE));

    el.bar.style.left = Math.round(x) + 'px';
    el.bar.style.top = Math.round(y) + 'px';
  }

  /** 颜色点：浮在工具条左上方，只在工具激活时出现（不计入 16 键）。 */
  function placeSwatches() {
    var sel = S.selection;
    if (!sel || !S.tool || S.tool === 'crop') {
      el.swatches.hidden = true;
      return;
    }
    el.swatches.hidden = false;
    var bw = el.bar.offsetWidth;
    var barLeft = parseFloat(el.bar.style.left || '0');
    var barTop = parseFloat(el.bar.style.top || '0');
    var sw = el.swatches.offsetWidth || 100;
    var sh = el.swatches.offsetHeight || 26;
    var x = clamp(barLeft + bw - sw, EDGE, Math.max(EDGE, W() - sw - EDGE));
    var y = barTop - sh - 6;
    if (y < EDGE) {
      y = barTop + (el.bar.offsetHeight || 40) + 6;
    }
    el.swatches.style.left = Math.round(x) + 'px';
    el.swatches.style.top = Math.round(Math.min(y, H() - sh - EDGE)) + 'px';
  }

  /* -------------------------------------------------------------- 标注绘制 */
  function drawAnnotation(ctx, item) {
    var type = item.type;
    var color = item.color || S.color;
    var points = item.points || [];
    var stroke = item.width || 3;

    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.globalAlpha = typeof item.opacity === 'number' ? item.opacity : 1;

    if (type === 'rect' || type === 'ellipse') {
      var a = points[0] || [0, 0];
      var b = points[1] || [0, 0];
      var x = Math.min(a[0], b[0]);
      var y = Math.min(a[1], b[1]);
      var w = Math.abs(b[0] - a[0]);
      var h = Math.abs(b[1] - a[1]);
      ctx.lineWidth = stroke;
      if (item.fill) {
        ctx.globalAlpha = 0.18;
        if (type === 'rect') { ctx.fillRect(x, y, w, h); } else {
          ctx.beginPath();
          ctx.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.globalAlpha = 1;
      }
      ctx.beginPath();
      if (type === 'rect') {
        ctx.rect(x, y, w, h);
      } else {
        ctx.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, Math.PI * 2);
      }
      ctx.stroke();
    } else if (type === 'line') {
      ctx.lineWidth = stroke;
      ctx.beginPath();
      ctx.moveTo(points[0][0], points[0][1]);
      ctx.lineTo(points[1][0], points[1][1]);
      ctx.stroke();
    } else if (type === 'arrow') {
      ctx.lineWidth = stroke;
      var start = points[0];
      var tip = points[1];
      ctx.beginPath();
      ctx.moveTo(start[0], start[1]);
      ctx.lineTo(tip[0], tip[1]);
      ctx.stroke();
      var angle = Math.atan2(tip[1] - start[1], tip[0] - start[0]);
      var head = Math.max(8, stroke * 4);
      ctx.beginPath();
      for (var side = -1; side <= 1; side += 2) {
        var wing = angle + Math.PI + side * (Math.PI / 6);
        ctx.moveTo(tip[0] + head * Math.cos(wing), tip[1] + head * Math.sin(wing));
        ctx.lineTo(tip[0], tip[1]);
      }
      ctx.stroke();
    } else if (type === 'marker') {
      ctx.globalAlpha = 0.45;
      ctx.lineWidth = Math.max(6, (item.width || 24) * 0.55);
      ctx.beginPath();
      ctx.moveTo(points[0][0], points[0][1]);
      for (var m = 1; m < points.length; m += 1) {
        ctx.lineTo(points[m][0], points[m][1]);
      }
      ctx.stroke();
    } else if (type === 'mosaic') {
      ctx.globalAlpha = 1;
      var block = (item.extra && item.extra.blockSize) || 8;
      var brush = item.width || 24;
      for (var n = 0; n < points.length; n += 1) {
        pixelate(ctx,
          points[n][0] - brush / 2, points[n][1] - brush / 2, brush, brush, block);
      }
    } else if (type === 'text') {
      var size = item.fontSize || 16;
      ctx.font = '400 ' + size + 'px "Sora","Noto Sans SC","Microsoft YaHei",sans-serif';
      ctx.textBaseline = 'top';
      ctx.lineWidth = 4;
      ctx.strokeStyle = 'rgba(6,8,10,.86)';
      ctx.strokeText(item.text || '', points[0][0], points[0][1]);
      ctx.fillStyle = color;
      ctx.fillText(item.text || '', points[0][0], points[0][1]);
    } else if (type === 'number') {
      var cx = points[0][0];
      var cy = points[0][1];
      ctx.beginPath();
      ctx.arc(cx, cy, 9, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.fillStyle = '#FFFFFF';
      // 12px 加粗：徽章只有 18px 直径，11px 细体在照片上几乎看不出是数字
      ctx.font = '700 12px "Segoe UI", "Microsoft YaHei", ui-monospace, monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(item.value == null ? '' : item.value), cx, cy + 0.5);
    } else if (type === 'zoom') {
      var radius = (item.extra && item.extra.radius) || 60;
      var zoom = (item.extra && item.extra.zoom) || 2;
      var ratio = srcRatio();
      var srcX = (S.selection.x + points[0][0] - radius) * ratio;
      var srcY = (S.selection.y + points[0][1] - radius) * ratio;
      var srcW = radius * 2 * ratio;
      ctx.save();
      ctx.beginPath();
      ctx.arc(points[0][0], points[0][1], radius, 0, Math.PI * 2);
      ctx.clip();
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(el.base, srcX, srcY, srcW, srcW,
        points[0][0] - radius * zoom, points[0][1] - radius * zoom,
        radius * 2 * zoom, radius * 2 * zoom);
      ctx.restore();
      ctx.beginPath();
      ctx.arc(points[0][0], points[0][1], radius + 1.4, 0, Math.PI * 2);
      ctx.lineWidth = 1.4;
      ctx.strokeStyle = 'rgba(8,10,12,.45)';   // 白底图上纯白环看不见，外垫一圈深色
      ctx.stroke();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = 'rgba(255,255,255,.96)';
      ctx.beginPath();
      ctx.arc(points[0][0], points[0][1], radius, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  /** 取底图像素做马赛克（预览用；导出时由 Pillow 重画真像素）。 */
  function pixelate(ctx, x, y, w, h, block) {
    if (w < 1 || h < 1 || !S.imageReady) { return; }
    var ratio = srcRatio();
    var sx = (S.selection.x + x) * ratio;
    var sy = (S.selection.y + y) * ratio;
    var sw = w * ratio;
    var sh = h * ratio;
    var small = document.createElement('canvas');
    small.width = Math.max(1, Math.round(w / block));
    small.height = Math.max(1, Math.round(h / block));
    var sctx = small.getContext('2d');
    try {
      sctx.drawImage(el.base, sx, sy, sw, sh, 0, 0, small.width, small.height);
    } catch (err) {
      return;
    }
    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(small, 0, 0, small.width, small.height, x, y, w, h);
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 历史 */
  /** 快照同时记录标注、选区与编号计数，撤销 crop 时才能一并还原选区。 */
  function snapshot() {
    return {
      annotations: JSON.parse(JSON.stringify(S.annotations)),
      selection: S.selection ? JSON.parse(JSON.stringify(S.selection)) : null,
      counterSoFar: S.counterSoFar || 0
    };
  }

  function pushHistory() {
    S.history = S.history.slice(0, S.historyIndex + 1);
    S.history.push(snapshot());
    if (S.history.length > HISTORY_LIMIT + 1) {
      S.history.shift();
    }
    S.historyIndex = S.history.length - 1;
    updateUndoState();
  }

  function resetHistory() {
    S.history = [snapshot()];
    S.historyIndex = 0;
    updateUndoState();
  }

  function restoreHistory(record) {
    var snap = record || {};
    S.annotations = JSON.parse(JSON.stringify(snap.annotations || []));
    S.selection = snap.selection ? JSON.parse(JSON.stringify(snap.selection)) : null;
    S.counterSoFar = snap.counterSoFar || 0;
    S.drag = null;
    setTool(null);
    render();
    notifySelection();
    updateUndoState();
  }

  function undo() {
    if (S.historyIndex <= 0) { return; }
    S.historyIndex -= 1;
    restoreHistory(S.history[S.historyIndex]);
  }

  function redo() {
    if (S.historyIndex >= S.history.length - 1) { return; }
    S.historyIndex += 1;
    restoreHistory(S.history[S.historyIndex]);
  }

  function updateUndoState() {
    var undoBtn = el.bar.querySelector('[data-act="undo"]');
    var redoBtn = el.bar.querySelector('[data-act="redo"]');
    if (undoBtn) { undoBtn.disabled = S.historyIndex <= 0; }
    if (redoBtn) { redoBtn.disabled = S.historyIndex >= S.history.length - 1; }
    if (undoBtn) { undoBtn.style.opacity = undoBtn.disabled ? '.38' : ''; }
    if (redoBtn) { redoBtn.style.opacity = redoBtn.disabled ? '.38' : ''; }
  }

  /* ------------------------------------------------------------- 选区交互 */
  function setSelection(next, opts) {
    var options = opts || {};
    var vw = W();
    var vh = H();
    // 覆盖层刚创建、还没铺满屏幕时 innerWidth/innerHeight 可能是 0。
    // 此时若照常 clamp，选区会被夹成 0×0 贴左上角（并且再也回不来），
    // 所以只在视口尺寸有效时夹取；无效时保留原值，等 resize 后再夹。
    var hasViewport = vw > 0 && vh > 0;
    var width = hasViewport
      ? clamp(next.w, MIN_SIZE, vw)
      : Math.max(MIN_SIZE, Number(next.w) || MIN_SIZE);
    var height = hasViewport
      ? clamp(next.h, MIN_SIZE, vh)
      : Math.max(MIN_SIZE, Number(next.h) || MIN_SIZE);
    S.selection = {
      x: Math.round(hasViewport ? clamp(next.x, 0, Math.max(0, vw - width)) : (Number(next.x) || 0)),
      y: Math.round(hasViewport ? clamp(next.y, 0, Math.max(0, vh - height)) : (Number(next.y) || 0)),
      w: Math.round(width),
      h: Math.round(height)
    };
    if (options.resetAnnotations) {
      S.annotations = [];
      resetHistory();
    }
    render();
    if (options.notify !== false && options.notify) {
      notifySelection();
    }
  }

  /** 丢弃标注前统一走原生确认；confirm 调用失败时保守地不丢弃。 */
  function confirmDiscardAnnotations() {
    if (!S.annotations.length) { return Promise.resolve(true); }
    return Py.call('app', 'confirm', {
      title: '丢弃标注',
      message: '当前标注将被丢弃，是否继续？',
      confirmText: '丢弃',
      danger: true
    }).then(function (data) {
      return !!(data && data.confirmed);
    }).catch(function () {
      return false;
    });
  }

  function clearSelection() {
    var apply = function () {
      S.selection = null;
      S.drag = null;
      S.annotations = [];
      resetHistory();
      setTool(null);
      render();
    };
    if (!S.annotations.length) {
      apply();
      return;
    }
    confirmDiscardAnnotations().then(function (ok) {
      if (ok) { apply(); }
    });
  }

  function notifySelection() {
    if (!S.selection) { return; }
    Py.call('shot', 'updateSelection', {
      x: S.selection.x, y: S.selection.y, w: S.selection.w, h: S.selection.h
    }).then(function (data) {
      if (typeof data.scale === 'number' && data.scale > 0) {
        S.scale = data.scale;
      }
      applyTheme(data.toolbarTheme);
      placeDims();
      el.dims.textContent = dimsText();
    }).catch(function (err) {
      console.warn('[shot] updateSelection failed', err && err.message);
    });
  }

  function applyTheme(theme) {
    if (!theme) { return; }
    S.theme = theme;
    el.bar.classList.toggle('on-light', theme === 'light');
    el.bar.classList.toggle('on-dark', theme === 'dark');
  }

  /* ---------------------------------------------------------------- 指针 */
  function onPointerDown(event) {
    if (event.button !== 0) { return; }
    if (event.target.closest('.bar') || event.target.closest('.swatches')) { return; }
    pendingCreate = null;   // 新的按下作废上一次尚未确认的新建意图
    var point = pointAt(event);
    event.preventDefault();

    // 文字工具：点了就开输入框
    if (S.tool === 'text') {
      if (!inSelection(point)) { setTool(null); }
      else { openTextInput(event, point); }
      return;
    }
    // 编号工具：单击落一个徽章
    if (S.tool === 'number') {
      if (!inSelection(point)) { setTool(null); }
      else { commitNumber(point); }
      return;
    }
    if (event.target.closest('.hd') && S.selection && !S.tool) {
      var handle = event.target.closest('.hd');
      S.drag = {
        mode: 'resize',
        dir: handle.dataset.dir,
        start: point,
        base: { x: S.selection.x, y: S.selection.y, w: S.selection.w, h: S.selection.h }
      };
      return;
    }
    if (S.tool === 'crop' && inSelection(point)) {
      // 裁剪：拖出一个新范围，抬手时改选区并平移标注（§4.4 crop 不落盘）
      S.drag = { mode: 'crop', start: point, preview: null };
      return;
    }
    if (S.tool && inSelection(point)) {
      startDrawing(point);
      return;
    }
    if (!S.tool && S.selection && inSelection(point)) {
      S.drag = {
        mode: 'move',
        start: point,
        base: { x: S.selection.x, y: S.selection.y }
      };
      return;
    }

    // 空白处：新建选区。有标注时先弹原生确认，确认前绝不改动标注/选区。
    var intent = { pointerId: event.pointerId, point: point };
    pendingCreate = intent;
    confirmDiscardAnnotations().then(function (ok) {
      if (pendingCreate !== intent) { return; }  // 期间抬手 / 又按下 / 会话结束
      pendingCreate = null;
      if (!ok) { return; }                       // 取消：保留标注，不新建选区
      if (S.tool) { setTool(null); }
      S.annotations = [];
      resetHistory();
      S.drag = { mode: 'create', origin: intent.point };
      S.selection = {
        x: intent.point.x, y: intent.point.y, w: MIN_SIZE, h: MIN_SIZE
      };
      render();
    });
  }

  function onPointerMove(event) {
    if (pendingCreate && (!event || event.pointerId === pendingCreate.pointerId)) {
      pendingCreate = null;   // 确认期间指针已移动：放弃这次新建
    }
    if (!S.drag) { return; }
    var point = pointAt(event);
    var drag = S.drag;

    if (drag.mode === 'create') {
      var x = Math.min(drag.origin.x, point.x);
      var y = Math.min(drag.origin.y, point.y);
      var w = Math.abs(point.x - drag.origin.x);
      var h = Math.abs(point.y - drag.origin.y);
      S.selection = {
        x: Math.round(x), y: Math.round(y),
        w: Math.max(1, Math.round(w)), h: Math.max(1, Math.round(h))
      };
      render();
      return;
    }

    if (drag.mode === 'move') {
      var dx = point.x - drag.start.x;
      var dy = point.y - drag.start.y;
      S.selection.x = Math.round(clamp(drag.base.x + dx, 0, W() - S.selection.w));
      S.selection.y = Math.round(clamp(drag.base.y + dy, 0, H() - S.selection.h));
      render();
      return;
    }

    if (drag.mode === 'resize') {
      var base = drag.base;
      var dir = drag.dir;
      var left = base.x;
      var top = base.y;
      var right = base.x + base.w;
      var bottom = base.y + base.h;
      if (dir.indexOf('e') >= 0) { right = clamp(point.x, left + MIN_SIZE, W()); }
      if (dir.indexOf('s') >= 0) { bottom = clamp(point.y, top + MIN_SIZE, H()); }
      if (dir.indexOf('w') >= 0) { left = clamp(point.x, 0, right - MIN_SIZE); }
      if (dir.indexOf('n') >= 0) { top = clamp(point.y, 0, bottom - MIN_SIZE); }
      S.selection = {
        x: Math.round(left), y: Math.round(top),
        w: Math.round(right - left), h: Math.round(bottom - top)
      };
      render();
      return;
    }

    if (drag.mode === 'draw') {
      updateDrawing(point, event.shiftKey);
      return;
    }

    if (drag.mode === 'crop') {
      drag.preview = {
        rect: {
          x: Math.min(drag.start.x, point.x),
          y: Math.min(drag.start.y, point.y),
          w: Math.abs(point.x - drag.start.x),
          h: Math.abs(point.y - drag.start.y)
        }
      };
      renderCropPreview();
    }
  }

  function onPointerUp(event) {
    if (pendingCreate && (!event || event.pointerId === pendingCreate.pointerId)) {
      pendingCreate = null;   // 确认期间指针已抬起：放弃这次新建
    }
    if (!S.drag) { return; }
    var drag = S.drag;
    S.drag = null;

    if (drag.mode === 'create') {
      if (!S.selection || S.selection.w < MIN_SIZE || S.selection.h < MIN_SIZE) {
        // 只是点了一下 → 清空选区，回到待选状态
        clearSelection();
        return;
      }
      render();
      notifySelection();
      return;
    }

    if (drag.mode === 'move' || drag.mode === 'resize') {
      render();
      notifySelection();
      return;
    }

    if (drag.mode === 'draw') {
      finishDrawing(drag);
      return;
    }

    if (drag.mode === 'crop') {
      applyCrop(drag.preview && drag.preview.rect);
    }
  }

  /* ------------------------------------------------------------ 标注绘制 */
  function startDrawing(point) {
    var rel = relPoint(point);
    S.drag = {
      mode: 'draw',
      tool: S.tool,
      start: point,
      startRel: rel,
      points: [rel],
      preview: null
    };
    updateDrawing(point, false);
  }

  function updateDrawing(point, shift) {
    var drag = S.drag;
    if (!drag || drag.mode !== 'draw') { return; }
    var tool = drag.tool;
    var start = drag.startRel;
    var cur = relPoint(point);

    if (tool === 'rect' || tool === 'ellipse') {
      var dx = cur.x - start.x;
      var dy = cur.y - start.y;
      if (shift) {
        var side = Math.max(Math.abs(dx), Math.abs(dy));
        dx = (dx < 0 ? -1 : 1) * side;
        dy = (dy < 0 ? -1 : 1) * side;
      }
      drag.preview = {
        id: 'preview', type: tool, color: S.color, width: 3,
        points: [[start.x, start.y], [start.x + dx, start.y + dy]]
      };
    } else if (tool === 'line' || tool === 'arrow') {
      var lx = cur.x - start.x;
      var ly = cur.y - start.y;
      if (shift) {
        var angle = Math.atan2(ly, lx);
        var snapped = Math.round(angle / (Math.PI / 4)) * (Math.PI / 4);
        var length = Math.hypot(lx, ly);
        lx = Math.cos(snapped) * length;
        ly = Math.sin(snapped) * length;
      }
      drag.preview = {
        id: 'preview', type: tool, color: S.color, width: 3,
        points: [[start.x, start.y], [start.x + lx, start.y + ly]]
      };
    } else if (tool === 'marker' || tool === 'mosaic') {
      var last = drag.points[drag.points.length - 1];
      if (Math.hypot(cur.x - last.x, cur.y - last.y) >= 2) {
        drag.points.push([cur.x, cur.y]);
      }
      drag.preview = {
        id: 'preview',
        type: tool,
        color: S.color,
        width: tool === 'marker' ? 24 : 24,
        opacity: tool === 'marker' ? 0.45 : 1,
        points: drag.points.slice(),
        extra: tool === 'mosaic' ? { blockSize: 8 } : {}
      };
    } else if (tool === 'zoom') {
      var radius = clamp(Math.hypot(cur.x - start.x, cur.y - start.y), 24, 200);
      drag.preview = {
        id: 'preview', type: 'zoom', color: S.color,
        points: [[start.x, start.y]],
        extra: { radius: radius, zoom: 2 }
      };
    }
    drawSurface();
  }

  function finishDrawing(drag) {
    if (!drag || !drag.preview) { return; }
    var item = drag.preview;
    var tooSmall = true;

    if (item.type === 'rect' || item.type === 'ellipse' ||
        item.type === 'line' || item.type === 'arrow') {
      var a = item.points[0];
      var b = item.points[1];
      tooSmall = Math.abs(a[0] - b[0]) < 3 && Math.abs(a[1] - b[1]) < 3;
    } else if (item.type === 'marker' || item.type === 'mosaic') {
      tooSmall = (item.points || []).length < 2;
    } else if (item.type === 'zoom') {
      tooSmall = (item.extra.radius || 0) < 20;
    }
    if (tooSmall) {
      drawSurface();
      return;
    }
    item.id = uid();
    S.annotations.push(item);
    pushHistory();
    drawSurface();
  }

  function commitNumber(point) {
    var rel = relPoint(point);
    S.counterSoFar = (S.counterSoFar || 0) + 1;
    S.annotations.push({
      id: uid(),
      type: 'number',
      color: S.color,
      points: [[rel.x, rel.y]],
      value: S.counterSoFar
    });
    pushHistory();
    drawSurface();
  }

  /* ------------------------------------------------------------ 文字输入 */
  function openTextInput(event, point) {
    var box = el.shot.getBoundingClientRect();
    S.textAnchor = relPoint(point);
    el.txt.hidden = false;
    el.txt.value = '';
    el.txt.style.left = Math.round(event.clientX - box.left) + 'px';
    el.txt.style.top = Math.round(event.clientY - box.top) + 'px';
    el.txt.focus();
  }

  function closeTextInput(commit) {
    if (el.txt.hidden) { return; }
    var text = String(el.txt.value || '').trim();
    el.txt.hidden = true;
    el.txt.value = '';
    if (commit && text && S.textAnchor) {
      S.annotations.push({
        id: uid(),
        type: 'text',
        color: S.color,
        text: text,
        fontSize: 16,
        points: [[S.textAnchor.x, S.textAnchor.y]]
      });
      pushHistory();
      drawSurface();
    }
    S.textAnchor = null;
  }

  /* ---------------------------------------------------------------- 裁剪 */
  function renderCropPreview() {
    var drag = S.drag;
    if (!drag || !drag.preview) { return; }
    var rect = drag.preview.rect;
    // 虚线框提示裁剪范围：整屏坐标，不参与标注栈（crop 不落盘，§4.4）
    drawSurface();
    var ctx = el.surface.getContext('2d');
    var dpr = S.dpr || 1;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.scale(dpr, dpr);
    ctx.save();
    ctx.setLineDash([4, 3]);
    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(240,180,41,.95)';
    ctx.strokeRect(rect.x, rect.y, rect.w, rect.h);
    ctx.restore();
  }

  function applyCrop(rect) {
    if (!rect || rect.w < MIN_SIZE || rect.h < MIN_SIZE) {
      drawSurface();
      return;
    }
    var target = {
      x: Math.round(clamp(rect.x, S.selection.x, S.selection.x + S.selection.w)),
      y: Math.round(clamp(rect.y, S.selection.y, S.selection.y + S.selection.h)),
      w: Math.round(rect.w),
      h: Math.round(rect.h)
    };
    target.w = Math.min(target.w, Math.round(S.selection.x + S.selection.w - target.x));
    target.h = Math.min(target.h, Math.round(S.selection.y + S.selection.h - target.y));
    if (target.w < MIN_SIZE || target.h < MIN_SIZE) {
      drawSurface();
      return;
    }
    var dx = target.x - S.selection.x;
    var dy = target.y - S.selection.y;
    // 标注跟着裁：平移后仍在范围内的留下（arch §4.4 crop 不落盘）
    S.annotations = S.annotations.map(function (item) {
      var clone = JSON.parse(JSON.stringify(item));
      clone.points = (clone.points || []).map(function (pair) {
        return [pair[0] - dx, pair[1] - dy];
      });
      return clone;
    });
    setSelection(target, { notify: true });
    setTool(null);
    pushHistory();
    drawSurface();
  }

  /* ---------------------------------------------------------------- 工具 */
  function setTool(tool) {
    S.tool = tool;
    document.body.classList.toggle('is-tooling', !!tool);
    var buttons = el.bar.querySelectorAll('.tb');
    for (var i = 0; i < buttons.length; i += 1) {
      var act = buttons[i].getAttribute('data-act');
      var isTool = ['rect', 'ellipse', 'arrow', 'line', 'marker', 'mosaic',
        'text', 'number', 'zoom', 'crop'].indexOf(act) >= 0;
      buttons[i].classList.toggle('active', isTool && act === tool);
    }
    if (tool !== 'text') { closeTextInput(false); }
    placeSwatches();
  }

  function selectColor(color) {
    S.color = color;
    var dots = el.swatches.querySelectorAll('.dot');
    for (var i = 0; i < dots.length; i += 1) {
      dots[i].classList.toggle('on', dots[i].getAttribute('data-color') === color);
    }
  }

  /* ---------------------------------------------------------------- 导出 */
  function exportAs(action) {
    if (!S.selection || S.busy) { return; }
    closeTextInput(true);
    S.busy = true;
    var payload = {
      action: action,
      rect: {
        x: S.selection.x, y: S.selection.y,
        w: S.selection.w, h: S.selection.h
      },
      annotations: S.annotations,
      scale: S.scale
    };
    Py.call('shot', 'commit', payload).then(function (data) {
      var message = '已复制到剪贴板';
      if (action === 'save' || data.saved) {
        message = data.path ? ('已保存到 ' + data.path) : '已保存';
      }
      if (action === 'pin') { message = '已贴图到屏幕'; }
      toast(message);
      S.busy = false;
    }).catch(function (err) {
      S.busy = false;
      console.warn('[shot] commit failed', err && err.message);
      toast((err && err.message) || '导出失败');
    });
  }

  function cancel() {
    closeTextInput(false);
    Py.call('shot', 'cancel', { hasAnnotations: S.annotations.length > 0 })
      .catch(function () { /* 关闭流程里失败无需处理 */ });
  }

  /* ---------------------------------------------------------------- Toast */
  var toastTimer = null;
  var expandRaf = 0;
  var expandTimer = null;

  /** 会话结束/重复展开时清掉所有延时句柄，避免回调落到下一次会话。 */
  function clearDeferredTimers() {
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    if (expandRaf) { cancelAnimationFrame(expandRaf); expandRaf = 0; }
    if (expandTimer) { clearTimeout(expandTimer); expandTimer = null; }
  }

  function toast(message) {
    el.toast.textContent = message;
    el.toast.classList.add('on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.toast.classList.remove('on');
    }, 1600);
  }

  /* ---------------------------------------------------------------- 键盘 */
  function onKeyDown(event) {
    if (!el.txt.hidden) {
      if (event.key === 'Enter') {
        event.preventDefault();
        closeTextInput(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeTextInput(false);
      }
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      cancel();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
      event.preventDefault();
      if (event.shiftKey) { redo(); } else { undo(); }
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
      event.preventDefault();
      redo();
      return;
    }
    if (event.key === 'r' || event.key === 'R') {
      S.counterSoFar = 0;
      toast('编号已重置');
      return;
    }
    if (event.key === '1') { selectColor(COLORS[0]); }
    if (event.key === '2') { selectColor(COLORS[1]); }
    if (event.key === '3') { selectColor(COLORS[2]); }
    if (event.key === '4') { selectColor(COLORS[3]); }
  }

  /* ---------------------------------------------------------------- 动作 */
  function handleAction(action) {
    switch (action) {
      case 'expand':
        el.bar.classList.add('expanded');
        placeBar();
        placeSwatches();
        // 展开后「贴图 / 保存」这些带文字的按钮要等一次排版才量到真实宽度，
        // 紧接着量 offsetWidth 可能还是收起态的宽度 —— 于是 right 对齐算出的 x
        // 会偏（实测差 34px，看起来像「工具条往右跑了」）。下一帧再定位一次。
        if (expandRaf) { cancelAnimationFrame(expandRaf); expandRaf = 0; }
        if (expandTimer) { clearTimeout(expandTimer); expandTimer = null; }
        if (typeof requestAnimationFrame === 'function') {
          expandRaf = requestAnimationFrame(function () {
            expandRaf = 0;
            placeBar();
            placeSwatches();
          });
        }
        expandTimer = setTimeout(function () {
          expandTimer = null;
          placeBar();
          placeSwatches();
        }, 80);
        break;
      case 'save': exportAs('save'); break;
      case 'copy': exportAs('copy'); break;
      case 'ok': exportAs('copy'); break;
      case 'pin': exportAs('pin'); break;
      case 'close': cancel(); break;
      case 'undo': undo(); break;
      case 'redo': redo(); break;
      case 'crop':
        setTool(S.tool === 'crop' ? null : 'crop');
        break;
      default:
        setTool(S.tool === action ? null : action);
        break;
    }
  }

  /* ---------------------------------------------------------------- 启动 */
  function cacheElements() {
    el.shot = document.getElementById('shot');
    el.base = document.getElementById('base');
    el.sel = document.getElementById('sel');
    el.surface = document.getElementById('surface');
    el.dims = document.getElementById('dims');
    el.bar = document.getElementById('bar');
    el.hint = document.getElementById('hint');
    el.toast = document.getElementById('toast');
    el.txt = document.getElementById('txt');
    el.swatches = document.getElementById('swatches');

  }

  function buildSwatches() {
    var html = '';
    for (var i = 0; i < COLORS.length; i += 1) {
      html += '<button class="dot' + (i === 0 ? ' on' : '') +
        '" data-color="' + COLORS[i] + '" title="' +
        ['琥珀', '红', '白', '黑'][i] + '（快捷键 ' + (i + 1) + '）" ' +
        'style="--dot:' + COLORS[i] + '"></button>';
    }
    el.swatches.innerHTML = html;
    el.swatches.addEventListener('click', function (event) {
      var dot = event.target.closest('.dot');
      if (dot) { selectColor(dot.getAttribute('data-color')); }
      event.stopPropagation();
    });
  }

  function bindEvents() {
    el.bar.addEventListener('pointerdown', function (event) {
      event.stopPropagation();
    });
    el.bar.addEventListener('click', function (event) {
      var button = event.target.closest('.tb');
      if (!button || button.disabled) { return; }
      event.stopPropagation();
      handleAction(button.getAttribute('data-act'));
    });
    el.shot.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerUp);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', function () {
      resizeSurface();
      if (S.selection) {
        if (W() > 0 && H() > 0) {
          // 视口尺寸为 0 时不要夹：那会把选区夹成 0×0 粘在左上角
          S.selection.w = Math.min(S.selection.w, W());
          S.selection.h = Math.min(S.selection.h, H());
          S.selection.x = clamp(S.selection.x, 0, Math.max(0, W() - S.selection.w));
          S.selection.y = clamp(S.selection.y, 0, Math.max(0, H() - S.selection.h));
        }
        render();
      } else {
        drawSurface();
      }
    });
    el.txt.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        closeTextInput(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeTextInput(false);
      }
      event.stopPropagation();
    });
  }

  function bindSignals() {
    Py.on('shot', 'sessionEnded', function () {
      S.ready = false;
      pendingCreate = null;
      clearDeferredTimers();
      closeTextInput(false);
    });
    Py.on('shot', 'committed', function (data) {
      if (data && data.action === 'pin') { toast('已贴图到屏幕'); }
    });
    Py.on('shot', 'error', function (data) {
      toast((data && data.message) || '截图失败');
    });
    Py.on('shot', 'themeSwitched', function (data) {
      applyTheme(data && data.toolbarTheme);
    });
  }

  function begin() {
    var trigger = (typeof S.trigger === 'string' && S.trigger) ? S.trigger : 'hotkey';
    Py.call('shot', 'beginSession', { trigger: trigger }).then(function (data) {
      S.ready = true;
      S.scale = typeof data.scale === 'number' ? data.scale : 1;
      S.afterShot = data.afterShot || 'copy';
      if (data.theme) { applyTheme(data.theme); }
      loadBase(data.imageUrl, data.imageWidth, data.imageHeight);
    }).catch(function (err) {
      console.error('[shot] beginSession failed', err);
      toast((err && err.message) || '无法开始截图');
    });
  }

  function loadBase(url, width, height) {
    if (!url) {
      toast('底图缺失');
      return;
    }
    if (width && height) {
      S.imageW = width;
      S.imageH = height;
    }
    el.base.onload = function () {
      S.imageReady = true;
      var cssWidth = el.base.clientWidth || W();
      S.srcRatio = cssWidth > 0 ? (el.base.naturalWidth / cssWidth) : 1;
      el.dims.textContent = dimsText();
    };
    el.base.onerror = function () {
      toast('底图加载失败');
    };
    el.base.src = url;
  }

  function init() {
    cacheElements();
    if (!el.swatches) {
      el.swatches = document.createElement('div');
      el.swatches.className = 'swatches';
      el.swatches.id = 'swatches';
      el.swatches.hidden = true;
      el.shot.appendChild(el.swatches);
    }
    buildSwatches();
    if (Letu.hydrateIcons) { Letu.hydrateIcons(document); }
    bindEvents();
    bindSignals();
    resizeSurface();   // 起始态：整屏压暗 + 中央提示
    drawSurface();
    begin();
  }

  // 自检钩子：selftest 直接调这些，避免靠模拟鼠标
  Letu.shot = {
    state: S,
    select: function (x, y, w, h) { setSelection({ x: x, y: y, w: w, h: h }, { notify: true }); },
    clear: clearSelection,
    tool: setTool,
    color: selectColor,
    annotate: function (item) {
      item.id = item.id || uid();
      S.annotations.push(item);
      pushHistory();
      drawSurface();
    },
    undo: undo,
    redo: redo,
    exportAs: exportAs,
    cancel: cancel,
    barRect: function () {
      var r = el.bar.getBoundingClientRect();
      return { x: r.left, y: r.top, w: r.width, h: r.height };
    },
    dimsText: dimsText,
    theme: function () { return S.theme; },
    swatchCount: function () { return el.swatches.querySelectorAll('.dot').length; }
  };

  /** 全局主题只改令牌；下面的 applyTheme(luma) 仍独立决定工具条反色。 */
  function applyGlobalTheme(payload) {
    var resolved = payload && payload.resolved;
    document.documentElement.setAttribute(
      'data-theme', resolved === 'light' ? 'light' : 'dark'
    );
  }

  if (window.Py && Py.ready) {
    Py.on('app', 'themeChanged', applyGlobalTheme);
    Py.ready.then(function () {
      // trigger 由 Python 经 getEnvInfo.shotTrigger 下发；读不到时回退 hotkey。
      return Py.call('app', 'getEnvInfo', {}).then(function (env) {
        applyGlobalTheme(env);
        var trigger = env && env.shotTrigger;
        S.trigger = (typeof trigger === 'string' && trigger) ? trigger : 'hotkey';
      }).catch(function () {
        S.trigger = 'hotkey';
      });
    }).then(function () {
      return init();
    }).catch(function (err) {
      console.error('[shot] bridge not ready', err);
    });
  } else {
    document.addEventListener('DOMContentLoaded', init);
  }
})();
